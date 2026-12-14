"""Rebuild the study's Daymet basin means from the ORNL single-pixel service.

Use the recovered sampling table, not a newly rasterized basin polygon. Each
selected 1 km cell has equal weight. Requests retain the original five-decimal
latitude/longitude formatting, date parser, and 90% cell-coverage threshold.
The live endpoint is not version-pinned; cached response text and request
metadata make the newly retrieved data auditable.
"""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import time

import numpy as np
import pandas as pd
import requests
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://daymet.ornl.gov/single-pixel/api/data"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_atomic(path, content):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def parse_response(text, days):
    """Preserve the original year/day-of-year labels and float32 pixel values."""
    index = {stamp.date(): i for i, stamp in enumerate(days)}
    values = np.full(len(days), np.nan, dtype=np.float32)
    for line in text.splitlines():
        if not line or not line[0].isdigit():
            continue
        year, day_of_year, precipitation = line.split(",")[:3]
        stamp = date(int(year), 1, 1) + timedelta(days=int(day_of_year) - 1)
        position = index.get(stamp)
        if position is not None:
            value = float(precipitation)
            if value > -900:
                values[position] = value
    return values


def retrieve_cell(record, days, start, end, cache, offline=False):
    parameters = {
        "lat": f"{record.lat:.5f}", "lon": f"{record.lon:.5f}",
        "vars": "prcp", "start": start, "end": end,
    }
    signature = hashlib.sha256(json.dumps(parameters, sort_keys=True).encode()).hexdigest()[:16]
    stem = f"cell_{int(record.ix)}_{int(record.iy)}_{signature}"
    raw_path, metadata_path = cache / f"{stem}.csv", cache / f"{stem}.json"
    if raw_path.exists() and metadata_path.exists():
        metadata = json.loads(metadata_path.read_text())
        if (metadata.get("endpoint") == ENDPOINT and
                metadata.get("parameters") == parameters and
                metadata.get("response_sha256") == sha256(raw_path)):
            text = raw_path.read_text(encoding="utf-8-sig")
            return parse_response(text, days), raw_path.name, metadata_path.name
    if offline:
        raise RuntimeError(f"No verified cached response for {stem}")

    error = None
    for attempt in range(6):
        try:
            response = requests.get(ENDPOINT, params=parameters, timeout=90)
            response.raise_for_status()
            raw = response.content
            text = raw.decode("utf-8-sig")
            if "prcp" not in text:
                raise ValueError("Response has no precipitation column")
            values = parse_response(text, days)
            metadata = {
                "endpoint": ENDPOINT, "parameters": parameters,
                "requested_url": requests.Request("GET", ENDPOINT, params=parameters).prepare().url,
                "response_url": response.url,
                "retrieved_utc": datetime.now(timezone.utc).isoformat(),
                "response_sha256": hashlib.sha256(raw).hexdigest(),
                "response_headers": {key: response.headers[key] for key in
                    ("Date", "Last-Modified", "ETag", "Content-Type", "Content-Disposition")
                    if key in response.headers},
            }
            write_atomic(raw_path, raw)
            write_atomic(metadata_path, (json.dumps(metadata, indent=2) + "\n").encode())
            return values, raw_path.name, metadata_path.name
        except (requests.RequestException, ValueError, UnicodeError) as exc:
            error = exc
            if attempt < 5:
                time.sleep(min(20, 1.5 ** attempt))
    raise RuntimeError(f"Failed Daymet cell {stem}: {error}") from error


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cells", type=Path, default=ROOT / "data/preparation/daymet_cells.csv")
    parser.add_argument("--basin-table", type=Path, default=ROOT / "data/preparation/basins.csv")
    parser.add_argument("--basin", action="append", type=int, help="Basin ID; repeat to select several")
    parser.add_argument("--start", default="2001-01-01")
    parser.add_argument("--end", default="2020-12-31")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--offline", action="store_true", help="Use verified cached responses only")
    parser.add_argument("--compare-to", type=Path, help="Optional prepared NetCDF with a daymet variable")
    parser.add_argument("--tolerance", type=float, default=0.0, help="Allowed absolute comparison difference in mm")
    args = parser.parse_args()
    if not 1 <= args.workers <= 8:
        parser.error("--workers must be between 1 and 8")
    if args.tolerance < 0:
        parser.error("--tolerance must be nonnegative")
    start, end = pd.Timestamp(args.start), pd.Timestamp(args.end)
    if start > end or start < pd.Timestamp("1980-01-01"):
        parser.error("Use an ordered date interval beginning in 1980 or later")
    args.start, args.end = start.date().isoformat(), end.date().isoformat()
    return args


def main():
    args = arguments()
    basins = pd.read_csv(args.basin_table).sort_values("basin").reset_index(drop=True)
    cells = pd.read_csv(args.cells)
    if args.basin:
        missing = set(args.basin) - set(basins.basin)
        if missing:
            raise ValueError(f"Unknown basin IDs: {sorted(missing)}")
        basins = basins[basins.basin.isin(args.basin)].reset_index(drop=True)
    cells = cells[cells.basin.isin(basins.basin)].reset_index(drop=True)
    if basins.empty or cells.empty or set(basins.basin) != set(cells.basin):
        raise ValueError("Each selected basin must have sampling cells")
    if cells.duplicated(["ix", "iy"]).any():
        raise ValueError("Use the recovered unique study-cell table; duplicate grid cells found")
    days = pd.date_range(args.start, args.end, freq="D")
    basin_row = {int(value): index for index, value in enumerate(basins.basin)}
    ncell = cells.groupby("basin").size().reindex(basins.basin).to_numpy()
    if ncell.max() > np.iinfo(np.uint16).max:
        raise ValueError("Cell count exceeds the original uint16 accumulator")
    totals = np.zeros((len(basins), len(days)), dtype=np.float64)
    counts = np.zeros(totals.shape, dtype=np.uint16)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    cache = args.output_dir / "raw_daymet"
    cache.mkdir(exist_ok=True)
    records = iter(cells.itertuples(index=False))
    response_files = []
    completed = 0
    with ThreadPoolExecutor(args.workers) as executor:
        pending = {}

        def submit_one():
            record = next(records, None)
            if record is None:
                return False
            future = executor.submit(retrieve_cell, record, days, args.start, args.end, cache, args.offline)
            pending[future] = record
            return True

        for _ in range(args.workers * 2):
            if not submit_one():
                break
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                record = pending.pop(future)
                values, raw_file, metadata_file = future.result()
                row = basin_row[int(record.basin)]
                finite = np.isfinite(values)
                totals[row, finite] += values[finite]
                counts[row, finite] += 1
                response_files.append({"basin": int(record.basin), "ix": int(record.ix),
                    "iy": int(record.iy), "raw": raw_file, "metadata": metadata_file})
                completed += 1
                if completed % 100 == 0 or completed == len(cells):
                    print(f"Daymet cells: {completed}/{len(cells)}", flush=True)
                submit_one()

    enough = counts >= np.maximum(1, np.floor(0.9 * ncell)[:, None])
    means = np.full(totals.shape, np.nan, dtype=np.float32)
    means[enough] = (totals[enough] / counts[enough]).astype(np.float32)
    coordinates = {"basin": basins.basin.to_numpy(), "time": days}
    for field in ("lat", "lon", "area", "region"):
        if field in basins:
            coordinates[field] = ("basin", basins[field].to_numpy())
    dataset = xr.Dataset({
        "daymet": (("basin", "time"), means, {"units": "mm/day"}),
        "daymet_cell_count": (("basin", "time"), counts.astype(np.int32)),
        "daymet_selected_cells": ("basin", ncell.astype(np.int32)),
    }, coords=coordinates, attrs={
        "source": ENDPOINT,
        "aggregation": "Unweighted mean of the recovered selected cells; count >= max(1,floor(0.9*ncell))",
        "calendar": "Gregorian labels parsed as Jan 1 + (Daymet yday - 1); absent dates remain NaN",
        "version_note": "Endpoint is not version-pinned; inspect cached response text and metadata",
        "sampling_table_sha256": sha256(args.cells),
    })
    output = args.output_dir / "daymet_basin_daily.nc"
    temporary = output.with_suffix(".nc.tmp")
    dataset.to_netcdf(temporary)
    temporary.replace(output)
    manifest = {
        "start": args.start, "end": args.end, "basins": basins.basin.astype(int).tolist(),
        "selected_cells": len(cells), "cells_sha256": sha256(args.cells),
        "basin_table_sha256": sha256(args.basin_table), "script_sha256": sha256(__file__),
        "output": output.name, "output_sha256": sha256(output),
        "cell_responses": sorted(response_files, key=lambda item: (item["basin"], item["iy"], item["ix"])),
    }
    passed = True
    if args.compare_to:
        with xr.open_dataset(args.compare_to) as reference:
            expected = reference.daymet.sel(basin=basins.basin.to_numpy(), time=days).values
        same_missing = np.array_equal(np.isnan(expected), np.isnan(means))
        finite = np.isfinite(expected) & np.isfinite(means)
        difference = float(np.max(np.abs(expected[finite] - means[finite]))) if finite.any() else 0.0
        passed = bool(same_missing and difference <= args.tolerance)
        manifest["comparison"] = {"reference_sha256": sha256(args.compare_to),
            "same_missing": same_missing, "maximum_absolute_difference_mm": difference,
            "tolerance_mm": args.tolerance, "passed": passed}
        print(json.dumps(manifest["comparison"], indent=2))
    write_atomic(args.output_dir / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode())
    print(output)
    if not passed:
        raise SystemExit("Downloaded data differ from the comparison file; see manifest.json")


if __name__ == "__main__":
    main()

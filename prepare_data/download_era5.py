"""Recreate hourly basin ERA5 using the recovered original extraction method.

Reads the original 0.25-degree overlap weights. Downloads one Planetary Computer
forecast item per month, converts the named one-hour precipitation variable from
meters to millimeters, then applies the cell-by-basin weight matrix. The final
cache uses the original int16 / 0.01 mm packing. Monthly files permit resuming.
Per-month provenance also records the archive's inconsistent auxiliary time
bounds; the named one-hour variable is used unchanged, as in the original code.

Example (from the repository root):
    python prepare_data/download_era5.py --start-month 2011-08 --end-month 2011-08
    python prepare_data/download_era5.py --basin 1414500 --start-month 2011-08 --end-month 2011-08 --output-dir data/raw/era5_example

Dependencies: numpy, pandas, xarray, netCDF4, requests, planetary-computer,
fsspec, aiohttp, zarr>=3. Public short-lived signing is handled in memory only.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlsplit

import fsspec
import numpy as np
import pandas as pd
import planetary_computer
import requests
import xarray as xr


ROOT = Path(__file__).resolve().parents[1]
CATALOG = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "era5-pds"
VARIABLE = "precipitation_amount_1hour_Accumulation"
METHOD_VERSION = "original-weighted-hourly-v1"
ENCODING = {
    "era5_hourly": {
        "dtype": "int16", "scale_factor": 0.01, "_FillValue": -32767,
        "zlib": True, "complevel": 5,
    }
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def month_range(start, end):
    if not re.fullmatch(r"\d{4}-\d{2}", start) or not re.fullmatch(r"\d{4}-\d{2}", end):
        raise ValueError("Months must have YYYY-MM form")
    first, last = pd.Period(start, "M"), pd.Period(end, "M")
    if first > last:
        raise ValueError("The start month must not follow the end month")
    return list(pd.period_range(first, last, freq="M"))


def load_weights(weights_path, basins_path, selected_basins=None):
    """Preserve original basin/cell ordering and weights without normalization."""
    basins = pd.read_csv(basins_path)
    weights = pd.read_csv(weights_path)
    if "basin" not in basins or basins.basin.duplicated().any():
        raise ValueError("The basin table requires unique basin IDs")
    if selected_basins is not None:
        missing = set(selected_basins) - set(basins.basin)
        if missing:
            raise ValueError(f"Requested basin IDs are absent from the basin table: {sorted(missing)}")
        # Keep the original table order, regardless of the order of CLI flags.
        basins = basins[basins.basin.isin(selected_basins)]
    basin_ids = basins.basin.to_numpy(dtype=np.int64)
    if not len(basin_ids) or np.any(basin_ids <= 0):
        raise ValueError("Basin IDs must be positive integers")
    required = {"basin", "lat", "lon", "weight"}
    if not required.issubset(weights.columns):
        raise ValueError(f"Weights require columns: {sorted(required)}")
    if "product" in weights:
        weights = weights[weights["product"].eq("ERA5")]
    weights = weights[weights.basin.isin(basin_ids)].copy()
    if set(weights.basin) != set(basin_ids):
        raise ValueError("Every requested basin must have ERA5 weights")
    if weights.duplicated(["basin", "lat", "lon"]).any():
        raise ValueError("Repeated basin/grid-cell weight")
    numeric = weights[["lat", "lon", "weight"]].to_numpy()
    if not np.isfinite(numeric).all() or not weights.weight.gt(0).all():
        raise ValueError("Weights and coordinates must be finite; weights positive")
    if not weights.lat.between(-90, 90).all() or not weights.lon.between(-180, 180).all():
        raise ValueError("Expected geographic coordinates in degrees")
    if not np.allclose(numeric[:, :2] * 4, np.rint(numeric[:, :2] * 4), atol=1e-9, rtol=0):
        raise ValueError("Coordinates are not on the original 0.25-degree center grid")
    sums = weights.groupby("basin").weight.sum()
    if not np.allclose(sums, 1, atol=1e-5, rtol=0):
        raise ValueError("Original basin weights must sum to approximately one")
    # Original intersections were projected separately, so sums differ slightly
    # from one. Renormalizing would change the recovered original calculation.
    weights["lon360"] = np.mod(weights.lon.to_numpy(), 360.0)
    cells = weights.drop_duplicates(["lat", "lon360"])[["lat", "lon360"]].reset_index(drop=True)
    cells["cell"] = np.arange(len(cells))
    weights = weights.merge(cells, on=["lat", "lon360"], sort=False)
    basin_row = {int(basin): index for index, basin in enumerate(basin_ids)}
    matrix = np.zeros((len(cells), len(basin_ids)), dtype=np.float64)
    for row in weights.itertuples():
        matrix[row.cell, basin_row[int(row.basin)]] += row.weight
    return basin_ids, cells, matrix, sums


def expected_hours(month):
    return pd.date_range(month.start_time, (month + 1).start_time, freq="h", inclusive="left")


def asset_http_url(asset):
    """Convert the unsigned catalog ABFS URI to its corresponding HTTPS URI."""
    parsed = urlsplit(asset["href"])
    if parsed.query:
        raise ValueError("Expected an unsigned catalog asset URL")
    if parsed.scheme == "https":
        return asset["href"]
    if parsed.scheme not in ("abfs", "az"):
        raise ValueError("Unexpected catalog asset scheme")
    account = asset["xarray:open_kwargs"]["storage_options"]["account_name"]
    return f"https://{account}.blob.core.windows.net/{parsed.netloc}{parsed.path}"


def fetch_month(month, basin_ids, cells, matrix):
    """Retrieve and aggregate one month; never return or persist a signing token."""
    item_id = f"era5-pds-{month.year}-{month.month:02d}-fc"
    item_url = f"{CATALOG}/collections/{COLLECTION}/items/{item_id}"
    response = requests.get(item_url, timeout=60)
    response.raise_for_status()
    item = response.json()
    if item.get("id") != item_id or VARIABLE not in item.get("assets", {}):
        raise ValueError(f"Missing precipitation forecast item: {item_id}")
    asset = item["assets"][VARIABLE]
    base_url = asset_http_url(asset)
    signed = urlsplit(planetary_computer.sign(base_url))
    # HTTP request parameters apply the public SAS token to each Zarr GET.
    # Only unsigned URLs and hashes are retained in provenance.
    params = dict(parse_qsl(signed.query))
    metadata_response = requests.get(base_url + "/.zmetadata", params=params, timeout=60)
    metadata_response.raise_for_status()
    metadata_hash = hashlib.sha256(metadata_response.content).hexdigest()
    mapper = fsspec.get_mapper(base_url, params=params)
    with xr.open_zarr(mapper, consolidated=True, chunks=None) as source:
        rainfall = source[VARIABLE]
        if rainfall.attrs.get("units") != "m":
            raise ValueError("Source precipitation must be in meters")
        if tuple(rainfall.dims) != ("time", "lat", "lon"):
            raise ValueError("Unexpected precipitation array dimensions")
        stamps = pd.DatetimeIndex(source.time.values)
        if not stamps.equals(expected_hours(month)):
            raise ValueError(f"Missing, repeated, or non-hourly times in {month}")
        if not np.isin(cells.lat, source.lat.values).all() or not np.isin(cells.lon360, source.lon.values).all():
            raise ValueError("A required grid-cell coordinate is absent from the source")
        picked = rainfall.sel(
            lat=xr.DataArray(cells.lat.to_numpy(), dims="point"),
            lon=xr.DataArray(cells.lon360.to_numpy(), dims="point"),
            method="nearest",
        ).load()
        if not np.isfinite(picked.values).all():
            raise ValueError("Non-finite precipitation in a contributing source cell")
        # Match era5_hourly.py: float32 m-to-mm conversion, float64 matrix
        # multiplication, then float32 basin means before NetCDF packing.
        millimeters = picked * 1000.0
        values = (np.asarray(millimeters.values, dtype=np.float64) @ matrix).astype(np.float32)
        bounds = source.time1_bounds.load().values if "time1_bounds" in source else None
        source_attrs = dict(source.attrs)
        variable_attrs = dict(rainfall.attrs)
    if not np.isfinite(values).all():
        raise ValueError("Non-finite basin averages")
    packed = np.rint(values.astype(np.float64) / 0.01)
    if packed.min() <= -32767 or packed.max() > 32767:
        raise ValueError("Rainfall exceeds the original int16 encoding range")
    dataset = xr.Dataset(
        {"era5_hourly": (("basin", "time"), values.T)},
        coords={"basin": basin_ids, "time": stamps},
        attrs={"note": "mm in the hour ending at the timestamp, UTC, area-weighted basin mean"},
    )
    metadata = {
        "method_version": METHOD_VERSION,
        "retrieved_utc": datetime.now(timezone.utc).isoformat(),
        "collection": COLLECTION, "stac_item_id": item_id, "stac_item_url": item_url,
        "asset_href": asset["href"], "asset_https_url": base_url,
        "variable": VARIABLE, "source_units": "m", "output_units": "mm",
        "source_dataset_attributes": source_attrs, "source_variable_attributes": variable_attrs,
        "source_zmetadata_sha256": metadata_hash,
        "source_zmetadata_etag": metadata_response.headers.get("ETag"),
        "source_zmetadata_last_modified": metadata_response.headers.get("Last-Modified"),
        "first_hour_ending_utc": str(stamps[0]), "last_hour_ending_utc": str(stamps[-1]),
        "hour_count": len(stamps), "basin_count": len(basin_ids), "grid_cell_count": len(cells),
        "packed_scale_factor_mm": 0.01,
        "algorithm": "Original float32 meters-to-mm conversion; float64 cell-by-basin matrix product; float32 basin values; int16 packing at 0.01 mm.",
        "weights_renormalized": False,
    }
    if bounds is not None:
        widths = np.unique((bounds[:, 1] - bounds[:, 0]) / np.timedelta64(1, "h"))
        metadata["auxiliary_time_bounds_width_hours"] = widths.tolist()
        metadata["auxiliary_time_bounds_first"] = [str(value) for value in bounds[0]]
        metadata["auxiliary_time_bounds_note"] = (
            "The recovered pipeline uses the named 1hour_Accumulation variable unchanged. "
            "The archive's auxiliary time1_bounds can span three hours; these bounds "
            "are reported here, not used to divide or difference the hourly values."
        )
    return dataset, metadata


def safe_fetch(*args):
    try:
        return fetch_month(*args)
    except Exception as exc:
        # Remote exceptions can contain a signed request URI. Do not log it.
        raise RuntimeError(f"Month {args[0]} failed ({type(exc).__name__}); inputs were not replaced. Retry the same command.") from None


def atomic_netcdf(dataset, path):
    temporary = path.with_suffix(".tmp.nc")
    dataset.to_netcdf(temporary, engine="netcdf4", encoding=ENCODING)
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--weights", type=Path, default=ROOT / "data/preparation/era5_weights.csv")
    parser.add_argument("--basins", type=Path, default=ROOT / "data/preparation/basins.csv")
    parser.add_argument("--start-month", default="2000-12")
    parser.add_argument("--end-month", default="2020-12")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/raw/era5")
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--basin", type=int, action="append", help="Basin ID to include; repeat for several basins. Default: all basins in the table.")
    args = parser.parse_args()
    months = month_range(args.start_month, args.end_month)
    output = args.output_dir.resolve()
    if output in {ROOT.resolve(), (ROOT / "data").resolve()}:
        raise ValueError("Use a separate raw/cache output folder, not the published input directory")
    output.mkdir(parents=True, exist_ok=True)
    monthly_dir = output / "months"
    monthly_dir.mkdir(exist_ok=True)
    basin_ids, cells, matrix, sums = load_weights(args.weights, args.basins, args.basin)
    input_hashes = {"weights_sha256": sha256(args.weights), "basins_sha256": sha256(args.basins)}
    pending = []
    for month in months:
        path, sidecar = monthly_dir / f"{month}.nc", monthly_dir / f"{month}.json"
        if path.exists() and sidecar.exists():
            info = json.loads(sidecar.read_text())
            if info.get("output_sha256") != sha256(path) or info.get("method_version") != METHOD_VERSION or any(info.get(k) != v for k, v in input_hashes.items()):
                raise ValueError(f"Cached month {month} does not match inputs/method/checksum")
            with xr.open_dataset(path) as cached:
                if not np.array_equal(cached.basin.values, basin_ids) or not pd.DatetimeIndex(cached.time.values).equals(expected_hours(month)):
                    raise ValueError(f"Cached month {month} has incompatible coordinates")
        elif path.exists() or sidecar.exists():
            raise ValueError(f"Incomplete cached month {month}; remove its partial pair before retrying")
        else:
            pending.append(month)
    print(f"{len(basin_ids)} basins, {len(cells)} cells; {len(pending)} of {len(months)} months to retrieve", flush=True)
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {executor.submit(safe_fetch, month, basin_ids, cells, matrix): month for month in pending}
        for future in as_completed(futures):
            month = futures[future]
            dataset, metadata = future.result()
            path = monthly_dir / f"{month}.nc"
            atomic_netcdf(dataset, path)
            metadata.update(input_hashes)
            metadata["output_sha256"] = sha256(path)
            (monthly_dir / f"{month}.json").write_text(json.dumps(metadata, indent=2) + "\n")
            print(f"Saved {month}: {dataset.sizes['time']} hours", flush=True)
    pieces = []
    for month in months:
        path = monthly_dir / f"{month}.nc"
        if not path.exists():
            raise ValueError(f"Missing completed month {month}")
        pieces.append(xr.load_dataset(path))
    combined = xr.concat(pieces, dim="time")
    expected = pd.date_range(months[0].start_time, (months[-1] + 1).start_time, freq="h", inclusive="left")
    if not pd.DatetimeIndex(combined.time.values).equals(expected):
        raise ValueError("Combined monthly record has missing or duplicate hours")
    final_path = output / "era5_hourly_basin.nc"
    atomic_netcdf(combined, final_path)
    manifest = {
        "method_version": METHOD_VERSION, **input_hashes,
        "months": [str(month) for month in months], "basins": basin_ids.tolist(),
        "weight_sum_min_max": [float(sums.min()), float(sums.max())],
        "output_file": final_path.name, "output_sha256": sha256(final_path),
        "hour_count": combined.sizes["time"],
        "monthly_metadata": [f"months/{month}.json" for month in months],
        "credentials": "Public signing only; tokens are neither recorded nor required as user input.",
    }
    (output / "download_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Complete: {final_path} ({combined.sizes['time']} consecutive hours)", flush=True)


if __name__ == "__main__":
    main()

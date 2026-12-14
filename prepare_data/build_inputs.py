"""Combine downloaded basin means into the notebook's rainfall inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

import numpy as np
import pandas as pd
import xarray as xr

ROOT = Path(__file__).resolve().parents[1]


def daily_totals(values, hours, days, start_hour):
    # ERA5 timestamps mark the end of each hour.
    total = np.pad(np.cumsum(np.nan_to_num(values, nan=0).astype(np.float64), axis=1),
                   ((0, 0), (1, 0)))
    missing = np.pad(np.cumsum(~np.isfinite(values), axis=1), ((0, 0), (1, 0)))
    first = np.asarray((days + pd.Timedelta(hours=start_hour + 1) - hours[0])
                       // pd.Timedelta(hours=1))
    last = first + 24
    valid = (first >= 0) & (last <= len(hours))
    result = np.full((len(values), len(days)), np.nan, dtype=np.float32)
    sums = total[:, last[valid]] - total[:, first[valid]]
    sums[(missing[:, last[valid]] - missing[:, first[valid]]) > 0] = np.nan
    result[:, valid] = sums
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--daymet", type=Path, required=True)
    parser.add_argument("--hourly", type=Path, required=True)
    parser.add_argument("--basin-table", type=Path,
                        default=ROOT / "data/preparation/basins.csv")
    parser.add_argument("--start", default="2001-01-01")
    parser.add_argument("--end", default="2020-12-31")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--compare-to", type=Path,
                        help="Check the resulting daily values against an existing NetCDF")
    args = parser.parse_args()
    if args.output_dir.resolve() == (ROOT / "data").resolve():
        raise ValueError("Write to a separate directory before replacing the included data.")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    output = args.output_dir / "basin_daily.nc"
    hourly_output = args.output_dir / "era5_hourly_basin.nc"
    if output.exists() or hourly_output.exists():
        raise FileExistsError("The output directory already contains rainfall files.")

    with xr.open_dataset(args.daymet) as source:
        daymet = source.daymet.load()
    with xr.open_dataset(args.hourly) as source:
        hourly = source.era5_hourly.load()
    if not np.array_equal(daymet.basin, hourly.basin):
        raise ValueError("Daymet and ERA5 basin order differs.")
    days = pd.date_range(args.start, args.end, freq="D")
    hours = pd.DatetimeIndex(hourly.time.values)
    if not hours.is_unique or not np.all(np.diff(hours) == pd.Timedelta(hours=1)):
        raise ValueError("ERA5 needs a unique, continuous hourly calendar.")
    if not daymet.indexes["time"].is_unique or not days.isin(daymet.time.values).all():
        raise ValueError("Daymet needs every daily label in the requested period.")
    ids = daymet.basin.values
    catalog = pd.read_csv(args.basin_table).set_index("basin").loc[ids]
    # Preserve the original conversion before summing the packed hourly values.
    values = hourly.transpose("basin", "time").values.astype(np.float32)
    daily = xr.Dataset(
        {
            "daymet": (("basin", "time"),
                       daymet.sel(time=days).transpose("basin", "time").values.astype(np.float32)),
            "era5_utc": (("basin", "time"), daily_totals(values, hours, days, 0)),
            "era5_daymet_day": (("basin", "time"), daily_totals(values, hours, days, 12)),
        },
        coords={
            "basin": ids, "time": days,
            "lat": ("basin", catalog.lat.values),
            "lon": ("basin", catalog.lon.values),
            "area": ("basin", catalog.area.values),
            "region": ("basin", np.where(catalog.lat.values >= 37, "North", "South")),
        },
        attrs={
            "units": "mm per day, basin average",
            "daymet": "Daymet, mean of sampled native 1 km cells inside the original basin",
            "era5_utc": "ERA5 summed midnight to midnight UTC",
            "era5_daymet_day": "Legacy ERA5 12 UTC to 12 UTC totals, labeled by starting date; not used as the Daymet day",
        },
    )
    report = {
        "start": args.start, "end": args.end, "basins": len(ids),
        "inputs": {name: {"filename": path.name,
                           "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                   for name, path in (("daymet", args.daymet), ("hourly", args.hourly),
                                      ("basin_table", args.basin_table))},
        "daily_windows": "UTC and legacy noon totals; the analysis notebook independently constructs fixed local-standard days.",
    }
    if args.compare_to:
        with xr.open_dataset(args.compare_to) as reference:
            reference = reference.sel(basin=ids, time=days).load()
        comparison = {}
        for name in daily.data_vars:
            actual, expected = daily[name].values, reference[name].values
            difference = np.abs(actual - expected)
            comparison[name] = {
                "exact_values_and_missing_mask": bool(np.array_equal(actual, expected, equal_nan=True)),
                "maximum_absolute_difference_mm": float(np.nanmax(difference)),
            }
        report["comparison"] = comparison
        if not all(item["exact_values_and_missing_mask"] for item in comparison.values()):
            raise ValueError(f"Daily inputs differ from reference: {comparison}")
    daily.to_netcdf(output, encoding={name: {"zlib": True, "complevel": 5}
                                    for name in daily.data_vars})
    shutil.copy2(args.hourly, hourly_output)
    (args.output_dir / "build_provenance.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

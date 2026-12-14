# Preparing the basin rainfall data

The notebook runs from the included NetCDF files. These portable versions of the original preparation scripts show the earlier steps: selecting cells inside each basin, downloading rainfall, averaging it, and writing those files. They use the original study polygons and cell tables in `data/preparation/`.

The CSVs here are **spatial inputs**, not unexplained rainfall observations:

| Input | What it contains |
|---|---|
| `basins.csv` | The fixed 105-site study catalog: USGS basin ID, area in km², latitude and longitude |
| `basins_original.geojson` | Original, unsimplified basin polygons downloaded from USGS NLDI |
| `daymet_cells.csv` | The 48,840 selected native Daymet cell centers, with basin IDs and projected/geographic coordinates |
| `era5_weights.csv` | The 437 ERA5 cell–basin intersections and their averaging weights |

For Daymet, I project each polygon onto the native Daymet grid and select the 1 km cells whose centers lie inside it. Their daily precipitation values receive equal weight. The original download requires at least `floor(0.9 × number of cells)` available cells, with a minimum of one; in the included record, every available day has **all** selected cells. Daymet has 365 labels per year, so December 31 is missing in leap years. Missing dates stay missing.

For ERA5, I intersect each 0.25° cell with the basin in longitude/latitude, project each intersection into EPSG:5070, and divide its area by the basin area. The hourly basin mean is the sum of each cell's rainfall multiplied by its weight. The maps use simplified boundaries for regional display, but the averaging uses the original polygons.

## A small download check

From the repository root, install the additional preparation packages:

```bash
python -m pip install -r requirements-preparation.txt
```

Download Mill Brook's 63 Daymet cells for August 27, 2011 and compare the resulting basin mean with the included value:

```bash
python prepare_data/download_daymet.py \
  --basin 1414500 --start 2011-08-27 --end 2011-08-27 \
  --output-dir data/raw/daymet_example \
  --compare-to data/basin_daily.nc
```

Download ERA5 for the same basin in August 2011:

```bash
python prepare_data/download_era5.py \
  --basin 1414500 --start-month 2011-08 --end-month 2011-08 \
  --output-dir data/raw/era5_example
```

Combine that small example and check its daily totals:

```bash
python prepare_data/build_inputs.py \
  --daymet data/raw/daymet_example/daymet_basin_daily.nc \
  --hourly data/raw/era5_example/era5_hourly_basin.nc \
  --start 2011-08-27 --end 2011-08-27 \
  --output-dir data/rebuilt/example --compare-to data/basin_daily.nc
```

The services are public; neither download requires a personal account. The Daymet downloader keeps each raw response and its exact query. The ERA5 downloader saves monthly basin values and the source item, variable, grid information and checksum. It obtains temporary public access signatures in memory and does not save them. Repeating a download command reuses checked cached downloads.

## Rebuild the full record

The full Daymet download makes 48,840 pixel requests; it is much slower than running the notebook. ERA5 uses 241 monthly archives, including December 2000 before the analysis period. Output folders are separate from the included analysis inputs.

```bash
python prepare_data/build_geometry.py --output-dir data/rebuilt/geometry

python prepare_data/download_daymet.py \
  --start 2001-01-01 --end 2020-12-31 \
  --output-dir data/raw/daymet

python prepare_data/download_era5.py \
  --start-month 2000-12 --end-month 2020-12 \
  --output-dir data/raw/era5

python prepare_data/build_inputs.py \
  --daymet data/raw/daymet/daymet_basin_daily.nc \
  --hourly data/raw/era5/era5_hourly_basin.nc \
  --output-dir data/rebuilt/rainfall
```

The download commands default to the recovered original cell tables. To use the tables just regenerated from the polygons, add `--cells data/rebuilt/geometry/daymet_cells.csv` to the Daymet command and `--weights data/rebuilt/geometry/era5_weights.csv` to the ERA5 command.

`build_inputs.py` writes `basin_daily.nc` and copies the packed `era5_hourly_basin.nc`. The daily file retains the original UTC and legacy noon-to-noon ERA5 variables for compatibility. **The analysis notebook calculates fixed local-standard days directly from the hourly input.** The legacy name `era5_daymet_day` does not establish Daymet's observation window.

The recovered hourly record ends at 23 UTC on December 31, 2020. A daily window needing hours beyond that endpoint remains missing; it is never treated as a complete total. Daymet also has no December 31 label in that leap year.

## Sources and verification

- Daymet: [ORNL single-pixel service](https://daymet.ornl.gov/web_services), requesting `prcp` at the original five-decimal latitude/longitude pairs. Current response headers identify [Version 4 R1](https://doi.org/10.3334/ORNLDAAC/2129), consistent with the original file attributes.
- ERA5: [Planetary Computer](https://planetarycomputer.microsoft.com/dataset/era5-pds), monthly forecast items `era5-pds-YYYY-MM-fc`, variable `precipitation_amount_1hour_Accumulation`. Meters are converted to millimeters before area weighting. Output is packed at 0.01 mm precision.
- Boundaries: [USGS NLDI](https://api.water.usgs.gov/nldi/linked-data/nwissite/), using `/USGS-{eight-digit-site}/basin` for each catalog ID. The original responses are retained as the bundled polygons. The 105-site catalog is a fixed subset of the earlier CAMELS study selection, not a claim to include every eligible eastern basin.

Rebuilding the daily files from the original saved Daymet accumulators and ERA5 hourly data reproduces all included rainfall values and missing dates exactly. The regenerated geometries and averaging tables were also checked against the originals. Small downloads from the live services were checked separately; details are in [verification.json](verification.json).

The historical per-pixel responses and their retrieval timestamps were not retained. The new scripts preserve this information for future downloads. Current services can revise data, so a future download need not be byte-for-byte identical to the included files. The fixed inputs keep the submitted analysis reproducible.

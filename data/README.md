# Data sources and preparation

These files are the inputs to `final_project.ipynb`. The notebook regenerates its figures and result tables from the bundled data without credentials. Checksums, exact event queries, and map-source metadata are recorded in `data_manifest.json`; manifest paths are relative to the repository root.

## Basin precipitation and boundaries

| File | Contents and preparation |
|---|---|
| `basin_daily.nc` | Daily values for 105 CAMELS catchments, 2001–2020. The Daymet field is the mean of sampled native 1 km cells contributing to each basin. The file also retains older ERA5 daily aggregations. |
| `era5_hourly_basin.nc` | ERA5 basin means using grid-cell overlap area weights, in millimeters for the hour ending at each UTC timestamp. Coverage is 1 December 2000 through 31 December 2020. The packed file stores values at 0.01 mm increments. |
| `basins_east.geojson` | Display boundaries for the 105 study catchments: USGS NLDI polygons simplified by 0.002° with topology preserved. These are not the polygons used to calculate rainfall weights. |
| `preparation/basins.csv` | The fixed 105-site catalog recovered from the original project, with basin ID, area, outlet latitude, and outlet longitude. |
| `preparation/basins_original.geojson` | The 105 original, unsimplified USGS NLDI polygons used for cell selection and overlap weights. |
| `preparation/daymet_cells.csv` | The 48,840 selected Daymet cells, with basin membership, original grid indices, projected coordinates, and request coordinates. |
| `preparation/era5_weights.csv` | The 437 basin/grid-cell overlap weights for the study's 0.25° ERA5 cells. |

The recovered extraction code uses the [ORNL DAAC single-pixel service](https://daymet.ornl.gov/web_services) for [Daymet V4 R1](https://doi.org/10.3334/ORNLDAAC/2129) and [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/dataset/era5-pds) for [ERA5](https://doi.org/10.1002/qj.3803). These are separate from the Earth Engine downloads used for the Irene maps. The sites are from the original project's [CAMELS](https://doi.org/10.5194/hess-21-5293-2017) selection, east of 100°W and smaller than 2,000 km². Their extraction polygons came from the public [USGS NLDI basin service](https://api.water.usgs.gov/nldi/linked-data/nwissite/USGS-01414500/basin), not from a CAMELS boundary archive. Preparation starts from the preserved 105-site catalog rather than selecting a new set of sites from a current service.

Daymet cells were selected on the original 1 km Lambert conformal grid where each center was covered by its basin polygon. Each selected cell receives equal weight. A daily mean is retained when the valid count is at least `max(1, floor(0.9 × selected cells))`; every available day in the recovered cache actually has all selected cells. The 48,840 memberships contain no shared-cell duplicates. ERA5 weights are the area of each basin/grid-cell intersection divided by basin area, measured in EPSG:5070 after intersecting in longitude/latitude.

The public downloaders `prepare_data/download_daymet.py` and `prepare_data/download_era5.py`, geometry reconstruction in `prepare_data/build_geometry.py`, and `prepare_data/build_inputs.py` make the upstream steps explicit. See the [preparation guide](../prepare_data/README.md) for commands and verification. The downloaders retain new requests and cached responses; the notebook itself still runs entirely from bundled inputs.

Reconstructing Daymet from the recovered full-record sums and cell counts reproduces every submitted value and missing date exactly. All 48,840 original cell downloads were marked complete. A separate live check on 14 December 2026 retrieved all 63 Mill Brook cells for 27 August 2011 and reproduced the submitted mean exactly: 126.29 mm. Those response headers identify V4 R1, consistent with the original cache attributes. This one-day check is not a full 2001–2020 redownload. Historical raw pixel responses and their individual retrieval timestamps were not retained, and the live service is not version-pinned.

A fresh ERA5 download for all 105 basins in August 2011 reproduced all 78,120 packed hourly values exactly. The daily aggregation from the original hourly cache also reproduced both saved ERA5 daily fields exactly. The [verification record](../prepare_data/verification.json) distinguishes these checks from a full new download.

The Daymet parser preserves the source year/day-of-year labels on a Gregorian calendar. December 31 is absent in the five leap years in this period, leaving 7,300 available dates per basin; missing dates remain missing.

The final analysis reconstructs ERA5 local-standard days from the hourly input. The legacy `era5_daymet_day` variable in `basin_daily.nc` actually contains noon-to-noon UTC totals and is not used as a Daymet-aligned day.

## Basin time zones

`basin_standard_time_zones.csv` contains the USGS outlet station's fixed standard zone: 62 Eastern and 43 Central catchments. The source is `sourceInfo.timeZoneInfo.defaultTimeZone` in public [USGS NWIS daily-values responses](https://waterservices.usgs.gov/nwis/dv/) retrieved on 8 December 2026. All 105 rows were checked against the cached source metadata. The manifest includes the exact API query URLs and original response checksums.

The fields `zone` and `utc_offset` are copied from USGS; `era5_start_hour_utc` is computed from the offset. Thus local-standard midnight begins at 05 UTC or 06 UTC. Daylight saving time is not applied. The discharge observations returned with that metadata are not inputs to the precipitation analysis.

## Hurricane Irene fields

| File | Source and temporal definition |
|---|---|
| `irene_daymet_daily.nc` | Earth Engine [Daymet V4](https://developers.google.com/earth-engine/datasets/catalog/NASA_ORNL_DAYMET_V4), variable `prcp`, reported daily labels 27 and 28 August 2011. The illustrated field uses 27 August. |
| `irene_era5_local_standard_20110827.nc` | Earth Engine [ERA5 hourly](https://developers.google.com/earth-engine/datasets/catalog/ECMWF_ERA5_HOURLY), variable `total_precipitation`: 24 hour-ending values from 06 UTC on 27 August through 05 UTC on 28 August 2011, converted from meters to millimeters. The physical accumulation is 05 UTC to 05 UTC, matching Eastern local-standard midnight. |

Both event fields retain their native grids, projections, query windows, and download metadata. Daymet's reported day is nominally local midnight to midnight; residual gauge observation-time uncertainty remains. These files were retrieved through an authenticated Earth Engine account, but the cached inputs require no account. No credential is included. Tiny negative ERA5 roundoff values remain in the raw input and are shown as zero only when plotting.

## Map inputs

- `maps/terrain/`: two [USGS 3DEP](https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer) elevation subsets retrieved on 10 December 2026 using public `exportImage` requests. The service resampled raw floating-point elevations to the display grids. Missing data and omitted TIFF tiles were masked, not filled. Exact requests and orientation checks are in the accompanying provenance file. Temporary returned TIFF URLs may expire; the recorded export requests are the reproducible service queries. Terrain is geographic context only.
- `maps/daymet/`: the 63 original Mill Brook Daymet sampling centers and their native projected coordinates. The grid footprints are reconstructed as 1 km squares. All 63 centers are inside the original NLDI polygon; 62 are inside the simplified display polygon. All footprints intersect the basin, and the original selection is preserved. These are grid cells, not weather-station locations.
- `maps/shapefiles/natural_earth/`: [Natural Earth](https://www.naturalearthdata.com/downloads/) 1:50m coastlines, state/province boundaries, and international land boundaries copied from the Cartopy cache. Individual file checksums and standard download URLs are in the manifest; the original cache version and download date were not recorded.

All computed comparison, date-proximity, amount-curve, summary, and bootstrap CSVs are derived notebook outputs.

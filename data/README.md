# Data sources and preparation

These files are the inputs to `final_project.ipynb`. The notebook regenerates its figures and result tables from the bundled data without credentials. Checksums, exact event queries, and map-source metadata are recorded in `data_manifest.json`; manifest paths are relative to the repository root.

## Basin precipitation and boundaries

| File | Contents and preparation |
|---|---|
| `basin_daily.nc` | Daily values for 105 CAMELS catchments, 2001–2020. The Daymet field is the mean of sampled native 1 km cells contributing to each basin. The file also retains older ERA5 daily aggregations. |
| `era5_hourly_basin.nc` | ERA5 basin means using grid-cell overlap area weights, in millimeters for the hour ending at each UTC timestamp. Coverage is 1 December 2000 through 31 December 2020. The packed file stores values at 0.01 mm increments. |
| `basins_east.geojson` | The supplied 105 CAMELS catchment boundaries, east of 100°W and smaller than 2,000 km², stored as longitude/latitude polygons. |

The original project documentation identifies the [ORNL DAAC single-pixel service](https://daymet.ornl.gov/web_services) for Daymet and [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/dataset/era5-pds) for ERA5. They are separate from the Earth Engine downloads used for the Irene maps. Dataset references are [Daymet V4](https://doi.org/10.3334/ORNLDAAC/1840), [ERA5](https://doi.org/10.1002/qj.3803), and [CAMELS](https://doi.org/10.5194/hess-21-5293-2017); the [CAMELS provider page](https://ral.ucar.edu/dataset/camels-catchment-attributes-and-meteorology-large-sample-studies-dataset-downloads) documents source downloads.

These three files were supplied as prepared inputs. The original acquisition code, exact raw-file requests, retrieval dates, all-basin cell/weight tables, and CAMELS source archive were not supplied. Their documented origin and checksums are preserved; this repository reproduces the analysis from these files, not the original raw-data preparation.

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
- `maps/daymet/`: the 63 original Mill Brook Daymet sampling centers and their native projected coordinates. The grid footprints are reconstructed as 1 km squares. All footprints intersect the basin; 62 centers are inside the current planar polygon. The original selection is preserved. These are grid cells, not weather-station locations.
- `maps/shapefiles/natural_earth/`: [Natural Earth](https://www.naturalearthdata.com/downloads/) 1:50m coastlines, state/province boundaries, and international land boundaries copied from the Cartopy cache. Individual file checksums and standard download URLs are in the manifest; the original cache version and download date were not recorded.

All computed comparison, date-proximity, amount-curve, summary, and bootstrap CSVs are derived notebook outputs. Earlier IMERG, discharge, validation-pilot, UTC event-map, and bootstrap-cache files are outside this submission's inputs.

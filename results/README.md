# Calculated results

The notebook writes these tables from the inputs in `data/`. They are not separate rainfall datasets or manually entered results. Running all cells overwrites them.

| File | What is saved |
|---|---|
| `top20_basin_comparisons.csv` | The two amount ratios and shared-date counts for each basin, season, daily shift, and accumulation length. |
| `top20_summary.csv` | Medians of the basin metrics for each season, shift, and accumulation length. |
| `top20_regions.csv` | The same summaries split north/south of 37°N. |
| `top20_nearest_dates.csv` | Each selected Daymet date and its nearest selected ERA5 date in the same basin and season. |
| `top20_date_proximity.csv` | Seasonal percentages with an exact match, a match 1–3 days away, or none within three days. |
| `rainfall_level_curves.csv` | Separately ranked ERA5/Daymet amount ratios at each percentile within each basin and season. |
| `rainfall_level_groups.csv` | Basin counts and summaries for the weak-date-correspondence groups. |
| `top20_year_bootstrap.csv` | Estimates and 95% intervals from 1,000 shared calendar-year resamples. |
| `basin_standard_time_zones.csv` | A copy of the USGS outlet time-zone metadata used in the run. |
| `analysis_summary.json` | The calculated summaries and figure filenames in one machine-readable file. |

Ratios are stored as fractions: 0.83 means 83%. `date_overlap` is the shared-date count divided by 20. The notebook captions define the plotted selections and summaries.

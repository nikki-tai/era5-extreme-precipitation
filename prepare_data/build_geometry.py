"""Rebuild the study's sampling cells and display boundaries offline.

The fixed basin catalog and original, unsimplified USGS NLDI polygons are
the inputs. Simplification is used only for the displayed basin outlines.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import transform


ROOT = Path(__file__).resolve().parents[1]
DAYMET_CRS = (
    "+proj=lcc +lat_1=25 +lat_2=60 +lat_0=42.5 +lon_0=-100 "
    "+x_0=0 +y_0=0 +datum=WGS84 +units=m +no_defs"
)
X0, DX = -4560250.0, 1000.0
Y0, DY = 4984000.0, -1000.0
TO_LCC = Transformer.from_crs("EPSG:4326", DAYMET_CRS, always_xy=True)
TO_LONLAT = Transformer.from_crs(DAYMET_CRS, "EPSG:4326", always_xy=True)
TO_EQUAL_AREA = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)
MILL_BROOK = 1414500


def project(geometry, transformer):
    return transform(transformer.transform, geometry)


def axis_centers(vmin, vmax, origin, spacing):
    spacing = abs(spacing)
    first = math.ceil((vmin - origin) / spacing - 1e-9)
    last = math.floor((vmax - origin) / spacing + 1e-9)
    if last < first:
        return np.array([])
    return origin + np.arange(first, last + 1) * spacing


def daymet_cells(basin, geometry):
    projected = project(geometry, TO_LCC)
    minx, miny, maxx, maxy = projected.bounds
    xs = axis_centers(minx, maxx, X0, DX)
    ys = axis_centers(miny, maxy, Y0, DY)
    rows = []
    # Keep the original ordering: south-to-north rows, then west-to-east cells.
    for y in ys:
        for x in xs:
            if projected.covers(Point(float(x), float(y))):
                lon, lat = TO_LONLAT.transform(float(x), float(y))
                ix = int(round((float(x) - X0) / DX))
                iy = int(round((float(y) - Y0) / DY))
                rows.append((basin, ix, iy, float(x), float(y), float(lat), float(lon)))
    return rows


def era5_weights(basin, geometry):
    dlon = dlat = 0.25
    hlon, hlat = dlon / 2, dlat / 2
    minx, miny, maxx, maxy = geometry.bounds
    lons = np.arange(
        math.floor((minx - hlon) / dlon) * dlon,
        maxx + hlon + dlon,
        dlon,
    )
    lats = np.arange(
        math.floor((miny - hlat) / dlat) * dlat,
        maxy + hlat + dlat,
        dlat,
    )
    lons = np.unique(np.round(lons / dlon) * dlon)
    lats = np.unique(np.round(lats / dlat) * dlat)
    basin_area = project(geometry, TO_EQUAL_AREA).area
    if basin_area <= 0:
        raise ValueError(f"Basin {basin:08d} has no positive area")

    rows = []
    for lat in lats:
        for lon in lons:
            cell = box(lon - hlon, lat - hlat, lon + hlon, lat + hlat)
            # The original calculation intersects in lon/lat before measuring area.
            intersection = geometry.intersection(cell)
            if intersection.is_empty:
                continue
            area = project(intersection, TO_EQUAL_AREA).area
            if area > 0:
                rows.append(
                    (basin, "ERA5", round(float(lat), 6), round(float(lon), 6),
                     float(area) / basin_area)
                )
    if not rows:
        raise ValueError(f"Basin {basin:08d} has no intersecting ERA5 cells")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--basin-table", type=Path, default=ROOT / "data/preparation/basins.csv"
    )
    parser.add_argument(
        "--geometries", type=Path,
        default=ROOT / "data/preparation/basins_original.geojson",
    )
    parser.add_argument(
        "--output-dir", type=Path, required=True,
        help="Separate directory for regenerated files; existing inputs are not overwritten.",
    )
    parser.add_argument(
        "--basin", type=int, action="append",
        help="Limit the calculation to this basin ID; repeat for several basins.",
    )
    args = parser.parse_args()
    output = args.output_dir.resolve()
    if output in {args.basin_table.resolve().parent, args.geometries.resolve().parent}:
        parser.error("--output-dir must differ from the input directories")

    catalog = pd.read_csv(args.basin_table)
    missing_columns = {"basin", "area", "lat", "lon"} - set(catalog.columns)
    if missing_columns:
        parser.error(f"Basin catalog is missing columns: {sorted(missing_columns)}")
    basin_numbers = pd.to_numeric(catalog.basin, errors="raise")
    if basin_numbers.isna().any() or not np.equal(basin_numbers, basin_numbers.astype(int)).all():
        parser.error("Basin IDs must be integers")
    catalog["basin"] = basin_numbers.astype(int)
    if catalog.basin.duplicated().any():
        parser.error("The basin catalog contains duplicate IDs")
    if args.basin:
        requested = set(args.basin)
        missing = requested - set(catalog.basin)
        if missing:
            parser.error(f"Basin IDs absent from the study catalog: {sorted(missing)}")
        catalog = catalog[catalog.basin.isin(requested)]
    catalog = catalog.sort_values("basin", kind="stable").reset_index(drop=True)
    if catalog.empty:
        parser.error("The basin selection is empty")

    collection = json.loads(args.geometries.read_text())
    features = {}
    for feature in collection["features"]:
        basin = int(feature["properties"]["basin"])
        if basin in features:
            raise ValueError(f"Duplicate geometry for basin {basin:08d}")
        features[basin] = feature
    missing = set(catalog.basin) - set(features)
    if missing:
        parser.error(f"No original geometry for basin IDs: {sorted(missing)}")

    point_rows, weight_rows, display_features = [], [], []
    for basin in catalog.basin:
        basin = int(basin)
        geometry = shape(features[basin]["geometry"])
        points = daymet_cells(basin, geometry)
        weights = era5_weights(basin, geometry)
        if not points:
            raise ValueError(f"Basin {basin:08d} contains no Daymet cell centers")
        point_rows.extend(points)
        weight_rows.extend(weights)
        display_features.append({
            "type": "Feature",
            "properties": {"basin": basin},
            "geometry": mapping(geometry.simplify(0.002, preserve_topology=True)),
        })

    points = pd.DataFrame(
        point_rows, columns=["basin", "ix", "iy", "x", "y", "lat", "lon"]
    )
    weights = pd.DataFrame(
        weight_rows, columns=["basin", "product", "lat", "lon", "weight"]
    )
    output.mkdir(parents=True, exist_ok=True)
    points.to_csv(output / "daymet_cells.csv", index=False)
    weights.to_csv(output / "era5_weights.csv", index=False)
    display = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": display_features,
    }
    (output / "basins_east.geojson").write_text(json.dumps(display) + "\n")
    if MILL_BROOK in set(catalog.basin):
        points.loc[points.basin.eq(MILL_BROOK), ["lat", "lon"]].to_csv(
            output / "example_daymet_cells.csv", index=False
        )
        weights.loc[weights.basin.eq(MILL_BROOK), ["lat", "lon", "weight"]].to_csv(
            output / "example_era5_cells.csv", index=False
        )
    print(
        f"Wrote {len(catalog)} basin outlines, {len(points)} Daymet cells and "
        f"{len(weights)} ERA5 weights to {output}"
    )


if __name__ == "__main__":
    main()

"""Shared settings of the pipeline. To make the area larger, change BOX and run the pipeline again."""
import json
from pathlib import Path

BOX = (9.150, 47.654, 9.224, 47.6985)   # west, south, east, north: Paradies to Hörnle, border to St. Katharina
CITY = "Konstanz"       # only places inside the municipality
BUFFER_M = 800          # margin around the area, so that obstacles outside (also in Kreuzlingen) still count
RES = 0.5               # raster cell, metres
AZ0, AZ_STEP, N_AZ = 48.0, 2.0, 133   # bin centres 48, 50 ... 312 degrees from true north
EYE_HEIGHT = 1.2        # head of a seated guest above the ground, metres
N_POINTS = 5            # sample points per place
ELEV_QUANT = 0.26       # degrees per step in horizon.bin: 255 steps reach 66.3, the sun of Konstanz at most 65.8

CRS = "EPSG:25832"      # ETRS89 / UTM 32N; heights DHHN2016

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
BUILD = ROOT / "data" / "build"
DOCS = ROOT / "docs"
DOCS_DATA = DOCS / "data"
TILES = DOCS / "tiles"

DSM, DTM, CLS = BUILD / "dsm.npy", BUILD / "dtm.npy", BUILD / "cls.npy"
GRID = BUILD / "grid.json"
OSM = RAW / "osm.json"
VENUE_POINTS = BUILD / "venues_points.json"

for _d in (RAW, BUILD, DOCS_DATA, TILES):
    _d.mkdir(parents=True, exist_ok=True)


def extent():
    """(xmin, ymin, xmax, ymax) in metres: the area + buffer, snapped outwards to 100 m."""
    from pyproj import Transformer
    b = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform_bounds(*BOX)
    return (*(int((v - BUFFER_M) // 100 * 100) for v in b[:2]), *(int(-(-(v + BUFFER_M) // 100) * 100) for v in b[2:]))


if __name__ == "__main__":
    x0, y0, x1, y1 = extent()
    print("extent", (x0, y0, x1, y1), f"{(x1 - x0) / 1000} x {(y1 - y0) / 1000} km")

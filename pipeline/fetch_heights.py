"""Download the open height data on both sides of the border (data/raw/lgl, data/raw/swiss).

Baden-Wuerttemberg (LGL): DOM1 surface, DGM1 terrain (1 m), LoD2 buildings (CityGML), 2 km tiles, EPSG:25832, DHHN2016.
Switzerland (swisstopo): swissSURFACE3D raster and swissALTI3D (0.5 m), 1 km tiles, EPSG:2056, LN02.
Copernicus GLO-30: hills far away. Files that exist are not loaded again. Tiles only over the lake may not exist (404).
"""
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor

import requests
from pyproj import Transformer

from . import config as C

LGL = "https://opengeodata.lgl-bw.de/data/{}_32_{}_{}_2_bw.zip"
LGL_KINDS = ("dgm/dgm1", "dom1/dom1", "lod2/LoD2")
STAC = "https://data.geo.admin.ch/api/stac/v0.9/collections/{}/items"
SWISS = {"dsm": "ch.swisstopo.swisssurface3d-raster", "dtm": "ch.swisstopo.swissalti3d"}
GLO30 = "https://copernicus-dem-30m.s3.amazonaws.com/{0}/{0}.tif"
UA = {"User-Agent": "sun-pipeline/1.0"}


def save(url, path, missing_ok=False):
    """Download to a .part file first, so a stop never leaves half a file. Returns a short status."""
    if path.exists():
        return "kept"
    path.parent.mkdir(parents=True, exist_ok=True)
    for k in range(4):
        try:
            with requests.get(url, headers=UA, stream=True, timeout=60) as r:
                if r.status_code == 404 and missing_ok:
                    return "none"
                r.raise_for_status()
                part = path.with_suffix(path.suffix + ".part")
                with open(part, "wb") as f:
                    for b in r.iter_content(1 << 20):
                        f.write(b)
            if path.suffix == ".zip" and not zipfile.is_zipfile(part):
                raise ValueError("not a zip file")
            part.replace(path)
            return f"{path.stat().st_size / 1e6:.1f} MB"
        except (requests.RequestException, ValueError):
            if k == 3:
                raise


def lgl_jobs(kinds=LGL_KINDS):
    x0, y0, x1, y1 = C.extent()
    first = lambda v, odd: (int(v // 1000) - odd) // 2 * 2 + odd     # tiles start at odd km east, even km north
    for kind in kinds:
        for e in range(first(x0, 1), int(-(-x1 // 1000)), 2):
            for n in range(first(y0, 0), int(-(-y1 // 1000)), 2):
                url = LGL.format(kind, e, n)
                yield url, C.RAW / "lgl" / url.rsplit("/", 1)[1], True


def swiss_jobs():
    w, s, e, n = Transformer.from_crs(C.CRS, "EPSG:4326", always_xy=True).transform_bounds(*C.extent())
    for kind, coll in SWISS.items():
        url, params, best = STAC.format(coll), {"bbox": f"{w},{s},{e},{n}", "limit": 100}, {}
        while url:
            r = requests.get(url, params=params, headers=UA, timeout=60)
            r.raise_for_status()
            d = r.json()
            for f in d["features"]:
                _, year, tile = f["id"].rsplit("_", 2)
                href = next((a["href"] for k, a in f["assets"].items() if k.endswith("_0.5_2056_5728.tif")), None)
                if href and year > best.get(tile, ("",))[0]:
                    best[tile] = year, href                      # the newest flight wins
            url, params = next((l["href"] for l in d["links"] if l["rel"] == "next"), None), None
        for tile, (_, href) in sorted(best.items()):
            yield href, C.RAW / "swiss" / f"{kind}_{tile}.tif", False


def far_jobs():
    for lat in (46, 47, 48):
        for lon in (8, 9, 10):
            name = f"Copernicus_DSM_COG_10_N{lat}_00_E{lon:03d}_00_DEM"
            yield GLO30.format(name), C.RAW / "glo30" / f"{name}.tif", False


def main():
    jobs = [*lgl_jobs(), *swiss_jobs(), *far_jobs()]
    if "--photos" in sys.argv:                                   # aerial pictures, only for checks by eye
        jobs += lgl_jobs(("dop20/dop20rgb",))
    with ThreadPoolExecutor(6) as ex:
        for (url, path, _), state in zip(jobs, ex.map(lambda j: save(*j), jobs)):
            print(f"{state:>10}  {path.name}", flush=True)


if __name__ == "__main__":
    main()

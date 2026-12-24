"""Pictures for checks by eye: aerial photo beside surface and classes.  inspect_area.py lon lat size_m [out.png] [--points]
Red = solid, green = vegetation, grey = ground, brightness = height above ground. Points = the 5 points of each place."""
import json
import re
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import config as C  # noqa: E402

TO = Transformer.from_crs("EPSG:4326", C.CRS, always_xy=True).transform


def photo(x0, y0, x1, y1, px):
    """Aerial picture of a box in EPSG:25832, px pixels per metre."""
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import from_bounds
    out = np.zeros((round((y1 - y0) * px), round((x1 - x0) * px), 3), "u1")
    for f in (C.RAW / "lgl").glob("dop20rgb_*.zip"):
        e, n = (int(v) * 1000 for v in re.search(r"_32_(\d+)_(\d+)_2", f.name).groups())
        if e >= x1 or e + 2000 <= x0 or n >= y1 or n + 2000 <= y0:
            continue
        for name in zipfile.ZipFile(f).namelist():
            m = re.search(r"_32_(\d+)_(\d+)_1_bw\w*\.tif$", name)
            if not m:
                continue
            e, n = int(m[1]) * 1000, int(m[2]) * 1000
            a0, b0, a1, b1 = max(x0, e), max(y0, n), min(x1, e + 1000), min(y1, n + 1000)
            if a0 >= a1 or b0 >= b1:
                continue
            with rasterio.open(f"zip://{f}!/{name}") as d:
                r = d.read((1, 2, 3), window=from_bounds(a0, b0, a1, b1, d.transform), resampling=Resampling.bilinear,
                           out_shape=(3, max(1, round((b1 - b0) * px)), max(1, round((a1 - a0) * px))))
            r = r.transpose(1, 2, 0)
            i, j = round((y1 - b1) * px), round((a0 - x0) * px)
            r = r[:out.shape[0] - i, :out.shape[1] - j]
            out[i:i + r.shape[0], j:j + r.shape[1]] = r
    return out


def classes(x0, y0, x1, y1, px):
    g = json.loads(C.GRID.read_text())
    r0, r1 = round((g["y1"] - y1) / C.RES), round((g["y1"] - y0) / C.RES)
    c0, c1 = round((x0 - g["x0"]) / C.RES), round((x1 - g["x0"]) / C.RES)
    dsm, dtm, cls = (np.load(f, "r")[r0:r1, c0:c1] for f in (C.DSM, C.DTM, C.CLS))
    v = np.clip(.35 + (dsm - dtm) / 25, .35, 1)[..., None]
    col = np.array([[200, 200, 200], [255, 90, 70], [90, 200, 80]])[cls] * v
    return np.asarray(Image.fromarray(col.astype("u1")).resize((round((x1 - x0) * px), round((y1 - y0) * px)), Image.NEAREST))


def panel(lon, lat, size, points=False, px=None):
    x, y = (round(v) for v in TO(lon, lat))
    px = px or min(5, 900 / size)
    b = x - size // 2, y - size // 2, x + size // 2, y + size // 2
    im = Image.fromarray(np.hstack([photo(*b, px), classes(*b, px)]))
    if points and C.VENUE_POINTS.exists():
        d, w = ImageDraw.Draw(im), im.width // 2
        for v in json.loads(C.VENUE_POINTS.read_text()):
            for k, (a, c) in enumerate(v["points"]):
                if b[0] < a < b[2] and b[1] < c < b[3]:
                    for off in (0, w):
                        u, t = (a - b[0]) * px + off, (b[3] - c) * px
                        d.ellipse((u - 3, t - 3, u + 3, t + 3), fill="yellow", outline="black")
                        if k == 2:
                            d.text((u + 5, t - 5), v.get("name", "")[:24], fill="white", stroke_width=2, stroke_fill="black")
    return im


if __name__ == "__main__":
    a = [s for s in sys.argv[1:] if not s.startswith("--")]
    panel(float(a[0]), float(a[1]), int(a[2]), "--points" in sys.argv).save(a[3] if len(a) > 3 else "shots/area.png")

"""Build the rasters dsm.npy, dtm.npy, cls.npy (0.5 m) from the downloads of both countries.

Germany: the surface model has only 1 m cells and keeps the HIGHEST laser point of each cell, so every house is up to
1 m too fat. In lanes of 3 to 4 m that matters. Therefore the houses are drawn from LoD2 (vector roofs) and the
ring around them goes back to what stands beside: ground or tree. LoD2 is also newer than the flight (2020).
Switzerland: 0.5 m surface, class from OSM footprints and from the smoothness of the surface.

The point classes are not open data here. "Vegetation" is: high, not in a building, not smooth.
Heights: LN02 is moved to DHHN2016 with the median difference of the two terrain models along the border.
"""
import json
import math
import re
import time
import zipfile
from concurrent.futures import ProcessPoolExecutor
from xml.etree import ElementTree as ET

import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject, transform_bounds
from scipy import ndimage as ndi

from . import config as C

LOW = 2.0          # lower things are "ground/low", metres
RING = 2           # cells around a house that the 1 m surface smears (1 m)
SMOOTH = 0.25      # a roof is smoother than this (median second difference, metres), a crown is not
SMOOTH_M2 = 40     # smaller smooth things are not taken for a building
NS = "{http://www.opengis.net/gml}"


class Grid:
    def __init__(self):
        self.x0, self.y0, self.x1, self.y1 = C.extent()
        self.w, self.h = round((self.x1 - self.x0) / C.RES), round((self.y1 - self.y0) / C.RES)
        self.t = from_origin(self.x0, self.y1, C.RES, C.RES)

    def paste(self, m, tile, x, y1, res):
        """Put a tile (west edge x, north edge y1, cell res) into m; every cell is repeated to 0.5 m."""
        k = round(res / C.RES)
        a = np.repeat(np.repeat(tile, k, 0), k, 1)
        r, c = round((self.y1 - y1) / C.RES), round((x - self.x0) / C.RES)
        r0, c0, r1, c1 = max(r, 0), max(c, 0), min(r + a.shape[0], self.h), min(c + a.shape[1], self.w)
        if r0 < r1 and c0 < c1:
            part = a[r0 - r:r1 - r, c0 - c:c1 - c]
            ok = np.isfinite(part)
            m[r0:r1, c0:c1][ok] = part[ok]


def files(kind):
    return sorted((C.RAW / "lgl").glob(f"{kind}_*.zip"))


def lgl_tiles(f):
    """[(array, x, north, res)] of every 1 km tile inside a zip file."""
    out = []
    with zipfile.ZipFile(f) as z:
        for n in z.namelist():
            km = re.search(r"_32_(\d+)_(\d+)_1_bw", n)
            if n.endswith(".tif"):
                with MemoryFile(z.read(n)) as mf, mf.open() as d:
                    a = d.read(1).astype("f4")
                    if d.nodata is not None:
                        a[a == np.float32(d.nodata)] = np.nan
                    out.append((a, d.bounds.left, d.bounds.top, d.res[0]))
            elif n.endswith(".xyz"):
                v = np.array(z.read(n).split(), "f8").reshape(-1, 3)
                x, y = int(km[1]) * 1000, int(km[2]) * 1000 + 1000
                a = np.full((1000, 1000), np.nan, "f4")
                a[np.floor(y - v[:, 1]).astype(int), np.floor(v[:, 0] - x).astype(int)] = v[:, 2]
                out.append((a, x, y, 1.0))
    return out


def swiss_tile(f):
    """One Swiss tile on our grid: [(array, x, north, res)]."""
    g = Grid()
    with rasterio.open(f) as d:
        x0, y0, x1, y1 = transform_bounds(d.crs, C.CRS, *d.bounds)
        x0, y1 = math.floor(x0) - 1, math.ceil(y1) + 1
        w, h = round((x1 + 1 - x0) / C.RES), round((y1 - y0 + 1) / C.RES)
        if x0 >= g.x1 or x1 <= g.x0 or y0 >= g.y1 or y1 <= g.y0:
            return []
        a = np.full((h, w), np.nan, "f4")
        reproject(rasterio.band(d, 1), a, dst_transform=from_origin(x0, y1, C.RES, C.RES), dst_crs=C.CRS, dst_nodata=np.nan,
                  resampling=Resampling.nearest if f.name.startswith("dsm") else Resampling.bilinear)
    return [(a, x0, y1, C.RES)]


class Part(Grid):
    """The piece of the grid under one 2 km tile."""
    def __init__(self, x, y):
        self.x0, self.y0, self.x1, self.y1 = x, y, x + 2000, y + 2000
        self.w = self.h = round(2000 / C.RES)


def lod2(f):
    """One CityGML file: (roof height or nan, footprint mask, x, north, number of roofs), planes at the cell centres."""
    km = re.search(r"_32_(\d+)_(\d+)_2_bw", f.name)
    g = Part(int(km[1]) * 1000, int(km[2]) * 1000)
    roof, fp, n = np.full((g.h, g.w), np.nan, "f4"), np.zeros((g.h, g.w), bool), 0
    with zipfile.ZipFile(f) as z:
        for name in z.namelist():
            if not name.endswith((".gml", ".xml")):
                continue
            for _, e in ET.iterparse(z.open(name)):
                kind = e.tag.rsplit("}", 1)[-1]
                if kind not in ("RoofSurface", "GroundSurface"):
                    if kind == "cityObjectMember":
                        e.clear()
                    continue
                for poly in e.iter(NS + "Polygon"):
                    pos = poly.find(f"{NS}exterior//{NS}posList")
                    text = pos.text if pos is not None else " ".join(q.text for q in poly.findall(f"{NS}exterior//{NS}pos"))
                    p = np.array(text.split(), float).reshape(-1, 3)
                    if len(p) < 4:
                        continue
                    n += kind == "RoofSurface"
                    burn(g, p, roof if kind == "RoofSurface" else fp)
    return roof, fp, g.x0, g.y1, n


def burn(g, p, out):
    c0, c1 = int((p[:, 0].min() - g.x0) / C.RES), math.ceil((p[:, 0].max() - g.x0) / C.RES)
    r0, r1 = int((g.y1 - p[:, 1].max()) / C.RES), math.ceil((g.y1 - p[:, 1].min()) / C.RES)
    c0, r0, c1, r1 = max(c0, 0), max(r0, 0), min(c1, g.w), min(r1, g.h)
    if c0 >= c1 or r0 >= r1:
        return
    x, y = g.x0 + (np.arange(c0, c1) + .5) * C.RES, g.y1 - (np.arange(r0, r1) + .5) * C.RES
    m = rasterize([{"type": "Polygon", "coordinates": [p[:, :2].tolist()]}], (r1 - r0, c1 - c0),
                  transform=from_origin(g.x0 + c0 * C.RES, g.y1 - r0 * C.RES, C.RES, C.RES), dtype="u1").astype(bool)
    if out.dtype == bool:
        out[r0:r1, c0:c1] |= m
        return
    o = p.mean(0)
    k, *_ = np.linalg.lstsq(np.c_[p[:, :2] - o[:2], np.ones(len(p))], p[:, 2] - o[2], rcond=None)
    h = (o[2] + k[2] + k[0] * (x - o[0])[None] + k[1] * (y - o[1])[:, None]).clip(p[:, 2].min(), p[:, 2].max())
    part = out[r0:r1, c0:c1]
    part[m] = np.fmax(part[m], h[m])


def osm_shapes(g):
    """Masks of the OSM buildings and bridges."""
    from pyproj import Transformer
    to = Transformer.from_crs("EPSG:4326", C.CRS, always_xy=True).transform
    houses, bridges = [], []
    for e in json.loads(C.OSM.read_text())["elements"]:
        t = e.get("tags", {})
        rings = [e["geometry"]] if e["type"] == "way" and "geometry" in e else \
                [m["geometry"] for m in e.get("members", []) if m.get("role") == "outer" and "geometry" in m]
        for r in rings:
            r = [q for q in r if q]
            xy = list(zip(*to([q["lon"] for q in r], [q["lat"] for q in r])))
            if "building" in t and len(xy) > 3 and t.get("building") != "no" and t.get("location") != "underground":
                houses.append({"type": "Polygon", "coordinates": [xy]})
            elif t.get("man_made") == "bridge" and len(xy) > 3:
                bridges.append({"type": "Polygon", "coordinates": [xy]})
            elif t.get("bridge") not in (None, "no") and len(xy) > 1:
                from shapely.geometry import LineString, mapping
                bridges.append(mapping(LineString(xy).buffer(7 if t.get("railway") or t.get("highway") in ("trunk", "primary", "secondary") else 2.5)))
    mask = lambda s: rasterize(s, (g.h, g.w), transform=g.t, dtype="u1").astype(bool) if s else np.zeros((g.h, g.w), bool)
    return mask(houses), mask(bridges)


def disk(r):
    y, x = np.mgrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r + r * .5


def smooth(dsm, high, step, house):
    """High things with a smooth surface: roofs without a footprint, and smaller ones that touch a house (canopies).
    step = cell of the source in 0.5 m cells."""
    d = np.zeros_like(dsm)
    s = step
    for ax in (0, 1):
        d = np.maximum(d, np.abs(np.roll(dsm, s, ax) + np.roll(dsm, -s, ax) - 2 * dsm))
    flat = ndi.uniform_filter((d < SMOOTH).astype("f4"), 4 * s + 1) > .6
    lab, n = ndi.label(flat & high)
    m2 = np.bincount(lab.ravel(), minlength=n + 1) * C.RES ** 2
    touch = np.zeros(n + 1, bool)
    touch[np.unique(lab[ndi.binary_dilation(house, disk(3))])] = True
    return ((m2 > SMOOTH_M2) | (touch & (m2 > 6)))[lab] & flat & high


def nearest_fill(m, bad):
    i = ndi.distance_transform_edt(bad, return_distances=False, return_indices=True)
    m[bad] = m[tuple(i)][bad]


def main():
    t0, g = time.time(), Grid()
    say = lambda *a: print(f"[{time.time() - t0:4.0f} s]", *a, flush=True)
    empty = lambda: np.full((g.h, g.w), np.nan, "f4")
    dsm, dtm, ch_dsm, ch_dtm, roof = (empty() for _ in range(5))
    fp = np.zeros((g.h, g.w), "f4")
    with ProcessPoolExecutor(6) as ex:
        shapes = ex.submit(osm_shapes, g)
        lod = ex.map(lod2, files("LoD2"))
        for m, tiles in ((dtm, ex.map(lgl_tiles, files("dgm1"))), (dsm, ex.map(lgl_tiles, files("dom1"))),
                         *((m, ex.map(swiss_tile, sorted((C.RAW / "swiss").glob(f"{k}_*.tif")))) for m, k in ((ch_dsm, "dsm"), (ch_dtm, "dtm")))):
            for tile in (t for ts in tiles for t in ts):
                g.paste(m, *tile)
            m[(m < 300) | (m > 1000)] = np.nan
        roofs = 0
        for r, f, x, y, n in lod:
            g.paste(roof, r, x, y, C.RES)
            g.paste(fp, np.where(f, 1, np.nan), x, y, C.RES)
            roofs += n
        fp = fp > 0
        houses, bridges = shapes.result()
    say(f"LoD2: {roofs} roof surfaces, {fp.mean():.1%} of the raster is built")
    say("tiles read; share with data: DE", np.isfinite(dtm).mean().round(3), "CH", np.isfinite(ch_dtm).mean().round(3))

    # One height system. Only firm flat ground is compared, not the lake.
    both = np.isfinite(dtm) & np.isfinite(ch_dtm) & (dtm > 397)
    diff = (dtm - ch_dtm)[both]
    shift = float(np.median(diff))
    say(f"DHHN2016 - LN02 on {both.sum() * C.RES ** 2 / 1e4:.1f} ha: median {shift:.3f} m, "
        f"middle 80 % from {np.quantile(diff, .1):.3f} to {np.quantile(diff, .9):.3f}")
    ch_dsm += shift
    ch_dtm += shift

    german = np.isfinite(dtm) & np.isfinite(dsm)
    only_ch = ~german & np.isfinite(ch_dsm) & np.isfinite(ch_dtm)
    dsm[only_ch], dtm[only_ch] = ch_dsm[only_ch], ch_dtm[only_ch]
    del ch_dsm, ch_dtm
    gap = ~(german | only_ch)
    water = float(np.nanquantile(dtm, .002))
    say(f"no data (lake): {gap.mean():.1%}, filled with {water:.1f} m")
    dsm[gap] = dtm[gap] = water

    fp |= np.isfinite(roof)
    de_house = fp & german
    # Around German houses: the ring gets the height of what stands beside it
    ring = ndi.binary_dilation(fp, disk(RING)) & ~fp & german
    i = ndi.distance_transform_edt(ring | fp, return_distances=False, return_indices=True)
    beside = (dsm - dtm)[tuple(i)]
    fixed = np.minimum(dsm, dtm + beside)
    say(f"ring around houses lowered: {(dsm - fixed)[ring].mean():.2f} m on average")
    dsm[ring] = fixed[ring]
    del i, beside, fixed

    # Houses: LoD2 roof. The laser wins inside, where it says something plausible (dormers, towers, flat roofs)
    inner = ndi.binary_erosion(de_house, disk(2))
    laser = dsm.copy()
    say("LoD2 minus laser inside houses, quantiles 5/50/95 %:",
        np.nanquantile((roof - laser)[inner], [.05, .5, .95]).round(2))
    known = de_house & np.isfinite(roof)
    dsm[known] = roof[known]
    use = inner & np.isfinite(roof) & (np.abs(laser - roof) < 6) & (laser > dtm + LOW)
    dsm[use] = laser[use]
    dsm = np.maximum(dsm, dtm)

    high = dsm - dtm > LOW
    solid = fp | (houses & only_ch) | (bridges & high)
    s = (smooth(dsm, high & ~solid, 2, solid) & german) | (smooth(dsm, high & ~solid, 1, solid) & only_ch)
    say(f"smooth without footprint, taken as solid: {s.sum() * C.RES ** 2 / 1e4:.2f} ha")
    solid |= s
    cls = np.zeros(dsm.shape, "u1")
    cls[high] = 2
    cls[high & solid] = 1
    # Wires, masts, lamps and the smeared edge of roofs are thinner than any crown (2.5 m)
    veg = cls == 2
    thin = veg & ~(ndi.binary_dilation(ndi.binary_opening(veg, np.ones((5, 5))), disk(2)) & veg)
    # Ships: "vegetation" that lies mostly on the water. Crowns that only hang over the shore stay.
    lake = ndi.binary_opening(dtm < water + .4, np.ones((9, 9)))
    lab, n = ndi.label(veg & ~thin)
    on_water = np.bincount(lab[lake], minlength=n + 1) > .7 * np.bincount(lab.ravel(), minlength=n + 1)
    on_water[0] = False
    ship = on_water[lab]
    say(f"thin things removed: {thin.sum() * C.RES ** 2 / 1e4:.1f} ha, ships and piles on the water: {ship.sum() * C.RES ** 2 / 1e4:.2f} ha")
    # Canopies: what never gets further than 4 m from a house and touches it is part of the house
    near = [ndi.binary_dilation(solid, np.ones((3, 3)), iterations=k) for k in (1, 8)]       # 0.5 m and 4 m
    lab, n = ndi.label(veg & ~thin & ~ship)
    roofed = np.bincount(lab[near[0]], minlength=n + 1) > 0
    roofed &= np.bincount(lab[~near[1]], minlength=n + 1) == 0
    roofed[0] = False
    cls[roofed[lab]] = 1
    say(f"canopies on houses: {roofed[lab].sum() * C.RES ** 2 / 1e4:.1f} ha")
    gone = thin | ship
    cls[gone] = 0
    dsm[gone] = dtm[gone]
    np.save(C.DSM, dsm.astype("f4"))
    np.save(C.DTM, dtm.astype("f4"))
    np.save(C.CLS, cls)
    C.GRID.write_text(json.dumps(dict(x0=g.x0, y1=g.y1, res=C.RES, width=g.w, height=g.h, ln02_to_dhhn=round(shift, 3))))
    say("ground/solid/vegetation:", (np.bincount(cls.ravel(), minlength=3) / cls.size).round(3), dsm.shape)


if __name__ == "__main__":
    main()

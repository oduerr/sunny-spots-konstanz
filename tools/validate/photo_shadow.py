"""Computed shade against the shadows in the aerial picture of 18 June 2025.
1. Find the sun position that explains the photo shadows best (two free numbers, no clock) and compare it with the
   astronomical track of that day (pvlib). 2. Take the nearest time and count how many ground pixels agree.
3. The same time with the published horizon.bin at the points of the places.
Run: .venv/bin/python tools/validate/photo_shadow.py [pictures-folder]"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pvlib
from numba import njit, prange
from PIL import Image
from pyproj import Transformer
from scipy import ndimage as nd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from inspect_area import photo  # noqa: E402
from pipeline import config as C  # noqa: E402

DATE = "2025-06-18"
AREAS = {  # centre, 400 m x 400 m, little water
    "Niederburg": (9.1752, 47.6645), "Old town south": (9.1745, 47.6588), "Paradies": (9.1655, 47.6603),
    "Petershausen": (9.1800, 47.6705), "Staad": (9.2085, 47.6828), "Allmannsdorf": (9.2010, 47.6860)}
HALF, M = 200, 300
GREEN = .035                       # colour index above which ground counts as lawn, crown or hedge
TO = Transformer.from_crs("EPSG:4326", C.CRS, always_xy=True).transform
BACK = Transformer.from_crs(C.CRS, "EPSG:4326", always_xy=True).transform


@njit(parallel=True, cache=True)
def tangent(dsm, rows, cols, z0, az, zmax):
    """Largest tangent of the obstacles towards grid azimuth az; own ray march, no code of pipeline/ or docs/js."""
    dr, dc = -np.cos(np.radians(az)) * 2, np.sin(np.radians(az)) * 2
    out = np.zeros(rows.size, np.float32)
    for i in prange(rows.size):
        best, t = 0.0, .75
        while t < M and best * t < zmax - z0[i]:
            r, c = int(np.floor(rows[i] + .5 + dr * t)), int(np.floor(cols[i] + .5 + dc * t))
            if r < 0 or c < 0 or r >= dsm.shape[0] or c >= dsm.shape[1]:
                break
            best = max(best, (dsm[r, c] - z0[i]) / t)
            t += .25
        out[i] = best
    return out


def score_of(rgb):
    """High in the light, low in shadow (darker and bluer); nan on green ground, where the colour does not tell it."""
    v = nd.uniform_filter(rgb.astype("f4") + 1, (3, 3, 0))
    r, g, b = np.moveaxis(v, 2, 0)
    s = np.log(v @ np.array([.3, .59, .11])) - np.log(b / r)
    return np.where((2 * g - r - b) / (r + g + b) > GREEN, np.nan, s)


def threshold(x):
    """Otsu: the best cut between two heaps, and half the width of the unclear band."""
    h, e = np.histogram(x, 400, range=np.percentile(x, [.2, 99.8]))
    c = (e[1:] + e[:-1]) / 2
    w, mu = np.cumsum(h).astype(float), np.cumsum(h * c)
    with np.errstate(all="ignore"):
        T = c[np.nanargmax((mu[-1] * w / w[-1] - mu) ** 2 / (w * (w[-1] - w)))]
    return T, .15 * (np.median(x[x >= T]) - np.median(x[x < T]))


def labels(rgb, cut):
    """1 light, 0 dark, -1 unclear or green; only from the photo."""
    s, (T, band) = score_of(rgb), cut
    return np.where(s < T - band, 0, np.where(s > T + band, 1, -1))


def main(fast=False, change=lambda d, z, k: d, treeless=0):
    g = json.loads(C.GRID.read_text())
    dsm, dtm, cls = (np.load(p, mmap_mode="r") for p in (C.DSM, C.DTM, C.CLS))
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    t = pd.date_range(DATE + " 06:00", DATE + " 18:00", freq="30s", tz="UTC")
    rng, S, pics = np.random.default_rng(0), {}, {}
    for name, ll in AREAS.items():
        x, y = (round(v * 2) / 2 for v in TO(*ll))
        r0, c0 = int((g["y1"] - y - HALF) * 2) - 2 * M, int((x - HALF - g["x0"]) * 2) - 2 * M
        n = 4 * (HALF + M)
        d, z, k = (np.asarray(a[r0:r0 + n, c0:c0 + n]) for a in (dsm, dtm, cls))
        d = change(d, z, k)
        inner = np.zeros(d.shape, bool)
        inner[2 * M:-2 * M, 2 * M:-2 * M] = True
        ok = inner & (k == 0) & (d - z < .4) & ~nd.binary_dilation(k > 0, iterations=4)     # 2 m from anything
        if treeless:                                        # only ground this many metres away from trees
            ok &= nd.distance_transform_edt(k != 2) > 2 * treeless
        rgb = np.zeros((*d.shape, 3), "u1")
        rgb[2 * M:-2 * M, 2 * M:-2 * M] = photo(x - HALF, y - HALF, x + HALF, y + HALF, 2)
        pics[name] = d, z, k, rgb, ok, (x, y)
    x = np.concatenate([score_of(q[3])[q[4]] for q in pics.values()])
    cut = threshold(x[np.isfinite(x)])                      # one flight, one exposure: the same cut everywhere
    for name, (d, z, k, rgb, ok, xy) in pics.items():
        lab = labels(rgb, cut)
        r, c = np.nonzero(ok & (lab >= 0))
        pick = rng.choice(r.size, min(20000, r.size), replace=False)
        S[name] = d, r[pick], c[pick], z[r[pick], c[pick]].astype("f4") + .1, lab[r[pick], c[pick]], xy
        print(f"{name:15} {r.size} clear paved cells of {ok.sum()}, {(lab[r, c] == 0).mean():.2f} dark")
    score = lambda lit, lab: (lit[lab == 1].mean() + (~lit[lab == 0]).mean()) / 2

    def fit(names, azs, els):
        b, tl = np.zeros((len(azs), len(els))), np.tan(np.radians(els))
        for name in names:
            d, r, c, z, lab, _ = S[name]
            for i, a in enumerate(azs):
                q = tangent(d, r, c, z, a, d.max())
                s1, s0 = np.sort(q[lab == 1]), np.sort(q[lab == 0])
                b[i] += (np.searchsorted(s1, tl) / s1.size + 1 - np.searchsorted(s0, tl) / s0.size) / 2 / len(names)
        i, j = np.unravel_index(b.argmax(), b.shape)
        return azs[i], els[j], b.max()

    def best(names):
        a, e, _ = fit(names, np.arange(80, 281, 5.), np.arange(15, 68, 1.))
        return fit(names, a + np.arange(-5, 5.1, .5), e + np.arange(-3, 3.1, .2))

    when = {}
    for name in (["all"] if fast else [*AREAS, "all"]):
        a, e, b = best(list(AREAS) if name == "all" else [name])
        x, y = S["Niederburg" if name == "all" else name][5]
        lon, lat = BACK(x, y)
        s = pvlib.solarposition.get_solarposition(t, lat, lon, altitude=400)
        az, el = s["azimuth"].values, s["apparent_elevation"].values
        grid_az = az - np.degrees(np.arctan(np.tan(np.radians(lon - 9)) * np.sin(np.radians(lat))))    # grid north
        off = np.hypot((grid_az - a) * np.cos(np.radians(e)), el - e)
        i = off.argmin()
        when[name] = i, grid_az[i], el[i], az[i]
        print(f"{name:15} best sun az {a:5.1f} el {e:4.1f}  agreement {b:.3f}  nearest time {t[i].tz_convert('Europe/Berlin'):%H:%M:%S}, {off[i]:.2f} deg off the track")
    if fast:
        return
    for name in AREAS:
        d, r, c, z, lab, _ = S[name]
        _, ga, el, _ = when["all"]
        lit = tangent(d, r, c, z, ga, d.max()) < np.tan(np.radians(el))
        flat = [score(tangent(d, r, c, z, ga + o, d.max()) < np.tan(np.radians(el)), lab) for o in (90, 180)]
        print(f"{name:15} same time for all: {score(lit, lab):.3f} balanced, {(lit == (lab == 1)).mean():.3f} of the pixels; wrong sun (+90, +180 deg): {flat[0]:.3f} {flat[1]:.3f}")
        if out:
            out.mkdir(parents=True, exist_ok=True)
            d, z, k, rgb, ok, _ = pics[name]
            rr, cc = np.nonzero(ok)
            li = tangent(d, rr, cc, z[rr, cc] + .1, ga, d.max()) < np.tan(np.radians(el))
            o = rgb.copy()
            o[rr[~li], cc[~li]] = (o[rr[~li], cc[~li]] * .4 + np.array([40, 60, 255]) * .6).astype("u1")
            q = slice(2 * M, -2 * M)
            Image.fromarray(np.hstack([rgb[q, q], o[q, q]])).save(out / f"{name.replace(' ', '_')}.png")
    # the published profiles at the points of the places
    v = json.loads((C.DOCS_DATA / "venues.json").read_text())["venues"]
    P = np.array([p["points"] for p in json.loads(C.VENUE_POINTS.read_text())], float)
    B = np.fromfile(C.DOCS_DATA / "horizon.bin", "u1").reshape(len(v), C.N_POINTS, 2, C.N_AZ)
    _, _, el, az = when["all"]
    A = np.where(B == 255, 90, B * C.ELEV_QUANT)            # 255 = always blocked, as in docs/js/model.js
    q = np.array([[np.interp(az, C.AZ0 + C.AZ_STEP * np.arange(C.N_AZ), A[i, j, 1]) for j in range(5)] for i in range(len(v))])
    want, got, kind = [], [], []
    for i in range(len(v)):
        x, y = P[i].mean(0)
        R = max(30, np.abs(P[i] - [x, y]).max() + 5)
        if R > 150:
            continue
        x0, y1 = x - 45 - R, y + 45 + R
        im = photo(x0, y - 45 - R, x + 45 + R, y1, 5)
        lab = labels(im, cut)
        for j, (a, b) in enumerate(P[i]):
            r, c = int((y1 - b) * 5), int((a - x0) * 5)
            w = lab[r - 3:r + 4, c - 3:c + 4]
            if B[i, j, 1].min() == 255 or max((w == 1).mean(), (w == 0).mean()) < .8:
                continue                                    # below a crown, or an edge / unclear
            want.append((w == 1).mean() > .5); got.append(q[i, j] < el); kind.append(v[i]["pos"])
    want, got, kind = np.array(want), np.array(got), np.array(kind)
    print(f"points of the places: {len(want)} clear ones, {(want == got).mean():.3f} agree; sun in photo {want.mean():.2f}, computed {got.mean():.2f}; "
          f"photo light but computed shade {(want & ~got).mean():.3f}, photo dark but computed sun {(~want & got).mean():.3f}")
    for k in ("checked", "guess", "mapped"):
        print(f"   {k}: {(kind == k).sum()} points, {(want == got)[kind == k].mean():.3f}")


if __name__ == "__main__":
    main()

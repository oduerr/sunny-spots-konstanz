"""Checks of the published list of places. Run: .venv/bin/python -m pytest tests/test_venues.py"""
import json
import re
from functools import cache

import numpy as np
import pytest
from pyproj import Transformer

from pipeline import config as C
from pipeline.horizon import id_hash
from pipeline.venues import same_name

VENUES = C.DOCS_DATA / "venues.json"
pytestmark = pytest.mark.skipif(not (VENUES.exists() and C.VENUE_POINTS.exists()), reason="places not built")
KINDS = {"biergarten", "cafe", "bar", "restaurant", "other", "square", "park", "beach"}


@cache
def data():
    return json.loads(VENUES.read_text(encoding="utf-8"))


@cache
def points():
    return np.array([p["points"] for p in json.loads(C.VENUE_POINTS.read_text())], float)


def test_schema():
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", data()["generated"])
    w, s, e, n = C.BOX
    for v in data()["venues"]:
        assert v["kind"] in KINDS and v["name"].strip() == v["name"] != "", v
        assert v["pos"] in {"mapped", "checked", "near", "guess"} and 0 <= v["crown"] <= 5, v
        assert w <= v["lon"] <= e and s <= v["lat"] <= n, v
        assert v["id"].isascii() and (v["id"].startswith("x") and "osm" not in v or re.fullmatch(r"(node|way|relation)/\d+", v["osm"])), v   # x: added by hand
        assert None not in v.values(), v
    ids = [v["id"] for v in data()["venues"]]
    assert len(ids) == len(set(ids))


def test_files_belong_together():
    ids = [v["id"] for v in data()["venues"]]
    h = id_hash(ids)
    assert json.loads((C.DOCS_DATA / "horizon.json").read_text())["ids"] == h
    rel = json.loads((C.DOCS_DATA / "points.json").read_text())
    assert rel["ids"] == h and len(rel["points"]) == len(ids)
    assert (C.DOCS_DATA / "horizon.bin").stat().st_size == len(ids) * C.N_POINTS * 2 * C.N_AZ


def test_points_are_near_the_place_and_on_open_ground():
    from pipeline.horizon import load_rasters
    _, _, cls, g = load_rasters()
    to = Transformer.from_crs("EPSG:4326", C.CRS, always_xy=True).transform
    inside = 0
    for v, p in zip(data()["venues"], points()):
        d = np.hypot(*(p - to(v["lon"], v["lat"])).T)
        assert d.max() < (400 if v["kind"] in ("park", "square", "beach") else 60), (v["name"], d.max())
        c, r = ((p[:, 0] - g["x0"]) / C.RES).astype(int), ((g["y1"] - p[:, 1]) / C.RES).astype(int)
        inside += (cls[r, c] == 1).sum()
    assert inside / points().size * 2 < .03                        # the horizon step moves the few that are left


def test_well_known_places():
    names = {v["name"]: v for v in data()["venues"]}
    for n in ("Hafenhalle", "Constanzer Biergarten", "Moby Dick Biergarten", "Biergarten St. Katharina", "Uferlos"):
        assert names[n]["kind"] == "biergarten", n
    for n in ("Marktstätte", "Münsterplatz", "Stadtgarten", "Strandbad Horn"):
        assert n in names
    assert names["Biergarten St. Katharina"]["crown"] >= 4           # stands below old trees
    assert names["Terrasse vom Restaurant Hohenegg"]["crown"] == 0 and names["Terrasse vom Restaurant Hohenegg"]["pos"] == "checked"


def test_no_place_on_the_swiss_side():
    from shapely.geometry import Point, Polygon
    ring = Polygon(data()["areas"][0]["ring"])
    assert all(ring.buffer(1e-4).contains(Point(v["lon"], v["lat"])) for v in data()["venues"])


def test_same_name():
    assert same_name("Hohenegg", "Terrasse vom Restaurant Hohenegg") and same_name("Café Restaurant Hörnle", "Hörnle")
    assert not same_name("Café Otto", "Café Marais") and not same_name("Seekuh", "See Oase")

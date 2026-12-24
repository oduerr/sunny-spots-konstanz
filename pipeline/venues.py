"""Build docs/data/venues.json, docs/data/points.json and data/build/venues_points.json from OpenStreetMap.

Run: .venv/bin/python -m pipeline.venues     (after fetch_osm and heights)

There is no register of terraces in Konstanz. Where the five points of a place stand, and how sure that is (`pos`):
  mapped    OSM has the outline of the garden, the terrace, the square or the beach
  checked   put there by hand after a look at the aerial picture (overrides.json)
  near      a beer garden that is only a point in OSM: open ground around that point
  guess     only "has outdoor seating": along the nearest front of the house that faces a street or square
Food places without a word about outdoor seating are left out: nobody knows whether they have any.
"""
import datetime as dt
import json
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

import numpy as np
from pyproj import Geod, Transformer
from scipy import ndimage as ndi
from shapely import STRtree, contains_xy, transform, unary_union
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize

from . import config as C
from .horizon import id_hash

TO_M = Transformer.from_crs("EPSG:4326", C.CRS, always_xy=True).transform
TO_WGS = Transformer.from_crs(C.CRS, "EPSG:4326", always_xy=True).transform
GEOD = Geod(ellps="GRS80")

KINDS = {"biergarten": "biergarten", "cafe": "cafe", "ice_cream": "cafe", "bar": "bar", "pub": "bar", "nightclub": "bar",
         "restaurant": "restaurant", "food_court": "restaurant", "fast_food": "other", "canteen": "other"}
SEATS_NO = {None, "no", "roof", "rooftop"}
CARS = {"primary": 4.5, "secondary": 4, "tertiary": 3.5, "unclassified": 3, "residential": 2.75, "trunk": 6, "busway": 3.5}  # half width, m
WAYS = set(CARS) | {"pedestrian", "living_street", "footway", "path", "cycleway", "service", "steps"}
OUT, LONG = 1.8, 7.0          # a guessed terrace: distance of its middle from the wall, length, metres
SQUARE_MIN, PARK_MIN = 200, 1500   # m2 of open ground


def plain(s):
    s = unicodedata.normalize("NFKD", (s or "").replace("ß", "ss"))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


GENERIC = set("cafe restaurant bar biergarten gasthaus gasthof das die der am im zum zur vom terrasse hotel konstanz".split())


def same_name(a, b):
    wa, wb = ([w for w in re.findall(r"[a-z0-9]+", plain(s)) if w not in GENERIC] for s in (a, b))
    if not wa or not wb:
        return plain(a) == plain(b)
    return set(wa) <= set(wb) or set(wb) <= set(wa) or SequenceMatcher(None, "".join(wa), "".join(wb)).ratio() > .85


class Osm:
    """OSM elements with their geometry in metres."""

    def __init__(self):
        self.all = []
        for e in json.loads(C.OSM.read_text())["elements"]:
            g = self.shape(e)
            if g is not None and not g.is_empty:
                self.all.append({"id": f"{e['type']}/{e['id']}", "t": e.get("tags", {}), "g": g, "date": e.get("timestamp", "")[:10]})

    @staticmethod
    def line(pts):
        pts = [p for p in pts if p]
        return list(zip(*TO_M([p["lon"] for p in pts], [p["lat"] for p in pts]))) if len(pts) > 1 else []

    def shape(self, e):
        if e["type"] == "node":
            return Point(*TO_M(e["lon"], e["lat"]))
        t = e.get("tags", {})
        if e["type"] == "way":
            xy = self.line(e.get("geometry", []))
            if len(xy) > 3 and xy[0] == xy[-1] and not ("highway" in t and t.get("area") != "yes") and "waterway" not in t:
                return Polygon(xy).buffer(0)
            return LineString(xy) if len(xy) > 1 else None
        parts = {r: [LineString(x) for m in e.get("members", []) if m.get("role") == r and (x := self.line(m.get("geometry", [])))]
                 for r in ("outer", "inner")}
        rings = [unary_union(list(polygonize(unary_union(v)))) if v else Polygon() for v in (parts["outer"], parts["inner"])]
        return rings[0].difference(rings[1])

    def where(self, test):
        return [o for o in self.all if test(o["t"], o["g"])]


class Ground:
    """What is open ground, on the 0.5 m raster."""

    def __init__(self, osm):
        from .horizon import load_rasters
        _, _, self.cls, self.g = load_rasters()
        g = self.g
        self.houses = osm.where(lambda t, s: "building" in t and s.geom_type.endswith("Polygon"))
        self.house_tree = STRtree([h["g"] for h in self.houses])
        ways = osm.where(lambda t, s: t.get("highway") in WAYS and t.get("tunnel") != "yes")
        self.ways = STRtree([w["g"] for w in ways])
        self.way_list = ways
        cars = [w["g"].buffer(CARS[w["t"]["highway"]], cap_style="flat") for w in ways if w["t"]["highway"] in CARS and w["g"].geom_type == "LineString"]
        self.cars = STRtree(cars)
        self.car_list = cars
        wet = osm.where(lambda t, s: t.get("natural") == "water" and s.geom_type.endswith("Polygon"))
        self.wet = unary_union([w["g"] for w in wet])

    def cells(self, poly):
        """(x, y, class) of all raster cells inside a polygon that are clear of walls."""
        x0, y0, x1, y1 = poly.bounds
        g, r = self.g, C.RES
        c0, c1 = int((x0 - g["x0"]) / r), int((x1 - g["x0"]) / r) + 1
        r0, r1 = int((g["y1"] - y1) / r), int((g["y1"] - y0) / r) + 1
        cls = np.asarray(self.cls[r0 - 1:r1 + 1, c0 - 1:c1 + 1])
        free = ~ndi.binary_dilation(cls == 1, np.ones((3, 3)))[1:-1, 1:-1]
        x, y = np.meshgrid(g["x0"] + (np.arange(c0, c1) + .5) * r, g["y1"] - (np.arange(r0, r1) + .5) * r)
        ok = free & contains_xy(poly, x, y)
        return x[ok], y[ok], cls[1:-1, 1:-1][ok]

    def is_free(self, x, y):
        g, r = self.g, C.RES
        c, w = int((x - g["x0"]) / r), int((g["y1"] - y) / r)
        return not (self.cls[w - 1:w + 2, c - 1:c + 2] == 1).any()

    def crown(self, x, y):
        g, r = self.g, C.RES
        return self.cls[int((g["y1"] - y) / r), int((x - g["x0"]) / r)] == 2


def spread(x, y, n=C.N_POINTS):
    """n of the cells, evenly spread: k-means, then the nearest free cell of each centre."""
    p = np.c_[x, y]
    if len(p) < n:
        return None
    if len(p) > 20000:
        p = p[np.random.default_rng(1).choice(len(p), 20000, replace=False)]
    p = p[np.lexsort(p.T)]
    m = [p[np.argmin(((p - p.mean(0)) ** 2).sum(1))]]
    while len(m) < n:
        m.append(p[np.argmax(np.min([((p - q) ** 2).sum(1) for q in m], 0))])
    m = np.array(m)
    for _ in range(40):
        k = np.argmin(((p[:, None] - m[None]) ** 2).sum(2), 1)
        m = np.array([p[k == i].mean(0) if (k == i).any() else m[i] for i in range(n)])
    return [tuple(p[np.argmin(((p - q) ** 2).sum(1))]) for q in m]


def in_area(gr, poly, no_cars=True):
    """Five points on the open ground of a polygon, or None."""
    if no_cars:
        hit = [gr.car_list[i] for i in gr.cars.query(poly)]
        rest = poly.difference(unary_union(hit)) if hit else poly
        poly = rest if rest.area > .3 * poly.area else poly
    x, y, _ = gr.cells(poly)
    return spread(x, y)


def at_front(gr, p, garden=False):
    """Points along the nearest front to p that faces a way, `OUT` metres from the wall. (points, facing) or None."""
    near = [gr.houses[i]["g"] for i in gr.house_tree.query(p.buffer(25))]
    if not near:
        return None
    house = min(near, key=lambda h: h.distance(p))
    if house.distance(p) > 12:                         # the point stands free: a kiosk or already the terrace
        return None
    # houses that touch form one block; the line around it is the front
    block, todo = house, [h for h in near if h is not house]
    block = max(getattr(unary_union([house, *todo]).buffer(.05), "geoms", [unary_union([house, *todo]).buffer(.05)]), key=lambda b: (b.distance(p) < .2, b.area))
    ring = block.exterior if block.distance(p) <= 12 else house.exterior
    best = None
    rings = [ring, *block.interiors] if garden else [ring]
    for q in rings:
        n = max(8, int(q.length))
        for s in np.linspace(0, q.length, n, endpoint=False):
            a, b = q.interpolate(s), q.interpolate((s + .3) % q.length)
            if house.distance(a) > .3:                 # the front of a neighbour
                continue
            dx, dy = b.x - a.x, b.y - a.y
            k = np.hypot(dx, dy) or 1
            nx, ny = dy / k, -dx / k
            if block.contains(Point(a.x + nx, a.y + ny)):
                nx, ny = -nx, -ny
            c = Point(a.x + nx * OUT, a.y + ny * OUT)
            if block.contains(c) or not gr.is_free(c.x, c.y):
                continue
            cost = p.distance(a)
            if not garden:
                w = gr.ways.query_nearest(c, max_distance=14)
                cost += 25 if not len(w) else 4 * gr.way_list[w[0]]["g"].distance(c) / 14
                if any(gr.car_list[i].contains(c) for i in gr.cars.query(c)):
                    cost += 10
            if best is None or cost < best[0]:
                best = cost, q, s, (nx, ny)
    if best is None:
        return None
    _, q, s, (nx, ny) = best
    out = []
    for d in np.linspace(-LONG / 2, LONG / 2, C.N_POINTS):
        a = q.interpolate((s + d) % q.length)
        x, y = a.x + nx * OUT, a.y + ny * OUT
        if not gr.is_free(x, y) or block.contains(Point(x, y)):
            a = q.interpolate(s)
            x, y = a.x + nx * (OUT + abs(d) / 3), a.y + ny * (OUT + abs(d) / 3)
        out.append((x, y))
    return out, round(float(np.degrees(np.arctan2(nx, ny))) % 360)


def disc(gr, p, radius):
    """Five points on the open ground around a point."""
    x, y, _ = gr.cells(p.buffer(radius))
    return spread(x, y)


def hand(r):
    return "at" in r or "line" in r


def by_hand(gr, r):
    """`at`: [lon, lat, radius] or `line`: [[lon, lat], ...] (a row of tables), as read from the aerial picture."""
    if "at" in r:
        return disc(gr, Point(*TO_M(*r["at"][:2])), r["at"][2])
    q = LineString([TO_M(*p) for p in r["line"]])
    pts = [q.interpolate(k, normalized=True) for k in (.05, .275, .5, .725, .95)]
    return [(p.x, p.y) for p in pts]


def web(t):
    u = t.get("website") or t.get("contact:website") or t.get("url")
    return u if u and re.match(r"https?://", u) and len(u) < 160 else None


def address(t):
    return f"{t['addr:street']} {t.get('addr:housenumber', '')}".strip() if t.get("addr:street") else None


def main():
    osm = Osm()
    gr = Ground(osm)
    rules = json.loads((C.ROOT / "pipeline" / "overrides.json").read_text())["places"]
    unused = set(rules)
    city = next(o["g"] for o in osm.all if o["t"].get("name") == C.CITY and o["t"].get("admin_level") == "8")
    area = box(*C.BOX)
    area = transform(area.segmentize(.002), TO_M, interleaved=False).intersection(city)
    parts = [(o["t"]["name"], o["g"]) for o in osm.all if o["t"].get("boundary") == "administrative" and o["t"].get("admin_level") in ("9", "10") and o["g"].intersects(area)]

    seats = osm.where(lambda t, g: t.get("leisure") == "outdoor_seating" and g.geom_type == "Polygon")
    food = osm.where(lambda t, g: t.get("amenity") in KINDS or (t.get("leisure") == "outdoor_seating" and t.get("name")))
    count, out = Counter(), []

    def add(o, kind, pts, pos, name=None, **more):
        t, r = o["t"], rules.get(o["id"], {})
        c = np.mean(pts, 0)
        # the centre is the middle of the points, moved to the nearest of them if it lies in a house
        if not gr.is_free(*c):
            c = min(pts, key=lambda q: np.hypot(*(np.array(q) - c)))
        lon, lat = TO_WGS(*c)
        v = {"id": o["id"][0] + o["id"].split("/")[1], "name": r.get("name") or name or t["name"], "kind": r.get("kind", kind), "lat": round(lat, 6), "lon": round(lon, 6),
             "addr": address(t), "arr": min(parts, key=lambda q: q[1].distance(Point(*c)))[0], "hours": (r["hours"] if "hours" in r else t.get("opening_hours")) or None,
             "osm": o["id"], "web": web(t), "pos": pos, "crown": int(sum(gr.crown(*q) for q in pts)), **more}
        out.append(({k: x for k, x in v.items() if x is not None}, [tuple(map(float, q)) for q in pts]))

    # 1. beer gardens first: a restaurant with the same name beside it is the same place
    taken, used = [], set()
    food.sort(key=lambda o: (o["t"].get("amenity") != "biergarten", o["g"].geom_type == "Point", o["id"]))
    for o in food:
        t, g, r = o["t"], o["g"], rules.get(o["id"], {})
        kind = KINDS.get(t.get("amenity"), "bar")
        name, c = r.get("name") or t.get("name"), g.centroid
        if not area.contains(c) or not name or t.get("access") == "private":
            continue
        unused.discard(o["id"])
        if r.get("drop"):
            count["left out by hand"] += 1
            continue
        # two house numbers with own seats are two places, although "Umami" is a part of "wabisabi by umami"
        i = next((i for i, (n, p, a) in enumerate(taken) if c.distance(p) < 90 and same_name(name, n) and not (a and address(t) and a != address(t))), None)
        if i is not None:
            count["same place twice"] += 1
            v = out[i][0]                               # the restaurant often knows more than the garden
            for k, x in (("hours", t.get("opening_hours")), ("web", web(t)), ("addr", address(t))):
                if x and k not in v:
                    v[k] = x
            continue
        mapped = [s for s in seats if s["id"] not in used and ((s["t"].get("operator") or s["t"].get("name")) and same_name(name, s["t"].get("operator") or s["t"]["name"]) and s["g"].distance(g) < 80
                                                               or not (s["t"].get("operator") or s["t"].get("name")) and s["g"].distance(g) < 6)]
        seating = t.get("outdoor_seating")
        if seating in SEATS_NO and kind != "biergarten" and not mapped and not hand(r) and t.get("leisure") != "outdoor_seating":
            count["no word about seats" if seating is None else "no seats outside"] += 1
            continue
        pts = pos = None
        more = {}
        if hand(r):
            pts, pos = by_hand(gr, r), r.get("pos", "checked")
        if not pts and mapped:
            used.add(mapped[0]["id"])
            pts, pos = in_area(gr, mapped[0]["g"], False), "mapped"
        if not pts and g.geom_type != "Point" and (kind == "biergarten" or t.get("leisure") == "outdoor_seating"):
            pts, pos = in_area(gr, g, False), "mapped"
        if not pts and kind == "biergarten":
            pts, pos = disc(gr, c, 9), "near"
        if not pts:
            f = at_front(gr, c, seating in ("garden", "patio", "courtyard"))
            if f:
                (pts, more["facing"]), pos = f, "guess"
            else:
                pts, pos = disc(gr, c, 5) or disc(gr, c, 12), "guess"
        if r.get("seen"):
            pos = "checked"
        if not pts:
            print("no open ground:", name, o["id"])
            continue
        add(o, kind, pts, pos, name, **more)
        taken.append((name, c, address(t)))
        count[pos] += 1

    # 2. squares, parks, beaches
    for o in osm.where(lambda t, g: g.geom_type.endswith("Polygon") and t.get("name") and t.get("access") not in ("private", "no")
                       and (t.get("place") == "square" or t.get("highway") == "pedestrian" or t.get("leisure") in ("park", "beach_resort", "bathing_place") or t.get("natural") == "beach" or t.get("amenity") == "public_bath")):
        t, g, r = o["t"], o["g"], rules.get(o["id"], {})
        if not area.contains(g.centroid):
            continue
        unused.discard(o["id"])
        kind = r.get("kind") or ("beach" if t.get("amenity") == "public_bath" or t.get("leisure") in ("beach_resort", "bathing_place") or t.get("natural") == "beach" or re.search("bad$", t["name"].split()[0])
                                 else "park" if t.get("leisure") == "park" else "square")
        if r.get("drop"):
            count["left out by hand"] += 1
            continue
        dry = g.difference(gr.wet)
        if dry.is_empty:
            continue
        if hand(r):
            pts = by_hand(gr, r)
        else:
            x, y, cls = gr.cells(dry)
            keep = cls == 0 if kind != "square" else np.ones(len(x), bool)     # on the lawn, not in the bushes
            if keep.sum() * C.RES ** 2 < (SQUARE_MIN if kind == "square" else PARK_MIN):
                count["ground too small"] += 1
                continue
            pts = spread(x[keep], y[keep])
        if any(v["kind"] in ("square", "park", "beach") and same_name(v["name"], t["name"]) and np.hypot(*(np.mean(q, 0) - np.mean(pts, 0))) < 250 for v, q in out):
            count["same place twice"] += 1
            continue
        add(o, kind, pts, "checked" if hand(r) else "mapped")
        count[kind] += 1

    # 3. places that OSM does not have (id starts with "x/")
    for k in sorted(unused):
        r = rules[k]
        if k.startswith("x/"):
            pts = by_hand(gr, r)
            add({"id": k, "t": {}}, r["kind"], pts, "checked", r["name"])
            out[-1][0].pop("osm")
            count["by hand"] += 1
            unused.discard(k)
    if unused:
        print("rules without a place:", sorted(unused))

    out.sort(key=lambda q: (q[0]["kind"], plain(q[0]["name"]), q[0]["id"]))
    ids = [v["id"] for v, _ in out]
    assert len(set(ids)) == len(ids)
    names = sorted({v["arr"] for v, _ in out if "arr" in v})
    # The covered area with the lake: the box without the Swiss side
    swiss = unary_union([o["g"] for o in osm.all if o["t"].get("admin_level") == "8" and o["t"].get("boundary") == "administrative" and o["t"].get("name") != C.CITY])
    edge = transform(transform(box(*C.BOX).segmentize(.002), TO_M, interleaved=False).difference(swiss).simplify(8), TO_WGS, interleaved=False)
    big = max(getattr(edge, "geoms", [edge]), key=lambda p: p.area)
    ring = [[round(a, 5), round(b, 5)] for a, b in big.exterior.coords]
    C.DOCS_DATA.joinpath("venues.json").write_text(json.dumps({
        "generated": dt.date.today().isoformat(), "areas": [{"id": "konstanz", "name": ", ".join(names), "bbox": list(C.BOX), "ring": ring}],
        "outline": [ring],
        "venues": [v for v, _ in out]}, ensure_ascii=False, separators=(",", ":")))
    from .horizon import load_rasters, to_open_ground      # the same rasters and the same step as for the profiles
    _, _, cls, grid = load_rasters()
    for v, p in out:
        p[:] = to_open_ground(np.array(p), cls, grid)[0].round(2).tolist()
    C.VENUE_POINTS.write_text(json.dumps([{"id": v["id"], "name": v["name"], "points": p} for v, p in out], ensure_ascii=False))
    rel = []
    for v, p in out:                                    # metres east and north (true directions) from lat/lon
        lon, lat = TO_WGS(*np.array(p).T)
        az, _, d = GEOD.inv([v["lon"]] * len(p), [v["lat"]] * len(p), lon, lat)
        rel.append([[round(float(k * np.sin(np.radians(a))), 1), round(float(k * np.cos(np.radians(a))), 1)] for a, k in zip(az, d)])
    C.DOCS_DATA.joinpath("points.json").write_text(json.dumps({"ids": id_hash(ids), "points": rel}, separators=(",", ":")))
    print(len(out), "places:", dict(Counter(v["kind"] for v, _ in out)))
    print("position and rest:", dict(count))
    print("under crowns (3 or more of 5 points):", [v["name"] for v, _ in out if v["crown"] >= 3 and v["kind"] not in ("park", "square")])


if __name__ == "__main__":
    main()

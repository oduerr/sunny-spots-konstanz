"""Places for the search box: quarters, stations, parks and well-known spots from OpenStreetMap -> docs/js/places.js"""
import json
import re

from . import config as C
from .venues import Osm, TO_WGS, plain

SIGHTS = r"^(Konstanzer Münster|Münster Unserer Lieben Frau|Imperia|Konzil|Konzilgebäude|Schnetztor|Rheintorturm|Pulverturm|Bodensee-Therme.*|Bodenseeforum Konstanz.*|Universität Konstanz|Hochschule Konstanz.*|Bismarckturm|Lago|LAGO.*|Kulturzentrum K9|Sea Life Konstanz|Schloss Seeheim|Insel Mainau|Klein Venedig|Fährhafen Staad)$"


def main():
    out, seen = [], set()
    w, s, e, n = C.BOX
    for o in Osm().all:
        t, name = o["t"], o["t"].get("name")
        kind = ("suburb" if t.get("place") in ("suburb", "quarter", "neighbourhood") and not t.get("boundary") else
                "station" if t.get("railway") in ("station", "halt") else "ferry" if t.get("amenity") == "ferry_terminal" else
                "park" if t.get("leisure") == "park" else "sight" if name and re.match(SIGHTS, name) else None)
        if not kind or not name or (plain(name), kind) in seen:
            continue
        lon, lat = TO_WGS(*o["g"].centroid.coords[0])
        if w < lon < e and s < lat < n:
            seen.add((plain(name), kind))
            out.append([name, kind, round(lon, 5), round(lat, 5)])
    out.sort(key=lambda p: plain(p[0]))
    (C.DOCS / "js" / "places.js").write_text(
        "// Places for the search: quarters, stations, parks (OpenStreetMap, ODbL). [name, kind, lon, lat]\n"
        "// app.js shows only those inside the area of the data.\nexport const PLACES = [\n"
        + ",\n".join(json.dumps(p, ensure_ascii=False, separators=(",", ":")) for p in out) + ",\n];\n")
    print(len(out), [p[:2] for p in out])


if __name__ == "__main__":
    main()

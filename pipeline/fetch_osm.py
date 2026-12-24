"""Download everything from OpenStreetMap that the places need: data/raw/osm.json. --force loads it again."""
import json
import sys
import time

import requests

from . import config as C

SERVERS = ("https://overpass-api.de/api/interpreter", "https://overpass.openstreetmap.fr/api/interpreter",
           "https://overpass.private.coffee/api/interpreter")
W, S, E, N = C.BOX
B = (S - .009, W - .013, N + .009, E + .013)      # buildings and bridges also in the margin, for the shadows
QUERY = f"""[out:json][timeout:120][bbox:{S},{W},{N},{E}];(
 rel["boundary"="administrative"]["admin_level"~"^(8|9|10|11)$"];
 nwr["amenity"~"^(cafe|bar|pub|restaurant|fast_food|ice_cream|biergarten|food_court|nightclub|canteen|theatre|arts_centre|public_bath|ferry_terminal)$"];
 nwr["shop"~"^(bakery|pastry|coffee|tea|wine|deli|chocolate)$"];
 nwr["outdoor_seating"]; nwr["leisure"~"^(outdoor_seating|park|garden|beach_resort|swimming_area|bathing_place|pitch|sports_centre|swimming_pool|marina)$"];
 nwr["place"~"^(square|suburb|quarter|neighbourhood|islet|island)$"]; nwr["natural"~"^(water|beach|tree|wood)$"]; nwr["landuse"="forest"];
 way["highway"]; nwr["area:highway"]; way["building"]{B}; relation["building"]{B}; way["bridge"]["highway"]{B}; way["bridge"]["railway"]{B}; way["man_made"="bridge"]{B}; nwr["tourism"~"^(hotel|hostel|viewpoint)$"];
 node["highway"="bus_stop"]; node["railway"~"^(station|halt)$"]; way["man_made"="pier"]; way["waterway"];
);out meta geom;"""


def main():
    if C.OSM.exists() and "--force" not in sys.argv:
        return print("kept", C.OSM)
    for k in range(6):
        url = SERVERS[k % len(SERVERS)]
        try:
            r = requests.post(url, data={"data": QUERY}, headers={"User-Agent": "sun-pipeline/1.0"}, timeout=150)
            r.raise_for_status()
            d = json.loads(r.content)
            if d.get("remark") or len(d["elements"]) < 1000:
                raise ValueError(d.get("remark") or "too few elements")
            C.OSM.write_bytes(r.content)
            return print(len(d["elements"]), "elements", d["osm3s"]["timestamp_osm_base"], url)
        except (requests.RequestException, ValueError) as e:
            print(url, str(e)[:120], file=sys.stderr)
            time.sleep(4)
    raise SystemExit("no Overpass server answered")


if __name__ == "__main__":
    main()

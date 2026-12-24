"""Sheets of aerial pictures with the five points of the places, for checks by eye.
contact.py kind[,kind] [size_m] [first] [n]   ->  shots/contact_<kind>_<first>.png     (contact.py id:n123,w456 60)"""
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inspect_area import C, panel, TO  # noqa: E402

sel, size, first, n = sys.argv[1], int((sys.argv + [70])[2]), int((sys.argv + [0] * 3)[3]), int((sys.argv + [0] * 4)[4] or 9)
places = json.loads((C.DOCS_DATA / "venues.json").read_text())["venues"]
pick = [v for v in places if v["id"] in sel[3:].split(",")] if sel.startswith("id:") else [v for v in places if v["kind"] in sel.split(",")]
if len(sys.argv) > 5:
    pick = [v for v in pick if v.get("pos") == sys.argv[5]]
(C.ROOT / "shots").mkdir(exist_ok=True)
pick, w = pick[first:first + n], 520 if n < 13 else 400
cols = 3 if n < 13 else 4
sheet = Image.new("RGB", (cols * w, -(-len(pick) // cols) * w))
for i, v in enumerate(pick):
    im = panel(v["lon"], v["lat"], size, True, w / size)
    im = im.crop((0, 0, w, w))
    d = ImageDraw.Draw(im)
    x, y = TO(v["lon"], v["lat"])
    d.rectangle((0, 0, w, 14), fill="black")
    d.text((3, 1), f"{v['id']} {v['name']} [{v['pos']}] crown {v['crown']}", fill="yellow")
    for q in range(100, w, 100):                        # ticks every 100 pixels, to read positions for overrides.json
        d.line((q, 14, q, 20), fill="cyan")
        d.line((0, q, 6, q), fill="cyan")
    sheet.paste(im, (i % cols * w, i // cols * w))
f = f"shots/contact_{sel.split(':')[-1].split(',')[0]}_{first}.png"
sheet.save(f)
print(f, len(pick))
json.dump({"size": size, "w": w, "c": {v["id"]: [v["lon"], v["lat"]] for v in pick}}, open(f[:-4] + ".json", "w"))

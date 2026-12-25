# Contract between the parts

Goal: for any date and time, show which beer gardens, cafés, bars and squares in Konstanz are in the sun.
A larger area must only need a change of `BOX` in `pipeline/config.py`.

Principle: for each terrace we precompute a **horizon profile** (how high the surroundings stand in each
direction). The browser computes the sun position and compares. No server, no API key, any date.

## Conventions
- Pipeline CRS: EPSG:25832 (ETRS89 / UTM 32N, metres). Site: WGS84 lon/lat.
- Azimuth: degrees clockwise from **true** north. Grid north differs from true north by the meridian convergence
  (about +0.13° in Konstanz): the horizon engine corrects for it.
- Heights: metres DHHN2016. Swiss heights (LN02) are lowered by the offset measured in the overlap (-0.31 m).
- Time shown to the user: always Europe/Berlin, whatever the device time zone.
- Python: `.venv/bin/python -m pipeline.<module>`, run from the repo root. JS: plain ES modules, no build step.
- Raw downloads: `data/raw/` (gitignored). Intermediate: `data/build/` (gitignored). Published: `docs/`.

## pipeline/config.py
`BOX` (west, south, east, north), `CITY`, `BUFFER_M = 800`, `RES = 0.5`, `AZ0 = 48.0`, `AZ_STEP = 2.0`, `N_AZ = 133`
(bin centres 48°, 50° … 312°), `EYE_HEIGHT = 1.2`, `N_POINTS = 5`, `ELEV_QUANT = 0.26`, paths. The raster is the box plus buffer.

## data/build (`pipeline.heights`)
- `dsm.npy`, `dtm.npy`: float32 [row, col], row 0 = north, 0.5 m. `grid.json`: `{x0, y1, res, width, height}`
  (x0 = west edge, y1 = north edge; pixel centre = x0+(col+.5)*res, y1-(row+.5)*res).
- `cls.npy`: uint8; 0 ground/low (<2 m above DTM), 1 solid (building, wall, bridge), 2 vegetation.
- `clear` in `overrides.json`: canopies over tables that the laser took for trees. `horizon.load_rasters()` returns the
  rasters without them; `tiles` uses the same function.

## data/build/venues_points.json (`pipeline.venues`)
List, same order as `venues.json`: `{id, points: [[x, y] × 5]}`. Points in EPSG:25832 on open ground, spread along the seats.

## docs/data/venues.json (`pipeline.venues`)
```
{ "generated": "ISO date", "areas": [{"id":…,"name":"Konstanz","bbox":[w,s,e,n],"ring":[[lon,lat],…]}], "outline": [ring],
  "venues": [ {
    "id": "stable string",
    "name": "Hafenhalle", "kind": "biergarten|cafe|bar|restaurant|other|square|park|beach",
    "lat": 0, "lon": 0,              // centre of the seats, 6 decimals
    "addr": "Hafenstraße 10", "arr": "Altstadt",   // arr = quarter
    "pos": "mapped|checked|near|guess",            // how the position of the seats is known: area in OSM, aerial picture, one point, front of the house
    "crown": 0,                      // how many of the 5 points lie below a crown; from 3 on the app says "under trees"
    "facing": 135,                   // outward normal of the front, degrees from true north
    "hours": "OSM opening_hours string", "osm": "node/123", "web": "https://…"
  } ] }
```
Fields without a value are left out. The app also understands `also` (more kinds for the filter) and `unsure` (probably closed).
Corrections by hand: `pipeline/overrides.json`, with a reason for each.

## docs/data/horizon.bin + horizon.json (`pipeline.horizon`)
`horizon.json`: `{"az0":48,"azStep":2,"nAz":133,"nPoints":5,"quant":0.26,"layers":["solid","all"],"n":<venues>,"ids":"<hash>"}`
(`ids` = 32-bit FNV-1a, 8 hex digits, of the venue ids in order, joined by a line feed; `model.js` refuses other data)
`horizon.bin`: Uint8, order `[venue][point][layer][az]`. Value × 0.26 = obstruction elevation angle in degrees
(255 = 66.3° or more, treat as always blocked; the sun reaches 65.8°). `solid` = buildings and terrain, `all` = also trees.

## docs/tiles (`python -m pipeline.tiles`)
`docs/tiles/{z}/{x}/{y}.png`: Web-Mercator XYZ, 512×512 px, RGB, 8 bit, not interlaced. Three levels: z16 (≈0.79 m/px),
z15 (1.57) and z14 (3.14). A pixel of z15 and z14 is one of the four pixels below it, the second highest.
- `v = R*256 + G`; bit 15 of v = vegetation; `(v & 0x7fff) / 10` = surface height in m DHHN2016.
  Rounded to: ground 0.1 m, roofs 0.2, crowns 0.5 (z16); ground 0.2, roofs 0.5, crowns 1 (z15, z14).
- `B / 2` = surface height above the ground in m (at most 127.5). At crowns: ground height = surface − B/2.
  At roofs (2 m or more above ground) only a rough value in steps of 4 m, never below 4 m.
- Pixels outside the raster: bare ground, B = 0. The layer finds the end of the data from B.
- `docs/tiles/meta.json`: `{"z":16,"size":512,"xmin":,"xmax":,"ymin":,"ymax":,"tiles":["x/y",…],"minHeight":,"maxHeight":,
  "levels":{"16":{xmin,xmax,ymin,ymax,tiles},"15":…,"14":…},
  "cells":{"perTile":4,"width":,"height":,"max":"base64","min":"base64"}}`. The first keys describe z16.
  `cells`: one byte per ≈100 m cell, row by row from (xmin, ymin): highest surface and lowest ground in m DHHN2016, rounded
  outwards. The layer uses them to skip tiles that cannot throw a shadow into the view.

## JS modules (docs/js)
- `sun.js`: `sunPosition(date, lat, lon) → {azimuth, elevation}` in degrees, elevation with refraction;
  `sunTimes(date, lat, lon) → {rise, set, noon}`.
- `model.js`: `loadModel(baseUrl) → Model`; `model.state(i, date) → {sun, tree, shade}` (fractions of the 5
  points: lit / shaded only by trees / shaded by buildings); `model.timeline(i, day, stepMin)`; `model.nextChange(i, date)`.
- `weather.js`: Open-Meteo forecast for one fixed point in Konstanz, with fog (weather codes 45 and 48).
- `shadow-layer.js`: `new ShadowLayer({tilesUrl})`, `.addTo(map, beforeId)`, `.setSun(azimuth, elevation)`,
  `.setVisible(bool)`, `.setTreeStrength(0..1)`, `.remove()`. Draws the real shadows of the visible part of the map.
- Map library: MapLibre GL JS, vendored in `docs/vendor/`.

## 3D view (optional, loaded only when the user taps "3D")
- `docs/data/points.json` (`pipeline.venues`): `{"ids": hash as in horizon.json, "points": [[[east, north] × 5], …]}`, metres (true
  directions) from the `lat`/`lon` of the venue, same order as `venues.json`.
- `docs/js/scene3d.js`: `openScene(container, {tilesUrl, lat, lon, points, radius = 150, reducedMotion, bare, padding, label, level, lock}) → Promise<Scene>`.
  It adds its own canvas and hour labels to `container` and reads heights from `docs/tiles/16`. `bare`: trees without leaves;
  `padding: {top, right, bottom, left}`: px that the app covers, the first picture leaves them free; `label`: aria-label of the canvas,
  which takes the keyboard focus. The promise is rejected, and `container` is empty again, if there is no WebGL2, no height data, not
  enough memory, a lost context or no answer after 30 s; the app then shows the chair. Scene:
  - `setSun({az, el, state})`: `state` = `sun | tree | shade | night`, taken from the list; it decides the colour of the terrace marker.
  - `setPath([{az, el, min, state, label}], {bare})`: the run of the sun for the day, in steps of 5 minutes; `label` only on full
    hours ("14"); `bare` as above, for another day.
  - `setView({bearing, pitch, distance})`, `getView()`, `resize()`, `destroy()` (frees all GPU and CPU memory, also the GL context).
  - `onError(callback)`: context lost or not enough memory; the app then closes the view with a message. Reason `'too slow'`: the app
    changes to the chair.
  - Slow graphics: the scene times its frames in motion and lowers its quality in up to 3 steps, and carefully up again (`stats.level`, 0..3).
    `setQuality({level, lock})` or the options `level`, `lock`: fixed quality for tests. Never more than two pictures wait for the GPU.
  - `pause()`, `resume()`: no drawing and no worker requests while the user sits on the chair; `setSun`, `setPath`, `setView` may be called meanwhile.
    `stats.open`: ms of the opening `{compile, pipelines, picture, tiles, model, sun, all}`. Reason `'worker'` of `onError`: the shadow worker is silent.
  - Shadows are computed on the CPU in `scene3d-sun.js` (worker): one sweep over the heights away from the sun, no shadow pass on the GPU.
- `docs/js/chair.js`: `drawChair(canvas, {curves: {skyline, roofs, band}, path, now, theme})`: the view from the terrace chair. The skyline is the
  **median** of the five interpolated profiles (`all` layer; `solid` for "through bare branches"); 255 = always blocked. Only this
  definition agrees with the list.
- `docs/js/here.js`: `spot({lat, lon, acc}, model, tilesUrl, name) → Promise<{M, lat, lon, acc, moved} | null>`: a `Model` with one venue (`me: true`)
  and its own `points`, for the position of the user; `null` inside a large building. The profiles use the rules of `pipeline/horizon.py`: change both
  together (`tests/js/here.test.js` compares them). `hasHeights(areas, pos)` must be true before, because tiles outside of the raster hold bare ground.
  The position never goes into the address or into a request; only the tiles around it are loaded.
- While the view is open the shadow layer of the map is hidden (`setVisible(false)`), which frees its memory after 2 s.
- Colours of the sun path and the terrace always come from the list (`model.js` periods), never from the scene.

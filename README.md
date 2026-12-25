# Sunny Spots in Konstanz

Which beer gardens, cafés, bars and squares in Konstanz are in the sun, now or at any other time? Live: **https://oduerr.github.io/sunny-spots-konstanz/**

Area: the municipality from Paradies to Hörnle, with the old town, the harbour, Petershausen, the university, Staad and Egg. Mainau, Litzelstetten and Kreuzlingen are not in it yet. Interface in German, French and English. Sister project of [Cafés de Paris](https://oduerr.github.io/cafesdeparis/).

## How it works
1. A height model with 0.5 m cells is made from the laser scan (surface and ground, 1 m), the official 3D buildings (LoD2) and, for Kreuzlingen, the Swiss surface model.
2. For five points at every place, `pipeline/horizon.py` computes how high the surroundings stand in each direction (every 2°), once with and once without trees. Hills up to 60 km away count too.
3. The browser computes the position of the sun and compares. This works for every date without a server. The weather forecast comes from Open-Meteo.

The shadows on the map are computed in the browser from the same heights (`docs/js/shadow-layer.js`, WebGL2). The optional 3D view is loaded only after a tap on "3D".

"Sun", "through trees" and "shade" are different states. Places where at least 3 of the 5 points lie below crowns are marked "under trees" and have their own filter, because in summer that shade may be what you want.

## What was measured
Comparison with the shadows in the aerial picture of 18 June 2025 (`tools/validate/photo_shadow.py`; the ray march there shares no code with the pipeline):

- Six areas of 400 m × 400 m: 95 to 98 % of the clear paved cells agree. Light and dark ground counted equally: 77 to 93 %. With a wrong sun direction: about 50 %.
- 657 clear points at the places: 95 % agree. 3 % are light in the picture but shaded in the app, 1 % the other way round. Parasols count as light in this test.
- The time was not known. All six areas give 13:50 to 13:57. The best sun is about 5° too low, so real shadows are a little longer than ours. Away from trees and with roofs 0.5 m wider the difference is 1.2°. Roof overhangs are missing in our heights, and trees have grown since 2020.

This is one moment at midday in June. Low winter sun was not compared with a picture.

**Your own position** (`docs/js/here.js`): after a tap on the location button the list says how long the sun stays where you stand, with the same 3D view. The browser computes the horizon profiles from the height tiles; the position does not leave the device. For a try from elsewhere: `?at=47.6612,9.1762`.

**AR test**, only with `?ar=1` (`docs/js/ar.js`): the run of the sun over the camera picture, for a place or for your position. Outside of the covered area it shows only the run of the sun. The head of the file says how to remove it.

`?perf=1` measures the page on a real device, `?perf=gpu` the 3D scene.

## Limits
- There is no open register of terraces. Of 191 places, the position of the tables was checked by hand in the aerial picture for 73 and is mapped in OpenStreetMap for 13. For 81 it is a guess: in front of the house. The app says which. The rest are squares, parks, beaches and one garden known only as a point.
- How good is a guess? An independent look at 30 random guesses found 5 on the wrong side of the house (corrected since) and 6 more that are doubtful. In narrow lanes the picture shows nothing.
- Seats on a roof or a raised terrace (for example Clubhaus Lände) are computed at ground level.
- 107 places in OpenStreetMap say nothing about seats outside. They are left out. So are 15 bakeries with seats outside.
- The laser scan is from 30 January 2020. Trees have grown or were cut since. The buildings are from 2026.
- Trees count as solid from the ground to the crown: low sun that shines in below a crown is not known.
- Parasols, awnings and ships are not known.
- The forecast often misses fog over the lake. From October to March the app says so.

## Files
- `docs/`: the site (no build step). `docs/data/`: places and horizon profiles. `docs/tiles/`: height tiles.
- `pipeline/`: Python code that builds the data. `CONTRACT.md`: file formats and conventions.
- `pipeline/overrides.json`: corrections by hand, each with a reason.
- `tests/`, `tools/`: tests, pictures, validation.

## Rebuild
```
uv sync
for m in fetch_heights fetch_osm heights venues places horizon tiles; do .venv/bin/python -m pipeline.$m; done
.venv/bin/python -m pytest tests/test_*.py && node --test tests/js
.venv/bin/python tools/check_tasks.py /tmp/out            # browser checks; --browser webkit|firefox
python3 -m http.server -d docs 8000
```
`fetch_heights --photos` also loads the aerial pictures for the checks. For a larger area change `BOX` in `pipeline/config.py`.

## Data and licences
- Datenquelle: LGL, www.lgl-bw.de, [dl-de/by-2-0](https://www.govdata.de/dl-de/by-2-0): DGM1, DOM1, LoD2 (data changed); DOP20 only for checks. https://opengeodata.lgl-bw.de/
- © swisstopo: swissSURFACE3D raster, swissALTI3D
- Copernicus DEM GLO-30: © DLR e.V. 2010–2014 and © Airbus Defence and Space GmbH 2014–2018, provided under COPERNICUS by the European Union and ESA; all rights reserved
- © OpenStreetMap contributors: ODbL. `docs/data/venues.json` is derived from it and is therefore also under the ODbL.
- Weather: Open-Meteo, CC BY 4.0. Basemap: OpenFreeMap, OpenMapTiles.

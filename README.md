# Overland Atlas

A globe + gallery of two motorcycle trips. `index.html` is a Claude Design component
(runtime in `support.js`); everything it shows comes from the `media/` directory.

## Layout

```
media/
  photos/        original JPEGs — date, GPS, camera and description are read from EXIF
  routes/        Google My Maps KMZ exports, one per trip
  exif.csv       optional sidecar with a "Filename" and a "Description" column per photo
  derived/       generated: web/ (≤2000 px), thumb/ (≤640 px), routes/*.json (simplified lines)
  manifest.json  generated: what the page fetches
examples/
  exif.csv           sample sidecar showing the expected columns
  Example Trip.kml   sample route showing the KML structure the build script reads
```

## What is (and isn't) in git

Only the page, the scripts and the examples are tracked. Everything under `media/` is
gitignored — photos, videos, RAW files, KMZ routes, `exif.csv` and all generated output —
so a fresh clone starts with empty `media/photos/` and `media/routes/` folders. To get a
working gallery you need to supply:

| File | Required | Source |
|------|----------|--------|
| `media/photos/*.jpg` | yes | Your originals. Only `.jpg`/`.jpeg` are picked up by the build; RAW and video files can sit alongside them and are ignored. |
| `media/routes/*.kmz` | yes | One per trip. Export from Google My Maps (⋮ → *Export to KML/KMZ*), or zip a hand-written KML like [examples/Example Trip.kml](examples/Example%20Trip.kml). |
| `media/exif.csv` | no | Caption / GPS sidecar. Copy [examples/exif.csv](examples/exif.csv) and edit. |

`media/derived/` and `media/manifest.json` are rebuilt from those by the script below;
never edit them by hand.

## Workflow

1. **Add media.** Drop photos into `media/photos/` and one KMZ per trip into `media/routes/`.

2. **(Optional) Fill in `media/exif.csv`.** Start from `examples/exif.csv`. The columns are:

   | Column | Used by | Notes |
   |--------|---------|-------|
   | `Filename` | both scripts | Must match the file in `media/photos/` exactly. Rows with an empty `Filename` are skipped (handy for tracking RAWs you haven't exported). |
   | `Description` | both scripts | The caption. Takes precedence over the photo's EXIF `ImageDescription`. |
   | `GPS Coordinates` | `update_exif.py` | `"lat, lon"` in decimal degrees. |
   | `Location` | `update_exif.py` | Free-text place name written into EXIF. |
   | `RAW filename`, `Date Taken`, `Camera Model`, `Tags`, `Was Edited` | neither | Bookkeeping only; keep or drop as you like. |

3. **(Optional) Write the sidecar into the files.** If your photos lack GPS or a description
   in EXIF, push the CSV values into the files themselves so the build can read them:

   ```bash
   pip install -r requirements.txt
   ```

   ```bash
   python3 update_exif.py          # dry run — shows what would change
   ```

   ```bash
   python3 update_exif.py --write  # actually writes JPEG EXIF / MP4 tags
   ```

4. **Build.** Generates resized copies, simplified route lines and the manifest:

   ```bash
   python3 scripts/build_media.py
   ```

   Needs only the Python standard library plus `sips` (macOS) for resizing; without `sips`
   the page falls back to the originals. Pass `--force` to regenerate every resized copy.

5. **Serve.** The page fetches the manifest, so it needs HTTP:

   ```bash
   python3 -m http.server 8765
   ```

   Then open http://localhost:8765/

## How captions and places are derived

Each photo's caption is, in order of precedence: its row in `exif.csv`, then its EXIF
`ImageDescription` (camera placeholders are ignored, and a trailing " - Place" suffix is
dropped since the place is shown separately), then its place name.

Each photo is matched to the nearest route and labelled with the nearest waypoint, a nearby
city, or "Between A and B" along the route. Photos without GPS still appear in the gallery
but get no pin on the globe. The first route uses the page's accent colour.

## Route file structure

The build reads the first `.kml` inside each `.kmz` and looks for:

- `<Document><name>` — the trip name (falls back to the filename).
- `<Placemark>` with a `<Point>` — a named marker. It is drawn on the globe as a dot in the
  route's colour labelled with its `<name>` (everything before the first comma, so
  "Ulan-Ude, Buryatia, Russia" shows as "Ulan-Ude"), and it labels nearby photos.
  Points without a name are ignored, and a name is only taken once per trip.
- `<Placemark>` with a `<LineString>` — the route line. Multiple line placemarks are
  concatenated in document order. Coordinates are `lon,lat[,alt]` as in standard KML.

Google My Maps exports already have this shape. To make a KMZ from the example by hand:

```bash
cd examples && zip "../media/routes/Example Trip.kmz" "Example Trip.kml"
```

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
```

## Adding photos or routes

Drop files into `media/photos/` or `media/routes/`, then rebuild:

```bash
python3 scripts/build_media.py
```

The script needs only the Python standard library plus `sips` (macOS) for resizing; without
`sips` the page falls back to the originals. Pass `--force` to regenerate every resized copy.

Each photo's caption is its EXIF `ImageDescription` (camera placeholders are ignored, and a
trailing " - Place" suffix is dropped since the place is shown separately). `exif.csv` overrides
it; photos with no description fall back to their place name.

Each photo is matched to the nearest route and labelled with the nearest waypoint, a nearby
city, or "Between A and B" along the route. Photos without GPS still appear in the gallery
but get no pin on the globe. The first route uses the page's accent colour.

## Running

The page fetches the manifest, so it needs to be served over HTTP:

```bash
python3 -m http.server 8765
```

Then open http://localhost:8765/

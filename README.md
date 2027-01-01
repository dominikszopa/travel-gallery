# Map-based travel photo gallery

A photo and video gallery with a map view that can show a travel route on a globe and where the photos were taken.

## Layout

```
media/
  photos/        original JPEGs and .mp4/.mov videos — date, GPS, camera and description are
                 read from EXIF (photos) or the container metadata (videos)
  routes/        Google My Maps KMZ exports, one per trip
  exif.csv       optional sidecar with a "Filename" and a "Description" column per file
  copyright.json optional creator / copyright notice written into every file's metadata
  derived/       generated: web/ (≤3000 px photos, video posters and H.264 transcodes),
                 thumb/ (≤640 px), routes/*.json (simplified lines)
  manifest.json  generated: what the page fetches
examples/
  exif.csv           sample sidecar showing the expected columns
  copyright.json     sample copyright config
  Example Trip.kml   sample route showing the KML structure the build script reads
```

## What is (and isn't) in git

Only the page, the scripts and the examples are tracked. Everything under `media/` is
gitignored — photos, videos, RAW files, KMZ routes, `exif.csv`, `copyright.json` and all generated output —
so a fresh clone starts with empty `media/photos/` and `media/routes/` folders. To get a
working gallery you need to supply:

| File | Required | Source |
|------|----------|--------|
| `media/photos/*.jpg` | yes | Your photos. Only `.jpg`/`.jpeg` are picked up; RAW files can sit alongside them and are ignored. |
| `media/photos/*.mp4`, `*.mov` | no | Your videos. Date, GPS and description are read from the file's own metadata (phones write these; `scripts/update_exif.py` can add them from the CSV). Other video formats are ignored. |
| `media/routes/*.kmz` | yes | One per trip. Export from Google My Maps (⋮ → *Export to KML/KMZ*), or zip a hand-written KML like [examples/Example Trip.kml](examples/Example%20Trip.kml). |
| `media/exif.csv` | no | Caption / GPS sidecar. Copy [examples/exif.csv](examples/exif.csv) and edit. |
| `media/copyright.json` | no | Creator, copyright notice, contact email, rights URL and usage terms for `scripts/update_exif.py` to embed. Copy [examples/copyright.json](examples/copyright.json) and edit. |

`media/derived/` and `media/manifest.json` are rebuilt from those by the script below;
never edit them by hand.

## Workflow

Every command below is also available from an interactive menu, which asks before anything
that writes to your files or the live site:

```bash
./menu.sh
```

1. **Add media.** Drop photos and videos into `media/photos/` and one KMZ per trip into `media/routes/`.

2. **(Optional) Fill in `media/exif.csv`.** Start from `examples/exif.csv`. The columns are:

   | Column | Used by | Notes |
   |--------|---------|-------|
   | `Filename` | both scripts | Must match the file in `media/photos/` exactly (photo or video). Rows with an empty `Filename` are skipped (handy for tracking RAWs you haven't exported). |
   | `Description` | both scripts | The caption. Takes precedence over the photo's EXIF `ImageDescription`. |
   | `GPS Coordinates` | `scripts/update_exif.py` | `"lat, lon"` in decimal degrees. |
   | `Location` | `scripts/update_exif.py` | Free-text place name written into EXIF. |
   | `Hidden` | `scripts/build_media.py` | `yes` (or `y`, `true`, `x`, `1`) leaves the file out of the globe and the gallery, and the next media deploy removes it from the live site. Clear the cell to bring it back. The file itself stays in `media/photos/`. |
   | `RAW filename`, `Date Taken`, `Camera Model`, `Tags`, `Was Edited` | neither | Bookkeeping only; keep or drop as you like. |

   To start from what the files already carry, pre-populate the CSV from their metadata
   (date, place, GPS, description, camera). It only adds rows for files that have none and
   fills empty cells, so it never overwrites what you've typed. Files without a description
   (or with only a place name in that tag) get an empty `Description`:

   ```bash
   python3 scripts/populate_exif_csv.py          # dry run — shows what would be added
   ```

   ```bash
   python3 scripts/populate_exif_csv.py --write  # actually writes media/exif.csv
   ```

3. **(Optional) Write the sidecar into the files.** If your photos lack GPS or a description
   in EXIF, push the CSV values into the files themselves so the build can read them.
   If `media/copyright.json` exists, the same run also embeds its copyright details in
   **every** photo and video in `media/photos/` (in the CSV or not): Exif `Artist` /
   `Copyright`, IPTC-IIM `By-line` / `Copyright Notice` and XMP `dc:creator` / `dc:rights` /
   `xmpRights` for photos, and QuickTime `Artist` / `Copyright` plus the same XMP for videos.
   The `email` goes into XMP IPTC Core `CreatorContactInfo` (the creator email Lightroom and
   Bridge show) and, for photos, IPTC-IIM `Contact`, since IIM has no email field. Use `url`
   only for a web page about the rights; either can be left empty.
   `{year}` in a value becomes the year the file was taken (the CSV's `Date Taken`, else the
   file's own date). Empty fields are left alone in the files. The resized web copies keep
   these tags. This part needs [exiftool](https://exiftool.org) (`brew install exiftool` /
   `apt install libimage-exiftool-perl`):

   ```bash
   pip install -r requirements.txt
   ```

   ```bash
   python3 scripts/update_exif.py          # dry run — shows what would change
   ```

   ```bash
   python3 scripts/update_exif.py --write  # actually writes JPEG EXIF / MP4 tags
   ```

4. **Build.** Generates resized copies, video posters and transcodes, simplified route lines
   and the manifest:

   ```bash
   python3 scripts/build_media.py
   ```

   Needs only the Python standard library plus `sips` (macOS) for resizing photos; without
   `sips` the page falls back to the originals. Videos use `ffmpeg` if it is installed
   (`brew install ffmpeg` / `apt install ffmpeg`); on a Mac without it the built-in
   `qlmanage` grabs the poster frame and `avconvert` transcodes, so nothing extra is needed.
   Pass `--force` to regenerate every derived file, transcodes included (slow).

5. **Serve.** The page fetches the manifest, so it needs HTTP:

   ```bash
   python3 scripts/serve.py 8765
   ```

   Then open http://localhost:8765/. It also prints a network address (e.g. http://192.168.1.20:8765/)
   that a phone on the same Wi-Fi can open; pass `--bind 127.0.0.1` to keep it to this machine.

## Tests

Browser tests check that the page's controls work and that videos really play. They open the
page in your installed Google Chrome (in the background) and need `ffmpeg`:

```bash
python3 -m venv .venv-tests && .venv-tests/bin/pip install -r requirements-test.txt
```

```bash
.venv-tests/bin/pytest
```

The last item in `./menu.sh` does both. Add `--headed` to watch the browser, or `-k video` to run
only the tests with "video" in their name. A failed test leaves a screenshot and a trace in
`.test-results/`; open a trace with `.venv-tests/bin/playwright show-trace <trace.zip>`.

The tests never touch your `media/`: they generate a small gallery in a temporary folder and run
the real `scripts/build_media.py` on it. Map tiles and fonts are stand-ins, and React and MapLibre
are downloaded once into `tests/.cache/`, so later runs work offline. If the page starts using
another outside address, the tests fail until `_outside` in [tests/conftest.py](tests/conftest.py)
knows about it.

Every pull request runs them in Chrome on GitHub ([tests.yml](.github/workflows/tests.yml)). To run them
in WebKit, the engine behind Safari, as well, start the workflow by hand: Actions → Tests → *Run
workflow*, and pick the branch. The swipe and pinch tests are Chrome only. A failed run keeps its
screenshots and traces as a download on the run's page. To run WebKit here too (about 90 MB to
download), use `.venv-tests/bin/playwright install webkit`, then
`.venv-tests/bin/pytest --browser webkit`.

Neither is an iPhone, which has its own rules for autoplay and full screen, so try the viewer on a
real phone after changing it.

## Deploying (Railway)

The live site is https://atlas-production-94f1.up.railway.app (Railway project `overland-atlas`,
service `atlas`). It runs on [Railway](https://railway.com) as one Caddy container built from
[Dockerfile](Dockerfile) (config in [Caddyfile](Caddyfile)) that serves `index.html`,
`support.js` and `/media/*`. `/srv/media` inside the container is a persistent Railway
**volume**, so photos survive redeploys and restarts and are never part of the image or git.
The project's infrastructure (service, volume, healthcheck, restart policy) is declared in
[.railway/railway.py](.railway/railway.py).

```
laptop                                     Railway service "atlas"
  index.html, support.js ── railway up ──▶  image: caddy + page
  media/ (built locally) ── deploy.sh  ──▶  volume "atlas-volume" mounted at /srv/media
```

### Updating the live site

```bash
scripts/deploy.sh          # rebuild media, deploy the page, sync media to the volume
```

```bash
scripts/deploy.sh code     # only the page changed (index.html, support.js, Caddyfile)
```

```bash
scripts/deploy.sh media    # only photos / routes / exif.csv changed
```

```bash
scripts/deploy.sh plan     # estimate what a media sync would upload, without uploading
```

The media sync ([scripts/deploy_media.py](scripts/deploy_media.py)) runs
`scripts/build_media.py`, compares what `media/manifest.json` references against the
volume, and prints an estimate before uploading anything:

```
==> Upload estimate
    new directories : 2 (312 files, 240.1 MB), one upload call each
    changed files   : 5 (3.2 MB)
    to delete       : 1
    total to upload : 317 files, 243.3 MB (site media is 251.0 MB)
==> Uploading with 6 parallel upload(s)
[██████████░░░░░░░░░░░░░░░░░░]  36%  114/317 files  88.0 MB/243.3 MB  1m05s  ETA 1m52s  derived/web/DSCF1801.jpg
```

Only the resized copies, video posters and transcodes, and route lines are uploaded (or
the originals when no derived copy exists); RAW files and unreferenced originals never leave
your machine. A file
is uploaded when it is new, has a different size, or is newer than the volume's copy. A
directory that does not exist on the volume yet goes up in a single call, which is far faster
than the roughly five seconds of connection overhead each per-file call costs (pass
`--no-bulk` to `deploy_media.py` for exact per-file progress instead). The manifest is
uploaded last and only if everything else succeeded, and files no longer referenced are
deleted afterwards, so the site never points at a missing file. `DEPLOY_PARALLEL` sets the
number of concurrent uploads (default 6). Uploads go through Railway's SSH file transfer,
which is why the CLI needs an SSH key registered with `railway ssh keys add`.

### One-time setup on a new machine

```bash
brew install railway && railway login && railway link
```

```bash
ssh-keygen -t ed25519 && railway ssh keys add
```

```bash
pip install -r requirements.txt   # railway_sdk, for `railway config plan / apply`
```

To change infrastructure (volume size, healthcheck, region, replicas), edit
`.railway/railway.py`, then run `railway config plan` and `railway config apply`.
Because the service owns a volume it runs as a single replica; a code deploy restarts the
container, so expect a few seconds of downtime per deploy. Media syncs do not restart it.

## How captions and places are derived

Each item's caption is, in order of precedence: its row in `exif.csv`, then its own
description tag — EXIF `ImageDescription` for photos, the MP4 description or comment for
videos (camera placeholders are ignored, and a trailing " - Place" suffix is dropped since
the place is shown separately) — then its place name.

Each item is matched to the nearest route and labelled with the nearest waypoint, a nearby
city, or "Between A and B" along the route. Photos and videos without GPS still appear in
the gallery but get no pin on the globe. The first route uses the page's accent colour.

## Videos

`.mp4` and `.mov` files in `media/photos/` are treated like photos: they get a pin on the
globe and a tile in the gallery (both marked with a play badge and the clip length), and
open in the viewer as an inline player with the native controls, and start playing as soon
as they are opened or swiped to. Swiping and tapping for details work on the space around
the player.

The build reads from the container metadata, in the same places phones and
`scripts/update_exif.py` write it:

- **Date** — the `©day` / `com.apple.quicktime.creationdate` tag when present (local time,
  like EXIF). Otherwise the movie header's creation time, which is UTC, shifted to the time
  zone the clip's longitude implies (or this machine's zone if it has no GPS).
- **GPS** — ISO 6709 in `©xyz` (Android, `scripts/update_exif.py`) or
  `com.apple.quicktime.location.ISO6709` (iPhone).
- **Camera, size, length** — make/model keys, the video track's dimensions (rotation
  applied) and the movie duration, shown in the viewer's detail line.

Derived files, all under `media/derived/`:

| File | What |
|------|------|
| `web/<name>.<ext>.jpg` | poster frame (≤3000 px), shown in the viewer before play |
| `thumb/<name>.<ext>.jpg` | gallery tile / globe pin (≤640 px) |
| `web/<name>.mp4` | H.264/AAC transcode fitting 1920 px, ≤8 Mbps, fast-start, made only when needed |

A video is transcoded when it is bigger than 1080p or 40 MB, is a `.mov`, or is not H.264
(HEVC from an iPhone, for example); otherwise the original is served as it is. The
transcode's bitrate is capped at 8 Mbps, and never above the original's own average
bitrate, so a low-bitrate HEVC clip does not come out bigger than its source. Thresholds
are constants at the top of `scripts/build_media.py`. When a poster frame cannot be
extracted (no `ffmpeg` and not on a Mac) the video still appears, as a blank tile with a
play badge.

In `media/manifest.json` every item carries `type` (`photo` or `video`); videos add `src`
(the playable file), `poster`, `thumb` and `duration` in seconds.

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

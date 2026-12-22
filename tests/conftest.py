"""Fixtures for the browser tests: a small generated gallery, served locally, opened in real Chrome.

Nothing here reads or writes the project's own media/. The page and scripts/build_media.py are copied to
a temporary folder, test media is generated there, and the real build script turns it into a manifest.
Every request that leaves localhost is answered here: libraries come from tests/.cache (downloaded once),
fonts and map tiles are blank stand-ins. An address nobody planned for fails the test.
"""
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from functools import partial
from pathlib import Path
from urllib.parse import urlparse

import pytest
from PIL import Image, ImageDraw
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(__file__).resolve().parent / ".cache"
sys.path.insert(0, str(ROOT / "scripts"))
from serve import QuietServer, RangeHandler  # noqa: E402

DESKTOP = {"width": 1280, "height": 720}
PHONE = {"width": 390, "height": 844}

# Newest first, the order the page shows them in: (file, date, GPS or None, caption in exif.csv).
# The two "stack" photos share one spot. The .mov is far enough down the gallery to start off screen.
ITEMS = [
    ("first.jpg", "2017-08-20", (43.12, 131.88), "Caption from the CSV"),
    ("clip.mp4", "2017-08-19", (52.0, 113.0), "Landscape clip"),
    ("nogps.jpg", "2017-08-18", None, "No GPS on this one"),
    ("exifcaption.jpg", "2017-08-17", (35.0, 100.0), None),
    ("stack1.jpg", "2017-08-16", (48.4802, 135.0719), "Stack one"),
    ("stack2.jpg", "2017-08-15", (48.4802, 135.0719), "Stack two"),
    *[(f"filler{n}.jpg", f"2017-08-{14 - n:02d}", None, f"Filler {n}") for n in range(1, 8)],
    ("phone.mov", "2017-08-02", None, "Phone clip"),
    ("last.jpg", "2017-08-01", None, "The oldest photo"),
]
FILES = [i[0] for i in ITEMS]
HIDDEN = "hidden.jpg"


def _photo(path, n, caption, gps):
    img = Image.new("RGB", (900, 1200), ((n * 53) % 200 + 40, (n * 97) % 200 + 40, (n * 31) % 200 + 40))
    ImageDraw.Draw(img).text((300, 550), path.stem, fill="white", font_size=60)
    exif = Image.Exif()
    exif[0x010E] = caption
    if gps:
        def dms(v):
            v = abs(v)
            return (int(v), int(v * 60 % 60), round(v * 3600 % 60, 3))
        lat, lon = gps
        exif[0x8825] = {1: "N" if lat >= 0 else "S", 2: dms(lat), 3: "E" if lon >= 0 else "W", 4: dms(lon)}
    img.save(path, exif=exif)


def _video(path, size, codec, gps):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=15:duration=20",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=20", *codec, "-pix_fmt", "yuv420p", "-c:a", "aac"]
    if gps:
        # the tag iPhones write; ffmpeg's plain "location" becomes a 'loci' atom, which the build does not read
        cmd += ["-movflags", "use_metadata_tags",
                "-metadata", f"com.apple.quicktime.location.ISO6709={gps[0]:+.4f}{gps[1]:+.4f}/"]
    subprocess.run([*cmd, str(path)], check=True)


@pytest.fixture(scope="session")
def site(tmp_path_factory):
    """A built gallery in a temporary folder: the real page, the real build script, generated media."""
    if not shutil.which("ffmpeg"):
        pytest.exit("The tests need ffmpeg to make their test videos (brew install ffmpeg).", returncode=2)
    root = tmp_path_factory.mktemp("site")
    photos, routes, scripts = root / "media/photos", root / "media/routes", root / "scripts"
    for d in (photos, routes, scripts):
        d.mkdir(parents=True)
    for f in ("index.html", "support.js", "scripts/build_media.py"):
        shutil.copy(ROOT / f, root / f)

    for n, (name, _, gps, _) in enumerate(ITEMS):
        if name.endswith(".jpg"):
            _photo(photos / name, n, "Caption from EXIF", gps)
    _photo(photos / HIDDEN, 99, "Should never be seen", (10.0, 20.0))
    gps = {i[0]: i[2] for i in ITEMS}
    _video(photos / "clip.mp4", "640x360", ["-c:v", "libx264"], gps["clip.mp4"])
    _video(photos / "phone.mov", "360x640",
           ["-c:v", "libx265", "-tag:v", "hvc1", "-x265-params", "log-level=error"], gps["phone.mov"])

    with (root / "media/exif.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Filename", "Date Taken", "Description", "Hidden"])
        w.writerows([name, date, caption or "", ""] for name, date, _, caption in ITEMS)
        w.writerow([HIDDEN, "2017-08-10", "Should never be seen", "yes"])
    with zipfile.ZipFile(routes / "Example Trip.kmz", "w") as z:
        z.write(ROOT / "examples/Example Trip.kml", "doc.kml")

    subprocess.run([sys.executable, str(scripts / "build_media.py")], check=True)
    return root


@pytest.fixture(scope="session")
def manifest(site):
    return json.loads((site / "media/manifest.json").read_text())


class _Handler(RangeHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def site_url(site):
    with QuietServer(("127.0.0.1", 0), partial(_Handler, directory=str(site))) as httpd:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        yield f"http://localhost:{httpd.server_port}/"
        httpd.shutdown()


# --------------------------------------------------------------------------- everything outside localhost

def _library(url):
    """A library from unpkg, kept in tests/.cache. The URL carries the version, so an upgrade refetches."""
    path = CACHE / re.sub(r"[^\w.@-]+", "_", url.split("://", 1)[1])
    if not path.exists():
        with urllib.request.urlopen(url, timeout=60) as r:
            body = r.read()
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(body)
    return path.read_bytes()


def _blank_tile():
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (20, 40, 60)).save(buf, "JPEG")
    return buf.getvalue()


TILE = _blank_tile()
TILEJSON = json.dumps({"tilejson": "2.2.0", "minzoom": 0, "maxzoom": 6,
                       "tiles": ["https://demotiles.maplibre.org/tiles/{z}/{x}/{y}.pbf"]})


def _outside(route, problems):
    url = route.request.url
    host, path = urlparse(url).hostname, urlparse(url).path
    if host == "unpkg.com":
        body, kind = _library(url), "text/css" if path.endswith(".css") else "text/javascript"
    elif host == "fonts.googleapis.com":
        body, kind = "", "text/css"
    elif host == "tiles.maps.eox.at":
        body, kind = TILE, "image/jpeg"
    elif host == "demotiles.maplibre.org":
        # an empty body is a valid, empty vector tile or glyph range
        body, kind = (TILEJSON, "application/json") if path.endswith(".json") else ("", "application/x-protobuf")
    else:
        problems.append(f"request to an address the tests do not stub: {url}")
        route.abort()
        return
    # React is loaded with crossorigin + integrity, which needs the CORS header
    route.fulfill(status=200, body=body, content_type=kind, headers={"Access-Control-Allow-Origin": "*"})


# --------------------------------------------------------------------------- browser

@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args, browser_name):
    args = dict(browser_type_launch_args)
    if browser_name != "chromium":
        return args
    # installed Chrome: the Chromium that Playwright downloads cannot play H.264
    args.setdefault("channel", "chrome")
    args["args"] = [*args.get("args", []), "--enable-unsafe-swiftshader"]  # WebGL without a GPU
    return args


@pytest.fixture
def open_gallery(new_context, site_url):
    """open_gallery(phone=False) -> a loaded page. Afterwards the test fails on any script error,
    console error or unplanned outside request the page produced."""
    problems = []

    def on_console(m):
        if m.type == "error" or "Atlas:" in m.text:
            problems.append(f"console {m.type}: {m.text} ({m.location.get('url')})")

    def _open(phone=False):
        ctx = new_context(viewport=PHONE if phone else DESKTOP, has_touch=phone, is_mobile=phone)
        ctx.route(lambda url: url.startswith("http") and urlparse(url).hostname != "localhost",
                  lambda route: _outside(route, problems))
        page = ctx.new_page()
        page.set_default_timeout(10_000)
        page.on("pageerror", lambda e: problems.append(f"script error: {e}"))
        page.on("console", on_console)
        page.goto(site_url)
        expect(page.locator("figure")).to_have_count(len(ITEMS))
        return page

    yield _open
    assert not problems, "The page reported problems:\n" + "\n".join(problems)


@pytest.fixture
def page(open_gallery):
    return open_gallery()


@pytest.fixture
def phone(open_gallery):
    return open_gallery(phone=True)

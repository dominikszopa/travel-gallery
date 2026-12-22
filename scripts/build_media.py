#!/usr/bin/env python3
"""Scan ./media and build everything index.html needs.

Inputs  (hand-managed):
  media/photos/*.jpg        original photos (EXIF date, GPS, camera, description are read)
  media/photos/*.mp4|.mov   original videos (date, GPS, camera, description are read from the
                            MP4/QuickTime metadata, as written by phones or by scripts/update_exif.py)
  media/routes/*.kmz        Google My Maps exports, one per trip
  media/exif.csv            optional sidecar: a "Filename" column plus "Description", "Location",
                            "Date Taken" and "Hidden" per file

Captions come from, in order of precedence: exif.csv, the file's own description tag
(EXIF ImageDescription, or the MP4 description/comment), and finally the computed place name.
A "Date Taken" in exif.csv (YYYY-MM-DD, optionally followed by HH:MM or HH:MM:SS) beats the
file's own date, for videos whose creation date was reset by an export or edit.
A file whose "Hidden" cell in exif.csv is yes / y / true / x / 1 is left out of the manifest, so it
appears on neither the globe nor the gallery (and the media sync removes it from the live site).

Outputs (generated, safe to delete):
  media/derived/web/*.jpg   viewer-size copies  (max 3000 px); for videos, the poster frame
  media/derived/web/*.mp4   H.264 transcodes of videos that are large or not web-playable
  media/derived/thumb/*.jpg gallery/pin copies  (max 640 px)
  media/derived/routes/*.json  simplified route lines + waypoints per trip
  media/manifest.json       what the page fetches

Pure standard library. Photos are resized with `sips` (macOS); without it the page falls
back to the originals. Videos use `ffmpeg` when it is installed, otherwise the macOS
built-ins `qlmanage` (poster frame) and `avconvert` (transcode); with neither, a video is
served as-is with no poster.

Usage:  python3 scripts/build_media.py [--force]
"""
from __future__ import annotations

import csv
import hashlib
import html
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "media"
PHOTOS = MEDIA / "photos"
ROUTES = MEDIA / "routes"
DERIVED = MEDIA / "derived"
IMAGE_EXT, VIDEO_EXT = (".jpg", ".jpeg"), (".mp4", ".mov")
WEB_MAX, THUMB_MAX = 3000, 640
VIDEO_MAX_PX = 1920    # a video wider or taller than this is transcoded down to fit (1080p)
VIDEO_MAX_MB = 40      # ... as is one whose original is bigger than this, or that is not H.264 in an .mp4
VIDEO_MAX_KBPS = 8000  # transcode bitrate ceiling; also never above the original's own average bitrate
HIDDEN_YES = {"yes", "y", "true", "x", "1"}  # exif.csv "Hidden" values that leave a file out
POSTER_AT = 1.0        # seconds into a clip for its poster frame (skips the black first frame)
SIMPLIFY_DEG = 0.0015  # ~150 m; keeps route JSON small
NEAR_KM = 25           # farther than this from a waypoint -> "Near X"
FAR_KM = 120           # farther than this from any waypoint/city -> "Between A and B" along the route
TRIP_GAP_DAYS = 45     # a gap this long between photos starts a new trip (used to match photos to routes)

# Fallback gazetteer for stretches between route waypoints: name, lon, lat, country.
CITIES = [
    ("Moscow", 37.62, 55.75, "Russia"), ("Istanbul", 28.98, 41.01, "Türkiye"), ("Tehran", 51.39, 35.69, "Iran"),
    ("Beijing", 116.40, 39.90, "China"), ("Delhi", 77.21, 28.61, "India"), ("Tashkent", 69.24, 41.31, "Uzbekistan"),
    ("Almaty", 76.89, 43.24, "Kazakhstan"), ("Novosibirsk", 82.93, 55.03, "Russia"), ("Vladivostok", 131.89, 43.12, "Russia"),
    ("Ulan-Ude", 107.58, 51.83, "Russia"), ("Irkutsk", 104.28, 52.29, "Russia"), ("Ulaanbaatar", 106.92, 47.92, "Mongolia"),
    ("Astana", 71.43, 51.13, "Kazakhstan"), ("Bishkek", 74.60, 42.87, "Kyrgyzstan"), ("Osh", 72.80, 40.53, "Kyrgyzstan"),
    ("Dushanbe", 68.79, 38.56, "Tajikistan"), ("Khorog", 71.55, 37.49, "Tajikistan"), ("Samarkand", 66.97, 39.65, "Uzbekistan"),
    ("Bukhara", 64.42, 39.77, "Uzbekistan"), ("Khiva", 60.36, 41.38, "Uzbekistan"), ("Ashgabat", 58.38, 37.95, "Turkmenistan"),
    ("Mashhad", 59.61, 36.30, "Iran"), ("Yazd", 54.37, 31.90, "Iran"), ("Esfahan", 51.67, 32.65, "Iran"),
    ("Shiraz", 52.53, 29.59, "Iran"), ("Tabriz", 46.29, 38.08, "Iran"), ("Yerevan", 44.51, 40.18, "Armenia"),
    ("Tbilisi", 44.79, 41.72, "Georgia"), ("Baku", 49.87, 40.41, "Azerbaijan"), ("Trabzon", 39.72, 41.00, "Türkiye"),
    ("Ankara", 32.86, 39.93, "Türkiye"), ("Sofia", 23.32, 42.70, "Bulgaria"), ("Bucharest", 26.10, 44.43, "Romania"),
    ("Kyiv", 30.52, 50.45, "Ukraine"), ("Yekaterinburg", 60.61, 56.84, "Russia"), ("Omsk", 73.37, 54.99, "Russia"),
    ("Barnaul", 83.78, 53.36, "Russia"), ("Chita", 113.50, 52.03, "Russia"), ("Khabarovsk", 135.07, 48.48, "Russia"),
    ("Birobidzhan", 132.93, 48.79, "Russia"), ("Blagoveshchensk", 127.53, 50.26, "Russia"), ("Semey", 80.23, 50.41, "Kazakhstan"),
    ("Öskemen", 82.61, 49.95, "Kazakhstan"), ("Karakol", 78.39, 42.49, "Kyrgyzstan"), ("Naryn", 75.98, 41.43, "Kyrgyzstan"),
    ("Murghab", 73.97, 38.17, "Tajikistan"), ("Kabul", 69.17, 34.53, "Afghanistan"), ("Islamabad", 73.09, 33.68, "Pakistan"),
    ("Urumqi", 87.62, 43.83, "China"), ("Kashgar", 75.99, 39.47, "China"), ("Baghdad", 44.36, 33.31, "Iraq"),
    ("Dubai", 55.27, 25.20, "UAE"), ("Cairo", 31.24, 30.04, "Egypt"), ("Karachi", 67.01, 24.86, "Pakistan"),
    ("Astrakhan", 48.04, 46.35, "Russia"),
]

FORCE = "--force" in sys.argv

# --------------------------------------------------------------------------- EXIF

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}


def _read_ifd(buf: bytes, off: int, end: str) -> dict:
    out = {}
    if off + 2 > len(buf):
        return out
    n = struct.unpack(end + "H", buf[off:off + 2])[0]
    for i in range(n):
        e = off + 2 + i * 12
        if e + 12 > len(buf):
            break
        tag, typ, cnt = struct.unpack(end + "HHI", buf[e:e + 8])
        size = TYPE_SIZE.get(typ)
        if size is None:
            continue
        total = size * cnt
        voff = e + 8 if total <= 4 else struct.unpack(end + "I", buf[e + 8:e + 12])[0]
        raw = buf[voff:voff + total]
        if len(raw) < total:
            continue
        if typ == 2:
            text = raw.split(b"\0", 1)[0]
            try:
                val = text.decode("utf-8").strip()
            except UnicodeDecodeError:
                val = text.decode("latin-1", "replace").strip()
        elif typ in (1, 7):
            val = raw
        elif typ == 3:
            val = struct.unpack(end + f"{cnt}H", raw)
        elif typ in (4, 9):
            val = struct.unpack(end + ("I" if typ == 4 else "i") * cnt, raw)
        else:  # rationals
            fmt = ("II" if typ == 5 else "ii") * cnt
            nums = struct.unpack(end + fmt, raw)
            val = tuple((nums[j] / nums[j + 1]) if nums[j + 1] else 0.0 for j in range(0, len(nums), 2))
        if isinstance(val, tuple) and len(val) == 1:
            val = val[0]
        out[tag] = val
    return out


def read_exif(path: Path) -> dict:
    """Return {date, lat, lon, alt, make, model, description, place, focal, fnumber, exposure, iso, orientation, w, h}."""
    data = path.read_bytes()
    info: dict = {}
    if data[:2] != b"\xff\xd8":
        return info
    p = 2
    while p + 4 <= len(data):
        if data[p] != 0xFF:
            p += 1
            continue
        marker = data[p + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            p += 2
            continue
        if marker == 0xDA:  # start of scan; nothing useful after this
            break
        seglen = struct.unpack(">H", data[p + 2:p + 4])[0]
        seg = data[p + 4:p + 2 + seglen]
        if marker == 0xE1 and seg[:6] == b"Exif\0\0" and "make" not in info:
            info.update(_parse_tiff(seg[6:]))
        elif marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", seg[1:5])
            info["w"], info["h"] = w, h
        p += 2 + seglen
    if info.get("orientation", 1) in (5, 6, 7, 8) and "w" in info:
        info["w"], info["h"] = info["h"], info["w"]
    return info


def _parse_tiff(t: bytes) -> dict:
    end = "<" if t[:2] == b"II" else ">"
    ifd0 = _read_ifd(t, struct.unpack(end + "I", t[4:8])[0], end)
    out = {
        "make": ifd0.get(0x010F, ""),
        "model": ifd0.get(0x0110, ""),
        "orientation": ifd0.get(0x0112, 1),
    }
    out["description"], out["place"] = split_description(ifd0.get(0x010E, ""))
    if 0x8769 in ifd0:
        ex = _read_ifd(t, ifd0[0x8769], end)
        out["date"] = ex.get(0x9003) or ex.get(0x9004)
        out["exposure"] = ex.get(0x829A)
        out["fnumber"] = ex.get(0x829D)
        out["iso"] = ex.get(0x8827)
        out["focal"] = ex.get(0x920A)
    if 0x8825 in ifd0:
        g = _read_ifd(t, ifd0[0x8825], end)

        def dms(v, ref, neg):
            if not isinstance(v, tuple) or len(v) != 3:
                return None
            d = v[0] + v[1] / 60 + v[2] / 3600
            return -d if ref == neg else d

        lat = dms(g.get(2), g.get(1), "S")
        lon = dms(g.get(4), g.get(3), "W")
        if lat is not None and lon is not None and (lat, lon) != (0.0, 0.0):
            out["lat"], out["lon"] = lat, lon
        alt = g.get(6)
        if isinstance(alt, (int, float)) and alt:
            ref = g.get(5)
            below = (ref == 1) or (isinstance(ref, bytes) and ref[:1] == b"\x01")
            out["alt"] = -alt if below else alt
    return out


PLACEHOLDER_DESCRIPTIONS = {"olympus digital camera", "sony dsc", "default", "exif_jpeg_picture", "digital camera"}


def split_description(raw) -> tuple[str, str]:
    """Split an EXIF ImageDescription into (caption, place), either '' if absent or camera noise.

    Cameras fill the tag with placeholders ("OLYMPUS DIGITAL CAMERA") or binary tuning
    blobs (Samsung); real captions written by photo tools (and update_exif.py) often end
    in " - <place>", which is split off as the place.
    """
    if not isinstance(raw, str):
        return "", ""
    text = " ".join(raw.split())
    if not text or text.lower() in PLACEHOLDER_DESCRIPTIONS or text.upper().startswith("DCIM"):
        return "", ""
    readable = sum(c.isalpha() or c.isspace() for c in text) / len(text)
    if readable < 0.7 or not any(c.isalpha() for c in text):
        return "", ""
    head, sep, tail = text.rpartition(" - ")
    if sep and head and tail and len(tail) <= 60 and len(tail.split()) <= 6:
        return head.strip(), tail.strip()
    return text, ""


def clean_description(raw) -> str:
    """Caption text from an EXIF ImageDescription; the page shows the place separately, so it is dropped."""
    return split_description(raw)[0]


BRANDS = {"olympus imaging corp.": "Olympus", "olympus corporation": "Olympus", "sony": "Sony", "lge": "LG",
          "lg electronics": "LG", "google": "", "samsung": "Samsung", "apple": "", "dji": "DJI", "canon": "Canon",
          "nikon corporation": "Nikon"}
MODELS = {"LG-H873": "LG G6", "FC3582": "DJI Mini 3 Pro"}  # model codes -> product names


def camera_name(make: str, model: str) -> str:
    brand = BRANDS.get(make.strip().lower(), make.split(" ")[0].title() if make else "")
    model = MODELS.get(model.strip(), model.strip())
    if brand and model.lower().startswith(brand.lower()):
        brand = ""
    return " ".join(x for x in (brand, model) if x)


def exif_line(e: dict) -> str:
    parts = []
    cam = camera_name(e.get("make", ""), e.get("model", ""))
    if cam:
        parts.append(cam)
    if e.get("focal"):
        f = round(e["focal"], 1)
        parts.append(f"{f:g} mm")
    if e.get("fnumber"):
        parts.append(f"f/{e['fnumber']:.1f}".replace(".0", ""))
    if e.get("exposure"):
        s = e["exposure"]
        if s < 1:
            inv = 1 / s
            inv = round(inv, -1) if inv > 100 else round(inv)  # 1/814 -> 1/810, like a camera would show
            parts.append(f"1/{int(inv)} s")
        else:
            parts.append(f"{s:.0f} s")
    if e.get("iso"):
        parts.append(f"ISO {int(e['iso'])}")
    if e.get("alt"):
        parts.append(f"{round(e['alt'])} m")
    return " · ".join(parts)


# --------------------------------------------------------------------------- KMZ

def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def _dp(points, tol):
    """Douglas-Peucker on [lon, lat] lists (iterative)."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        ax, ay = points[a]
        bx, by = points[b]
        dx, dy = bx - ax, by - ay
        seg = math.hypot(dx, dy)
        best, idx = 0.0, -1
        for i in range(a + 1, b):
            px, py = points[i]
            d = abs(dy * px - dx * py + bx * ay - by * ax) / seg if seg else math.hypot(px - ax, py - ay)
            if d > best:
                best, idx = d, i
        if best > tol and idx > 0:
            keep[idx] = True
            stack.append((a, idx))
            stack.append((idx, b))
    return [p for p, k in zip(points, keep) if k]


def _kml_text(s: str) -> str:
    """Text content of a KML element: unwrap CDATA sections, unescape the rest."""
    parts = re.split(r"<!\[CDATA\[(.*?)\]\]>", s, flags=re.S)
    return "".join(p if i % 2 else html.unescape(p) for i, p in enumerate(parts)).strip()


def parse_kmz(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        kml_name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
        kml = z.read(kml_name).decode("utf-8", "replace")
    doc_name = re.search(r"<Document>\s*<name>(.*?)</name>", kml, re.S)
    name = (_kml_text(doc_name.group(1)) if doc_name else path.stem)
    lines, waypoints, seen = [], [], set()
    for m in re.finditer(r"<Placemark>(.*?)</Placemark>", kml, re.S):
        body = m.group(1)
        nm = re.search(r"<name>(.*?)</name>", body, re.S)
        nm = (_kml_text(nm.group(1)) if nm else "")
        cm = re.search(r"<coordinates>(.*?)</coordinates>", body, re.S)
        if not cm:
            continue
        coords = [[round(float(c.split(",")[0]), 5), round(float(c.split(",")[1]), 5)] for c in cm.group(1).split()]
        if "<LineString>" in body:
            lines.append({"name": nm, "coords": _dp(coords, SIMPLIFY_DEG)})
        elif "<Point>" in body and nm and nm not in seen:
            seen.add(nm)
            waypoints.append({"name": nm, "lon": coords[0][0], "lat": coords[0][1]})
    return {"key": slugify(name), "name": name, "file": f"media/routes/{path.name}", "lines": lines, "waypoints": waypoints}


# --------------------------------------------------------------------------- geo helpers

def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def route_points(route):
    """All line points of a route, in travel order (cached on the route)."""
    if "_pts" not in route:
        route["_pts"] = [pt for line in route["lines"] for pt in line["coords"]]
        # index along the route of each waypoint = nearest line point
        for w in route["waypoints"]:
            w["_idx"] = min(range(len(route["_pts"])), key=lambda i: haversine_km(w["lat"], w["lon"], route["_pts"][i][1], route["_pts"][i][0])) if route["_pts"] else 0
    return route["_pts"]


def nearest_route(lat, lon, routes):
    best = (float("inf"), None, -1)
    for r in routes:
        for i, (x, y) in enumerate(route_points(r)):
            d = haversine_km(lat, lon, y, x)
            if d < best[0]:
                best = (d, r, i)
    return best  # (km off the line, route, index along route)


def nearest_waypoint(lat, lon, route):
    best = (float("inf"), None)
    for w in route["waypoints"]:
        d = haversine_km(lat, lon, w["lat"], w["lon"])
        if d < best[0]:
            best = (d, w)
    return best


def nearest_city(lat, lon):
    return min(((haversine_km(lat, lon, c[2], c[1]), c) for c in CITIES), key=lambda t: t[0])


def country_of(waypoint_name: str) -> str:
    parts = [p.strip() for p in waypoint_name.split(",") if p.strip()]
    return parts[-1] if len(parts) > 1 else ""


def short_name(full: str) -> str:
    return full.split(",")[0].strip()


def pretty_place(full: str) -> str:
    """'Ulan-Ude, Buryatia, Russia' -> 'Ulan-Ude, Buryatia · Russia'."""
    parts = [p.strip() for p in full.split(",") if p.strip()]
    if len(parts) < 2:
        return full
    return ", ".join(parts[:-1]) + " · " + parts[-1]


def route_endpoint(route, first: bool):
    lines = route["lines"]
    if not lines:
        return ""
    x, y = lines[0]["coords"][0] if first else lines[-1]["coords"][-1]
    d, w = nearest_waypoint(y, x, route)
    return short_name(w["name"]) if w else ""


def describe_location(lat, lon, route, idx, off_km) -> str:
    """Nearest waypoint/city name, 'Near X', or 'Between A and B' along the route."""
    d_w, w = nearest_waypoint(lat, lon, route)
    d_c, city = nearest_city(lat, lon)
    if w and d_w <= d_c:
        best, name = d_w, pretty_place(w["name"])
    else:
        best, name = d_c, city[0] + " · " + city[3]
    if best <= NEAR_KM:
        return name
    if best <= FAR_KM:
        return "Near " + name
    if off_km <= FAR_KM:  # on the route but a long way from anything named
        before = [x for x in route["waypoints"] if x["_idx"] <= idx]
        after = [x for x in route["waypoints"] if x["_idx"] > idx]
        if before and after:
            a, b = before[-1], after[0]
            ca, cb = country_of(a["name"]), country_of(b["name"])
            tail = " · " + ca if ca and ca == cb else ""
            return f"Between {short_name(a['name'])} and {short_name(b['name'])}{tail}"
    return "Near " + name


def assign_trips(photos, routes):
    """Match photos to routes.

    Photos are first grouped into trips by time (a gap of TRIP_GAP_DAYS starts a new one). If
    there are as many groups as routes, each group is matched to the route it lies closest to
    (biggest group first), which keeps a later trip that revisits an earlier road from being
    swallowed by it. Otherwise every photo simply takes its nearest route.
    """
    located = [ph for ph in photos if ph["lat"] is not None]
    for ph in located:
        ph["_near"] = {r["key"]: nearest_route(ph["lat"], ph["lon"], [r]) for r in routes}
    groups, cur = [], []
    for ph in sorted(photos, key=lambda x: x["iso"]):
        if cur and (datetime.fromisoformat(ph["iso"]) - datetime.fromisoformat(cur[-1]["iso"])).days > TRIP_GAP_DAYS:
            groups.append(cur)
            cur = []
        cur.append(ph)
    if cur:
        groups.append(cur)

    if len(groups) == len(routes) and routes:
        free = list(routes)
        for g in sorted(groups, key=len, reverse=True):
            g_loc = [ph for ph in g if ph["lat"] is not None]
            if not g_loc or not free:
                continue
            best = min(free, key=lambda r: sum(ph["_near"][r["key"]][0] for ph in g_loc) / len(g_loc))
            free.remove(best)
            for ph in g:
                ph["trip"] = best["key"]
    else:
        for ph in located:
            key = min(ph["_near"], key=lambda k: ph["_near"][k][0])
            ph["trip"] = key
    for ph in located:
        if ph["trip"]:
            off, r, idx = ph["_near"][ph["trip"]]
            ph["place"] = describe_location(ph["lat"], ph["lon"], r, idx, off)
        del ph["_near"]


# --------------------------------------------------------------------------- images

def resize(src: Path, dst: Path, max_px: int, ffmpeg_ok: bool = False) -> bool:
    """JPEG copy of src no larger than max_px, via sips. ffmpeg_ok allows ffmpeg where there is no sips
    (Linux); it is only right for images without EXIF orientation, i.e. the video posters."""
    if dst.exists() and not FORCE and dst.stat().st_mtime >= src.stat().st_mtime:
        return True
    if shutil.which("sips"):
        dst.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "82",
                            str(src), "--out", str(dst)], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"  ! sips failed for {src.name}: {r.stderr.strip()}", file=sys.stderr)
            return False
        return True
    if ffmpeg_ok and shutil.which("ffmpeg"):
        dst.parent.mkdir(parents=True, exist_ok=True)
        scale = f"scale='min({max_px},iw)':'min({max_px},ih)':force_original_aspect_ratio=decrease"
        return _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", scale, "-q:v", "3", str(dst)], src.name)
    return False


# --------------------------------------------------------------------------- video metadata (MP4 / QuickTime)

MAC_EPOCH = datetime(1904, 1, 1, tzinfo=timezone.utc)
# Apple 'mdta' keys and iTunes/3GPP-style atoms -> our field names. scripts/update_exif.py writes ©xyz / ©des / ©cmt.
META_KEYS = {
    "com.apple.quicktime.location.iso6709": "gps", "\xa9xyz": "gps",
    "com.apple.quicktime.creationdate": "day", "\xa9day": "day",
    "com.apple.quicktime.make": "make", "com.android.manufacturer": "make",
    "com.apple.quicktime.model": "model", "com.android.model": "model",
    "com.apple.quicktime.description": "description", "\xa9des": "description",
    "com.apple.quicktime.comment": "comment", "\xa9cmt": "comment",
    "com.android.capture.fps": "fps",
}
WEB_CODECS = {"avc1", "avc3"}  # H.264; everything else (HEVC, AV1, ProRes...) is transcoded


def _boxes(buf: bytes, start: int = 0):
    """Yield (type, payload) for the boxes laid out back to back in buf[start:]."""
    off, end = start, len(buf)
    while off + 8 <= end:
        size, typ = struct.unpack(">I4s", buf[off:off + 8])
        hdr = 8
        if size == 1:
            size, hdr = struct.unpack(">Q", buf[off + 8:off + 16])[0], 16
        elif size == 0:
            size = end - off
        if size < hdr:
            break
        yield typ.decode("latin-1"), buf[off + hdr:off + size]
        off += size


def _find(buf: bytes, path: str) -> bytes | None:
    """Payload of the first box at a slash-separated path inside buf, e.g. 'mdia/minf/stbl/stsd'."""
    head, _, rest = path.partition("/")
    for typ, body in _boxes(buf):
        if typ == head:
            return _find(body, rest) if rest else body
    return None


def _read_moov(path: Path) -> bytes | None:
    """Payload of the top-level 'moov' box, found by seeking over the (huge) 'mdat'."""
    with path.open("rb") as fh:
        while True:
            head = fh.read(8)
            if len(head) < 8:
                return None
            size, typ = struct.unpack(">I4s", head)
            hdr = 8
            if size == 1:
                size, hdr = struct.unpack(">Q", fh.read(8))[0], 16
            elif size == 0:  # box runs to the end of the file
                size = path.stat().st_size - fh.tell() + hdr
            if size < hdr:
                return None
            if typ == b"moov":
                return fh.read(size - hdr)
            fh.seek(size - hdr, 1)


def _meta_items(meta: bytes) -> dict:
    """{key: value} from a 'meta' box: Apple 'mdta' keys or iTunes '©xxx' atoms, each holding a 'data' box."""
    if meta[4:8] != b"hdlr":  # ISO-style meta is a full box (version/flags first); QuickTime's is not
        meta = meta[4:]
    keys, items = [], {}
    for typ, body in _boxes(meta):
        if typ == "keys":  # entries: size, namespace ('mdta'), name
            keys = [name.decode("utf-8", "replace") for _, name in _boxes(body, 8)]
        elif typ == "ilst":
            for tag, entry in _boxes(body):
                data = _find(entry, "data")
                if data is None or len(data) < 8:
                    continue
                kind, raw = struct.unpack(">I", data[:4])[0] & 0xFFFFFF, data[8:]
                if kind in (0, 1):
                    val = raw.decode("utf-8", "replace").strip("\0 ")
                elif kind == 23 and len(raw) >= 4:
                    val = struct.unpack(">f", raw[:4])[0]
                else:
                    continue
                idx = struct.unpack(">I", tag.encode("latin-1"))[0]  # mdta entries are numbered into 'keys'
                items[(keys[idx - 1] if 0 < idx <= len(keys) else tag).lower()] = val
    return items


def _udta_text(body: bytes) -> str:
    """Text of a 3GPP-style user-data atom (2-byte length, 2-byte language, string), as Android writes ©xyz."""
    n = struct.unpack(">H", body[:2])[0] if len(body) >= 4 else 0
    raw = body[4:4 + n] if n and 4 + n <= len(body) else body
    return raw.decode("utf-8", "replace").strip("\0 ")


def _video_track(trak: bytes, info: dict) -> None:
    """Fill w/h (as displayed, i.e. after the track's rotation matrix) and codec from the video track."""
    hdlr, tkhd = _find(trak, "mdia/hdlr"), _find(trak, "tkhd")
    if not hdlr or hdlr[8:12] != b"vide" or not tkhd:
        return
    m = 52 if tkhd[0] == 1 else 40  # matrix offset (64-bit times in version 1)
    a, b, _, c, d = struct.unpack(">5i", tkhd[m:m + 20])
    w, h = (round(v / 65536) for v in struct.unpack(">II", tkhd[m + 36:m + 44]))
    if a == 0 and d == 0:  # rotated 90° or 270°: the matrix swaps the axes
        w, h = h, w
    if w and h:
        info["w"], info["h"] = w, h
    stsd = _find(trak, "mdia/minf/stbl/stsd")
    if stsd and len(stsd) >= 16:
        info["codec"] = stsd[12:16].decode("latin-1")


def _video_datetime(day: str | None, utc: datetime | None, lon: float | None) -> datetime | None:
    """Wall-clock capture time, like EXIF gives for photos. A creation-date tag carries local time;
    the movie header only has UTC, which is shifted by the zone the longitude implies (or this
    machine's zone when the clip has no GPS)."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})", day or "")
    if m:
        return datetime(*map(int, m.groups()))
    if utc:
        local = utc + timedelta(hours=round(lon / 15)) if lon is not None else utc.astimezone()
        return local.replace(tzinfo=None)
    return None


def read_video_meta(path: Path) -> dict:
    """Return {dt, lat, lon, alt, w, h, codec, duration, fps, make, model, description, place} from the headers."""
    moov = _read_moov(path)
    info: dict = {}
    if not moov:
        return info
    tags: dict = {}
    for typ, body in _boxes(moov):
        if typ == "mvhd":
            ct, _, ts, dur = struct.unpack(">QQIQ", body[4:32]) if body[0] == 1 else struct.unpack(">IIII", body[4:20])
            if ts and dur:
                info["duration"] = dur / ts
            if ct:
                info["utc"] = MAC_EPOCH + timedelta(seconds=ct)
        elif typ == "trak":
            _video_track(body, info)
        elif typ == "meta":
            tags.update(_meta_items(body))
        elif typ == "udta":
            for sub, b in _boxes(body):
                if sub == "meta":
                    tags.update(_meta_items(b))
                elif sub in META_KEYS:
                    tags.setdefault(sub, _udta_text(b))
    fields: dict = {}
    for k, v in tags.items():
        if META_KEYS.get(k) and v not in (None, ""):
            fields.setdefault(META_KEYS[k], v)
    m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)?", str(fields.get("gps", "")).strip())
    if m:
        lat, lon = float(m.group(1)), float(m.group(2))
        if (lat, lon) != (0.0, 0.0):
            info["lat"], info["lon"] = lat, lon
            if m.group(3):
                info["alt"] = float(m.group(3))
    for k in ("make", "model", "fps"):
        if k in fields:
            info[k] = fields[k]
    info["description"], info["place"] = split_description(fields.get("description") or fields.get("comment") or "")
    info["dt"] = _video_datetime(fields.get("day"), info.get("utc"), info.get("lon"))
    return info


def fmt_duration(secs: float) -> str:
    t = int(round(secs))
    return f"{t // 60}:{t % 60:02d}"


def video_line(e: dict) -> str:
    parts = []
    cam = camera_name(str(e.get("make", "")), str(e.get("model", "")))
    if cam:
        parts.append(cam)
    if e.get("w") and e.get("h"):
        parts.append(f"{e['w']}×{e['h']}")
    if e.get("fps"):
        parts.append(f"{round(e['fps'])} fps")
    if e.get("duration"):
        parts.append(fmt_duration(e["duration"]))
    if e.get("alt"):
        parts.append(f"{round(e['alt'])} m")
    return " · ".join(parts)


# --------------------------------------------------------------------------- video derived files

def _run(cmd: list[str], label: str) -> bool:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        why = ((r.stderr or r.stdout).strip().splitlines() or [f"exit {r.returncode}"])[-1]
        print(f"  ! {cmd[0]} failed for {label}: {why}", file=sys.stderr)
    return r.returncode == 0


def _fresh(src: Path, dst: Path) -> bool:
    return dst.exists() and not FORCE and dst.stat().st_mtime >= src.stat().st_mtime


def poster_frame(src: Path, dst: Path, max_px: int, at: float) -> bool:
    """Write one frame of the video as a JPEG no larger than max_px: ffmpeg, else Quick Look (macOS)."""
    if _fresh(src, dst):
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("ffmpeg"):
        scale = f"scale='min({max_px},iw)':'min({max_px},ih)':force_original_aspect_ratio=decrease"
        ok = _run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", str(src),
                   "-frames:v", "1", "-vf", scale, "-q:v", "3", str(dst)], src.name)
        return ok and dst.exists()
    if shutil.which("qlmanage") and shutil.which("sips"):
        with tempfile.TemporaryDirectory() as tmp:
            _run(["qlmanage", "-t", "-s", str(max_px), "-o", tmp, str(src)], src.name)
            png = next(Path(tmp).glob("*.png"), None)
            if png is None:
                print(f"  ! qlmanage produced no frame for {src.name}", file=sys.stderr)
                return False
            return _run(["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "82",
                         str(png), "--out", str(dst)], src.name)
    return False


def needs_transcode(src: Path, e: dict) -> bool:
    too_big = max(e.get("w") or 0, e.get("h") or 0) > VIDEO_MAX_PX or src.stat().st_size > VIDEO_MAX_MB * 1024 * 1024
    return too_big or src.suffix.lower() != ".mp4" or e.get("codec") not in WEB_CODECS


def max_kbps(src: Path, e: dict) -> int:
    """Video bitrate ceiling: VIDEO_MAX_KBPS, lowered to the original's average bitrate so a transcode
    never comes out bigger than the file it was made from (low-bitrate HEVC would otherwise grow)."""
    dur = e.get("duration") or 0
    if dur <= 0:
        return VIDEO_MAX_KBPS
    return max(1000, min(VIDEO_MAX_KBPS, int(src.stat().st_size * 8 / dur / 1000) - 128))  # less the audio track


def transcode(src: Path, dst: Path, e: dict) -> bool:
    """H.264/AAC .mp4 fitting in VIDEO_MAX_PX, bitrate capped by max_kbps, fast-start: ffmpeg, else avconvert (macOS)."""
    if _fresh(src, dst):
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.stem + ".part.mp4")  # never leave a half-written file under the final name
    if shutil.which("ffmpeg"):
        scale = f"scale='min({VIDEO_MAX_PX},iw)':'min({VIDEO_MAX_PX},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
        cap = max_kbps(src, e)
        ok = _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-vf", scale, "-c:v", "libx264", "-preset", "medium",
                   "-crf", "23", "-maxrate", f"{cap}k", "-bufsize", f"{2 * cap}k", "-pix_fmt", "yuv420p",
                   "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k", str(tmp)], src.name)
    elif shutil.which("avconvert"):
        ok = _run(["avconvert", "--preset", "Preset1920x1080", "--source", str(src), "--output", str(tmp), "--replace"], src.name)
    else:
        return False
    if ok and tmp.exists():
        tmp.replace(dst)
        return True
    tmp.unlink(missing_ok=True)
    return False


# --------------------------------------------------------------------------- main

def csv_datetime(value: str, file_dt: datetime | None) -> datetime | None:
    """Parse an exif.csv "Date Taken" cell. A bare date keeps the file's time of day when the file
    agrees on the day, otherwise it means noon."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2}))?)?", value.strip())
    if not m:
        return None
    y, mo, d, h, mi, sec = m.groups()
    try:
        if h is not None:
            return datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0))
        day = datetime(int(y), int(mo), int(d))
    except ValueError:
        return None
    if file_dt and file_dt.date() == day.date():
        return file_dt
    return day.replace(hour=12)


def main():
    descriptions, locations, dates, hidden = {}, {}, {}, set()
    csv_file = MEDIA / "exif.csv"
    if csv_file.exists():
        with csv_file.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                name, desc = (row.get("Filename") or "").strip(), clean_description(row.get("Description") or "")
                if name and desc:
                    descriptions[name] = desc
                loc = (row.get("Location") or "").strip()
                if name and loc:
                    locations[name] = loc
                taken = (row.get("Date Taken") or "").strip()
                if name and taken:
                    dates[name] = taken
                if name and (row.get("Hidden") or "").strip().lower() in HIDDEN_YES:
                    hidden.add(name)

    routes = [parse_kmz(p) for p in sorted(ROUTES.glob("*.kmz"))]
    print(f"routes: {len(routes)}")

    if hidden:
        print(f"hidden via exif.csv: {len(hidden)} ({', '.join(sorted(hidden))})")
    photos = []
    rel = lambda q: str(q.relative_to(ROOT)).replace("\\", "/")
    for p in sorted(PHOTOS.iterdir()):
        if p.name.startswith(".") or p.suffix.lower() not in IMAGE_EXT + VIDEO_EXT:
            continue
        if p.name in hidden:
            continue
        dt = None
        if p.suffix.lower() in VIDEO_EXT:
            e = read_video_meta(p)
            print(f"  video {p.name}: {'transcoding, ' if needs_transcode(p, e) else ''}poster frame...", flush=True)
            # derived names keep the video's extension so a photo with the same stem cannot collide
            poster = DERIVED / "web" / f"{p.name}.jpg"
            thumb = DERIVED / "thumb" / f"{p.name}.jpg"
            web = DERIVED / "web" / f"{p.stem}.mp4"
            have_poster = poster_frame(p, poster, WEB_MAX, min(POSTER_AT, (e.get("duration") or 2 * POSTER_AT) / 2))
            have_thumb = have_poster and resize(poster, thumb, THUMB_MAX, ffmpeg_ok=True)
            have_web = needs_transcode(p, e) and transcode(p, web, e)
            media = {
                "type": "video",
                "src": rel(web) if have_web else rel(p),
                "poster": rel(poster) if have_poster else None,
                "thumb": rel(thumb) if have_thumb else (rel(poster) if have_poster else None),
                "duration": round(e["duration"], 1) if e.get("duration") else None,
            }
            dt = e.get("dt")
            line = video_line(e)
        else:
            e = read_exif(p)
            web = DERIVED / "web" / f"{p.stem}.jpg"
            thumb = DERIVED / "thumb" / f"{p.stem}.jpg"
            have_web = resize(p, web, WEB_MAX)
            have_thumb = resize(p, thumb, THUMB_MAX)
            media = {
                "type": "photo",
                "src": rel(web) if have_web else rel(p),
                "thumb": rel(thumb) if have_thumb else (rel(web) if have_web else rel(p)),
            }
            if e.get("date"):
                try:
                    dt = datetime.strptime(e["date"], "%Y:%m:%d %H:%M:%S")
                except ValueError:
                    pass
            line = exif_line(e)
        if p.name in dates:  # a Date Taken typed into exif.csv beats the file's own date
            csv_dt = csv_datetime(dates[p.name], dt)
            if csv_dt is None:
                print(f"  warning: {p.name}: unreadable Date Taken {dates[p.name]!r} in exif.csv, ignored")
            dt = csv_dt or dt
        if dt is None:
            dt = datetime.fromtimestamp(p.stat().st_mtime)
        photo = {
            "id": slugify(p.name if media["type"] == "video" else p.stem),
            "file": p.name,
            **media,
            "w": e.get("w"), "h": e.get("h"),
            "iso": dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "date": dt.strftime("%-d %b %Y"),
            "year": dt.year,
            "lat": round(e["lat"], 6) if "lat" in e else None,
            "lon": round(e["lon"], 6) if "lon" in e else None,
            "alt": round(e["alt"]) if e.get("alt") else None,
            "exif": line,
            "trip": None, "place": "", "caption": "",
            "_description": descriptions.get(p.name) or e.get("description", ""),
        }
        photos.append(photo)

    photos.sort(key=lambda x: x["iso"])
    assign_trips(photos, routes)
    for ph in photos:
        print(f"  {ph['file']:36s} {ph['date']:>12s}  {'gps' if ph['lat'] is not None else ' - '}  {ph['trip'] or '-':18s} {ph['place'][:44]:44s}  {ph['exif']}")

    # photos without GPS inherit the trip of the previous photo in time
    last = None
    for ph in photos:
        if ph["trip"]:
            last = ph["trip"]
        elif last:
            ph["trip"] = last
    for ph in photos:
        if ph["file"] in locations:  # a Location typed into exif.csv beats the GPS-derived name
            ph["place"] = locations[ph["file"]]
        if not ph["place"]:
            r = next((r for r in routes if r["key"] == ph["trip"]), None)
            ph["place"] = "Location unknown · " + r["name"] if r else "Location unknown"
        ph["caption"] = ph.pop("_description") or ph["place"]

    # routes ordered by their first photo; write derived line files
    first_photo = {r["key"]: next((ph["iso"] for ph in photos if ph["trip"] == r["key"]), "9999") for r in routes}
    routes.sort(key=lambda r: first_photo[r["key"]])
    (DERIVED / "routes").mkdir(parents=True, exist_ok=True)
    route_meta = []
    for r in routes:
        out = DERIVED / "routes" / f"{r['key']}.json"
        waypoints = [{k: v for k, v in w.items() if not k.startswith("_")} for w in r["waypoints"]]
        body = json.dumps({"lines": r["lines"], "waypoints": waypoints}, separators=(",", ":"))
        out.write_text(body)
        years = sorted({ph["year"] for ph in photos if ph["trip"] == r["key"]})
        route_meta.append({
            "key": r["key"], "name": r["name"], "file": r["file"],
            "data": str(out.relative_to(ROOT)),
            # content hash: the page appends it as ?v= so browsers drop a cached line when it changes
            "v": hashlib.sha1(body.encode()).hexdigest()[:10],
            "from": route_endpoint(r, True), "to": route_endpoint(r, False),
            "years": years, "points": sum(len(l["coords"]) for l in r["lines"]),
        })
        print(f"  route {r['name']}: {route_meta[-1]['from']} → {route_meta[-1]['to']}, {route_meta[-1]['points']} pts")

    manifest = {"generated": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "routes": route_meta, "photos": photos}
    (MEDIA / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    n_video = sum(ph["type"] == "video" for ph in photos)
    print(f"wrote media/manifest.json: {len(photos) - n_video} photos, {n_video} videos, {len(route_meta)} routes")


if __name__ == "__main__":
    main()

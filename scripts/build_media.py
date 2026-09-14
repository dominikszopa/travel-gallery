#!/usr/bin/env python3
"""Scan ./media and build everything index.html needs.

Inputs  (hand-managed):
  media/photos/*.jpg        original photos (EXIF date, GPS, camera, description are read)
  media/routes/*.kmz        Google My Maps exports, one per trip
  media/exif.csv            optional sidecar: a "Filename" and a "Description" column per photo

Captions come from, in order of precedence: exif.csv, the photo's own EXIF ImageDescription,
and finally the computed place name.

Outputs (generated, safe to delete):
  media/derived/web/*.jpg   viewer-size copies  (max 2000 px)
  media/derived/thumb/*.jpg gallery/pin copies  (max 640 px)
  media/derived/routes/*.json  simplified route lines + waypoints per trip
  media/manifest.json       what the page fetches

Pure standard library. Resizing uses `sips` (macOS); without it the page falls
back to the originals.

Usage:  python3 scripts/build_media.py [--force]
"""
from __future__ import annotations

import csv
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "media"
PHOTOS = MEDIA / "photos"
ROUTES = MEDIA / "routes"
DERIVED = MEDIA / "derived"
WEB_MAX, THUMB_MAX = 2000, 640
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
    """Return {date, lat, lon, alt, make, model, focal, fnumber, exposure, iso, orientation, w, h}."""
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
        "description": clean_description(ifd0.get(0x010E, "")),
    }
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


def clean_description(raw) -> str:
    """Turn an EXIF ImageDescription into caption text, or '' if it is camera noise.

    Cameras fill the tag with placeholders ("OLYMPUS DIGITAL CAMERA") or binary tuning
    blobs (Samsung); real captions written by photo tools often end in " - <place>",
    which the page already shows separately, so that suffix is dropped.
    """
    if not isinstance(raw, str):
        return ""
    text = " ".join(raw.split())
    if not text or text.lower() in PLACEHOLDER_DESCRIPTIONS or text.upper().startswith("DCIM"):
        return ""
    readable = sum(c.isalpha() or c.isspace() for c in text) / len(text)
    if readable < 0.7 or not any(c.isalpha() for c in text):
        return ""
    head, sep, tail = text.rpartition(" - ")
    if sep and head and tail and len(tail) <= 60 and len(tail.split()) <= 6:
        text = head.strip()
    return text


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


def parse_kmz(path: Path) -> dict:
    with zipfile.ZipFile(path) as z:
        kml_name = next(n for n in z.namelist() if n.lower().endswith(".kml"))
        kml = z.read(kml_name).decode("utf-8", "replace")
    doc_name = re.search(r"<Document>\s*<name>(.*?)</name>", kml, re.S)
    name = (doc_name.group(1).strip() if doc_name else path.stem)
    lines, waypoints, seen = [], [], set()
    for m in re.finditer(r"<Placemark>(.*?)</Placemark>", kml, re.S):
        body = m.group(1)
        nm = re.search(r"<name>(.*?)</name>", body, re.S)
        nm = (nm.group(1).strip() if nm else "")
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

def resize(src: Path, dst: Path, max_px: int) -> bool:
    if not shutil.which("sips"):
        return False
    if dst.exists() and not FORCE and dst.stat().st_mtime >= src.stat().st_mtime:
        return True
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["sips", "-Z", str(max_px), "-s", "format", "jpeg", "-s", "formatOptions", "82",
                        str(src), "--out", str(dst)], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"  ! sips failed for {src.name}: {r.stderr.strip()}", file=sys.stderr)
        return False
    return True


# --------------------------------------------------------------------------- main

def main():
    descriptions = {}
    csv_file = MEDIA / "exif.csv"
    if csv_file.exists():
        with csv_file.open(newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                name, desc = (row.get("Filename") or "").strip(), clean_description(row.get("Description") or "")
                if name and desc:
                    descriptions[name] = desc

    routes = [parse_kmz(p) for p in sorted(ROUTES.glob("*.kmz"))]
    print(f"routes: {len(routes)}")

    photos = []
    for p in sorted(PHOTOS.iterdir()):
        if p.name.startswith(".") or p.suffix.lower() not in (".jpg", ".jpeg"):
            continue
        e = read_exif(p)
        stem = p.stem
        web = DERIVED / "web" / f"{stem}.jpg"
        thumb = DERIVED / "thumb" / f"{stem}.jpg"
        have_web = resize(p, web, WEB_MAX)
        have_thumb = resize(p, thumb, THUMB_MAX)
        rel = lambda q: str(q.relative_to(ROOT)).replace("\\", "/")
        dt = None
        if e.get("date"):
            try:
                dt = datetime.strptime(e["date"], "%Y:%m:%d %H:%M:%S")
            except ValueError:
                pass
        if dt is None:
            dt = datetime.fromtimestamp(p.stat().st_mtime)
        photo = {
            "id": slugify(stem),
            "file": p.name,
            "src": rel(web) if have_web else rel(p),
            "thumb": rel(thumb) if have_thumb else (rel(web) if have_web else rel(p)),
            "w": e.get("w"), "h": e.get("h"),
            "iso": dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "date": dt.strftime("%-d %b %Y"),
            "year": dt.year,
            "lat": round(e["lat"], 6) if "lat" in e else None,
            "lon": round(e["lon"], 6) if "lon" in e else None,
            "alt": round(e["alt"]) if e.get("alt") else None,
            "exif": exif_line(e),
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
        out.write_text(json.dumps({"lines": r["lines"], "waypoints": waypoints}, separators=(",", ":")))
        years = sorted({ph["year"] for ph in photos if ph["trip"] == r["key"]})
        route_meta.append({
            "key": r["key"], "name": r["name"], "file": r["file"],
            "data": str(out.relative_to(ROOT)),
            "from": route_endpoint(r, True), "to": route_endpoint(r, False),
            "years": years, "points": sum(len(l["coords"]) for l in r["lines"]),
        })
        print(f"  route {r['name']}: {route_meta[-1]['from']} → {route_meta[-1]['to']}, {route_meta[-1]['points']} pts")

    manifest = {"generated": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "routes": route_meta, "photos": photos}
    (MEDIA / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    print(f"wrote media/manifest.json: {len(photos)} photos, {len(route_meta)} routes")


if __name__ == "__main__":
    main()

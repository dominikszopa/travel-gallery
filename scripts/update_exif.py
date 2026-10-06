#!/usr/bin/env python3
"""Update EXIF data of photos and videos in media/photos/ using metadata from media/exif.csv.

Updates GPS coordinates, location, and description fields. Fields that already
hold the correct values are left alone, and files with nothing to change are not rewritten.
Supports JPEG (via piexif) and MP4 / MOV (via mutagen).

Usage:
    python3 scripts/update_exif.py              # dry-run (default)
    python3 scripts/update_exif.py --write      # actually write changes
"""

import csv
import os
import struct
import sys

import piexif
from mutagen.mp4 import MP4
from PIL import Image

PHOTOS_DIR = os.path.join(os.path.dirname(__file__), "..", "media", "photos")
CSV_PATH = os.path.join(os.path.dirname(__file__), "..", "media", "exif.csv")


def decimal_to_dms(decimal):
    """Convert decimal degrees to (degrees, minutes, seconds) as rationals for EXIF."""
    decimal = abs(decimal)
    degrees = int(decimal)
    minutes_full = (decimal - degrees) * 60
    minutes = int(minutes_full)
    seconds = round((minutes_full - minutes) * 60 * 10000)
    return ((degrees, 1), (minutes, 1), (seconds, 10000))


def parse_gps(gps_string):
    """Parse 'lat, lon' string into floats."""
    parts = gps_string.split(",")
    if len(parts) != 2:
        return None, None
    try:
        lat = float(parts[0].strip())
        lon = float(parts[1].strip())
        return lat, lon
    except ValueError:
        return None, None


def dms_to_decimal(dms, ref):
    """Convert EXIF (degrees, minutes, seconds) rationals and a ref (N/S/E/W) to decimal degrees."""
    try:
        d, m, sec = (num / den for num, den in dms)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    value = d + m / 60 + sec / 3600
    return -value if ref in (b"S", b"W") else value


def gps_matches(gps_ifd, lat, lon):
    """Return True if the existing GPS IFD already holds lat/lon (within ~0.1 m)."""
    existing_lat = dms_to_decimal(
        gps_ifd.get(piexif.GPSIFD.GPSLatitude), gps_ifd.get(piexif.GPSIFD.GPSLatitudeRef)
    )
    existing_lon = dms_to_decimal(
        gps_ifd.get(piexif.GPSIFD.GPSLongitude), gps_ifd.get(piexif.GPSIFD.GPSLongitudeRef)
    )
    if existing_lat is None or existing_lon is None:
        return False
    return abs(existing_lat - lat) < 1e-6 and abs(existing_lon - lon) < 1e-6


def build_gps_ifd(lat, lon):
    """Build EXIF GPS IFD dict from lat/lon floats."""
    gps_ifd = {
        piexif.GPSIFD.GPSLatitudeRef: b"N" if lat >= 0 else b"S",
        piexif.GPSIFD.GPSLatitude: decimal_to_dms(lat),
        piexif.GPSIFD.GPSLongitudeRef: b"E" if lon >= 0 else b"W",
        piexif.GPSIFD.GPSLongitude: decimal_to_dms(lon),
    }
    return gps_ifd


def encode_user_comment(text):
    """Encode a string as EXIF UserComment with Unicode prefix."""
    return b"UNICODE\x00" + text.encode("utf-16-le")


def update_photo(filepath, lat, lon, location, description, dry_run=True):
    """Update EXIF data for a single photo."""
    try:
        exif_dict = piexif.load(filepath)
    except Exception:
        exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}

    changes = []

    if lat is not None and lon is not None and not gps_matches(exif_dict.get("GPS") or {}, lat, lon):
        exif_dict["GPS"] = build_gps_ifd(lat, lon)
        changes.append(f"GPS: {lat}, {lon}")

    # Combine description and location into ImageDescription
    desc_parts = []
    if description:
        desc_parts.append(description)
    if location:
        desc_parts.append(location)

    if desc_parts:
        full_desc = " - ".join(desc_parts)
        desc_bytes = full_desc.encode("utf-8")
        # Also write UserComment in Exif IFD for broader compatibility
        comment_bytes = encode_user_comment(full_desc)

        if (
            exif_dict["0th"].get(piexif.ImageIFD.ImageDescription) != desc_bytes
            or exif_dict["Exif"].get(piexif.ExifIFD.UserComment) != comment_bytes
        ):
            exif_dict["0th"][piexif.ImageIFD.ImageDescription] = desc_bytes
            exif_dict["Exif"][piexif.ExifIFD.UserComment] = comment_bytes
            changes.append(f"Description: {full_desc[:60]}...")

    if not changes:
        return False

    label = "[DRY RUN] " if dry_run else ""
    print(f"  {label}{os.path.basename(filepath)}")
    for c in changes:
        print(f"    {c}")

    if not dry_run:
        exif_bytes = piexif.dump(exif_dict)
        piexif.insert(exif_bytes, filepath)

    return True


def update_mp4(filepath, lat, lon, location, description, dry_run=True):
    """Update metadata for a single MP4 / MOV file (©xyz, ©des, ©cmt; scripts/build_media.py reads them)."""
    changes = []

    mp4 = MP4(filepath)

    if lat is not None and lon is not None:
        # ISO 6709 format: +DD.DDDD+DDD.DDDD/
        lat_sign = "+" if lat >= 0 else ""
        lon_sign = "+" if lon >= 0 else ""
        iso6709 = f"{lat_sign}{lat:.6f}{lon_sign}{lon:.6f}/"
        if mp4.get("\xa9xyz") != [iso6709]:
            mp4["\xa9xyz"] = [iso6709]
            changes.append(f"GPS: {lat}, {lon}")

    desc_parts = []
    if description:
        desc_parts.append(description)
    if location:
        desc_parts.append(location)

    if desc_parts:
        full_desc = " - ".join(desc_parts)
        if mp4.get("\xa9des") != [full_desc] or mp4.get("\xa9cmt") != [full_desc]:
            mp4["\xa9des"] = [full_desc]
            mp4["\xa9cmt"] = [full_desc]
            changes.append(f"Description: {full_desc[:60]}...")

    if not changes:
        return False

    label = "[DRY RUN] " if dry_run else ""
    print(f"  {label}{os.path.basename(filepath)}")
    for c in changes:
        print(f"    {c}")

    if not dry_run:
        mp4.save()

    return True


def main():
    dry_run = "--write" not in sys.argv

    if dry_run:
        print("DRY RUN - no files will be modified. Use --write to apply changes.\n")
    else:
        print("WRITING EXIF data to photos.\n")

    if not os.path.isfile(CSV_PATH):
        print(f"Error: CSV not found at {CSV_PATH}")
        sys.exit(1)

    updated = 0
    unchanged = 0
    skipped = 0
    not_found = 0

    with open(CSV_PATH, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            filename = (row.get("Filename") or "").strip()
            if not filename:
                skipped += 1
                continue

            filepath = os.path.join(PHOTOS_DIR, filename)
            if not os.path.isfile(filepath):
                print(f"  NOT FOUND: {filename}")
                not_found += 1
                continue

            gps = (row.get("GPS Coordinates") or "").strip()
            location = (row.get("Location") or "").strip()
            description = (row.get("Description") or "").strip()

            lat, lon = parse_gps(gps) if gps else (None, None)

            if not lat and not location and not description:
                skipped += 1
                continue

            ext = os.path.splitext(filename)[1].lower()
            update = update_mp4 if ext in (".mp4", ".mov") else update_photo
            if update(filepath, lat, lon, location, description, dry_run):
                updated += 1
            else:
                unchanged += 1

    print(
        f"\nDone. Updated: {updated}, Already correct: {unchanged}, "
        f"Skipped: {skipped}, Not found: {not_found}"
    )


if __name__ == "__main__":
    main()

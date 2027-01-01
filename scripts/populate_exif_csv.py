#!/usr/bin/env python3
"""Pre-populate media/exif.csv from the metadata already in the photos and videos in media/photos/.

Fills Date Taken, Location, GPS Coordinates, Description and Camera Model, reading the
files with the same code scripts/build_media.py uses. Values already in the CSV are never
overwritten: existing rows only get their empty cells filled, files without a row get a new
one, and rows for files that are not in media/photos/ are left alone.

A file without a description gets an empty Description cell. update_exif.py writes the bare
location into the description tag of such files, so a description that is only a place name
(the file's own, its row's Location, or any other Location in the CSV) counts as none.

Usage:
    python3 scripts/populate_exif_csv.py            # dry-run (default)
    python3 scripts/populate_exif_csv.py --write    # actually write media/exif.csv
"""

import csv
import re
import sys

from build_media import IMAGE_EXT, MEDIA, PHOTOS, VIDEO_EXT, camera_name, read_exif, read_video_meta

CSV_PATH = MEDIA / "exif.csv"
COLUMNS = ["Filename", "RAW filename", "Date Taken", "Location", "GPS Coordinates", "Description",
           "Camera Model", "Tags", "Was Edited", "Hidden"]


def file_fields(path):
    """Return the CSV fields this file's own metadata can supply."""
    if path.suffix.lower() in VIDEO_EXT:
        e = read_video_meta(path)
        date = e["dt"].strftime("%Y-%m-%d") if e.get("dt") else ""
    else:
        e = read_exif(path)
        m = re.match(r"(\d{4}):(\d{2}):(\d{2})", e.get("date") or "")
        date = "-".join(m.groups()) if m else ""
    gps = f"{e['lat']:.6f}, {e['lon']:.6f}" if "lat" in e else ""
    return {
        "Date Taken": date,
        "Location": e.get("place", ""),
        "GPS Coordinates": gps,
        "Description": e.get("description", ""),
        "Camera Model": camera_name(str(e.get("make", "")), str(e.get("model", ""))),
    }


def drop_place_description(fields, row, known_places):
    """Blank a Description that is only a place name, keeping it as the Location if there is none."""
    desc = fields["Description"]
    places = {place_key(fields["Location"]), place_key((row or {}).get("Location"))} | known_places
    if desc and place_key(desc) in places:
        fields["Description"] = ""
        fields["Location"] = fields["Location"] or desc


def place_key(text):
    return " ".join((text or "").split()).casefold()


def main():
    dry_run = "--write" not in sys.argv
    if dry_run:
        print("DRY RUN - exif.csv will not be modified. Use --write to apply changes.\n")

    rows, columns = [], list(COLUMNS)
    if CSV_PATH.exists():
        with CSV_PATH.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            columns += [c for c in reader.fieldnames or [] if c not in columns]
            rows = list(reader)
    by_name = {(r.get("Filename") or "").strip(): r for r in rows if (r.get("Filename") or "").strip()}

    known_places = {place_key(r.get("Location")) for r in rows} - {""}

    added = filled = unchanged = 0
    for path in sorted(PHOTOS.iterdir()):
        if path.name.startswith(".") or path.suffix.lower() not in IMAGE_EXT + VIDEO_EXT:
            continue
        fields = file_fields(path)
        row = by_name.get(path.name)
        drop_place_description(fields, row, known_places)
        if row is None:
            rows.append({"Filename": path.name, **fields})
            added += 1
            print(f"  NEW    {path.name}")
            for k, v in fields.items():
                if v:
                    print(f"    {k}: {v}")
            continue
        changes = {k: v for k, v in fields.items() if v and not (row.get(k) or "").strip()}
        if not changes:
            unchanged += 1
            continue
        row.update(changes)
        filled += 1
        print(f"  FILL   {path.name}")
        for k, v in changes.items():
            print(f"    {k}: {v}")

    if not dry_run and (added or filled):
        with CSV_PATH.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

    print(f"\nDone. Added: {added}, Filled: {filled}, Unchanged: {unchanged}")


if __name__ == "__main__":
    main()

"""scripts/populate_exif_csv.py: what ends up in the Description column."""

import csv
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import populate_exif_csv  # noqa: E402


@pytest.fixture
def populate(tmp_path, monkeypatch):
    """Run the script on photos {name: ImageDescription or None} and CSV rows; return rows by file name."""
    def run(photos, rows=()):
        for name, description in photos.items():
            exif = Image.Exif()
            if description:
                exif[0x010E] = description
            Image.new("RGB", (8, 8)).save(tmp_path / name, exif=exif)
        path = tmp_path / "exif.csv"
        if rows:
            with path.open("w", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["Filename", "Location", "Description"])
                w.writerows(rows)
        monkeypatch.setattr(populate_exif_csv, "PHOTOS", tmp_path)
        monkeypatch.setattr(populate_exif_csv, "CSV_PATH", path)
        monkeypatch.setattr(sys, "argv", ["populate_exif_csv.py", "--write"])
        populate_exif_csv.main()
        with path.open(newline="") as fh:
            return {r["Filename"]: r for r in csv.DictReader(fh)}
    return run


def test_description_is_copied_or_left_blank(populate):
    rows = populate({"with.jpg": "Sunset walk - Melkbosstrand", "without.jpg": None})
    assert (rows["with.jpg"]["Description"], rows["with.jpg"]["Location"]) == ("Sunset walk", "Melkbosstrand")
    assert rows["without.jpg"]["Description"] == ""


def test_place_repeated_as_description_is_blank(populate):
    row = populate({"a.jpg": "Etosha - Etosha"})["a.jpg"]
    assert (row["Description"], row["Location"]) == ("", "Etosha")


def test_bare_location_does_not_refill_a_blank_description(populate):
    row = populate({"a.jpg": "Dar es Salaam"}, [["a.jpg", "Dar es Salaam ", ""]])["a.jpg"]
    assert row["Description"] == ""


def test_bare_location_known_from_another_row(populate):
    row = populate({"new.jpg": "Dar es Salaam"}, [["a.jpg", "Dar es Salaam", "Fishermen"]])["new.jpg"]
    assert (row["Description"], row["Location"]) == ("", "Dar es Salaam")


def test_typed_description_is_kept(populate):
    row = populate({"a.jpg": "Etosha - Etosha"}, [["a.jpg", "Etosha", "Etosha"]])["a.jpg"]
    assert row["Description"] == "Etosha"

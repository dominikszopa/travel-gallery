"""What scripts/build_media.py makes of the test media (see ITEMS in conftest.py)."""
import subprocess

from conftest import FILES, HIDDEN


def item(manifest, file):
    return next(p for p in manifest["photos"] if p["file"] == file)


def test_items_are_in_date_order_without_hidden_files(manifest):
    listed = [p["file"] for p in manifest["photos"]]
    assert HIDDEN not in listed
    assert listed == FILES[::-1]  # the manifest is oldest first


def test_every_referenced_file_exists(site, manifest):
    paths = [p[k] for p in manifest["photos"] for k in ("src", "thumb", "poster") if k in p]
    paths += [r["data"] for r in manifest["routes"]]
    assert all(paths)
    assert [p for p in paths if not (site / p).is_file()] == []


def test_caption_precedence(manifest):
    assert item(manifest, "first.jpg")["caption"] == "Caption from the CSV"
    assert item(manifest, "exifcaption.jpg")["caption"] == "Caption from EXIF"


def test_gps_is_read_from_photos_and_videos(manifest):
    for file, lat, lon in (("first.jpg", 43.12, 131.88), ("clip.mp4", 52.0, 113.0)):
        got = item(manifest, file)
        assert abs(got["lat"] - lat) < 0.001 and abs(got["lon"] - lon) < 0.001
    assert item(manifest, "nogps.jpg")["lat"] is None


def test_only_videos_browsers_cannot_play_are_transcoded(site, manifest):
    assert item(manifest, "clip.mp4")["src"] == "media/photos/clip.mp4"
    mov = item(manifest, "phone.mov")
    assert mov["src"] == "media/derived/web/phone.mp4"
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=codec_name",
                            "-of", "csv=p=0", str(site / mov["src"])], capture_output=True, text=True, check=True)
    assert probe.stdout.strip() == "h264"

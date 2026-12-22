"""The globe, the gallery and the switch between them."""
import re

import pytest
from playwright.sync_api import expect

from conftest import FILES, ITEMS
from gallery import Gallery

TWO = re.compile("^2$")


def test_loads_globe_with_a_pin_for_every_located_item(page):
    g = Gallery(page)
    expect(g.pins).to_have_count(sum(1 for i in ITEMS if i[2]))
    expect(page.locator(".om-pin-play")).to_have_count(1)
    expect(page.locator("canvas.maplibregl-canvas")).to_be_visible()
    expect(page.get_by_text("Vladivostok → Birobidzhan")).to_be_visible()
    g.expect_closed()


def test_tabs_switch_between_globe_and_gallery(page):
    g = Gallery(page)
    panel = page.locator("div:has(> div > div > figure)")
    expect(panel).to_have_css("opacity", "0")
    g.tab("Gallery")
    expect(panel).to_have_css("opacity", "1")
    g.tab("Globe")
    expect(panel).to_have_css("opacity", "0")
    expect(panel).to_have_css("pointer-events", "none")


@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_gallery_tiles_are_newest_first_and_do_not_overlap(open_gallery, size):
    page = open_gallery(phone=size == "phone")
    g = Gallery(page)
    g.tab("Gallery")
    for i, (_, _, _, caption) in enumerate(ITEMS):
        expect(g.tiles.nth(i)).to_contain_text(caption or "Caption from EXIF")
    page.wait_for_function(
        "[...document.querySelectorAll('figure')].every(f => getComputedStyle(f).position === 'absolute')")
    boxes = [g.tiles.nth(i).bounding_box() for i in range(len(ITEMS))]
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            beside = a["x"] + a["width"] <= b["x"] + 1 or b["x"] + b["width"] <= a["x"] + 1
            above = a["y"] + a["height"] <= b["y"] + 1 or b["y"] + b["height"] <= a["y"] + 1
            assert beside or above


def test_video_tiles_show_their_length(page):
    for file in ("clip.mp4", "phone.mov"):
        expect(Gallery(page).tiles.nth(FILES.index(file))).to_contain_text("0:20")


def test_pin_opens_its_item(page):
    g = Gallery(page)
    page.locator(".om-pin:has(.om-pin-play)").click()
    g.expect_open("clip.mp4")


def test_stacked_pins_are_counted_then_fan_out_when_zoomed_in(page):
    g = Gallery(page)
    expect(page.locator(".om-pin-count", has_text=TWO)).to_have_count(1)
    g.open_tile("stack1.jpg")
    g.locate.click()
    expect(page.locator(".om-origin.on")).to_have_count(2)
    expect(page.locator(".om-pin-count", has_text=TWO)).to_have_count(0)


def test_show_on_map_leaves_the_viewer_and_zooms_in_on_the_pin(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    g.locate.click()
    g.expect_closed()
    # pins grow with the map's zoom (over 60 px at zoom 6), and this one ends up in the middle
    page.wait_for_function(
        """() => { const r = document.querySelector('.om-pin').getBoundingClientRect();
                   return r.width > 60 && Math.abs(r.left + r.width / 2 - innerWidth / 2) < 5
                     && r.top > 0 && r.bottom < innerHeight; }""")


def test_show_on_map_is_hidden_without_a_location(page):
    g = Gallery(page)
    g.open_tile("nogps.jpg")
    expect(g.locate).to_have_css("opacity", "0")
    expect(g.locate).to_have_css("pointer-events", "none")

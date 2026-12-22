"""Opening, moving through, zooming and leaving photos in the full-screen viewer."""
import pytest
from playwright.sync_api import expect

from gallery import Gallery

MIDDLE = (195, 400)  # of the phone screen


def test_arrow_keys_move_and_stop_at_both_ends(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    page.keyboard.press("ArrowLeft")
    g.expect_open("first.jpg")
    page.keyboard.press("ArrowRight")
    g.expect_open("clip.mp4")
    page.keyboard.press("ArrowLeft")
    g.expect_open("first.jpg")
    page.keyboard.press("Escape")
    g.expect_closed()

    g.open_tile("last.jpg")
    page.keyboard.press("ArrowRight")
    g.expect_open("last.jpg")


@pytest.mark.parametrize("how", ["button", "escape"])
def test_viewer_closes_and_leaves_full_screen(page, how):
    g = Gallery(page)
    g.open_tile("first.jpg")
    page.wait_for_function("() => !!document.fullscreenElement")
    if how == "button":
        g.close_button.click()
    else:
        page.keyboard.press("Escape")
    g.expect_closed()
    page.wait_for_function("() => !document.fullscreenElement")


def test_caption_appears_by_itself_and_a_click_toggles_it(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    g.expect_info(False)
    g.expect_info(True, timeout=6000)  # fades in after 3 s
    expect(g.info).to_contain_text("Caption from the CSV")
    g.image("first.jpg").click()
    g.expect_info(False)
    g.image("first.jpg").click()
    g.expect_info(True)


def test_double_click_zooms_in_and_back_out(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    g.image("first.jpg").dblclick()
    g.expect_zoom("first.jpg", 2.49, 2.51)
    page.wait_for_timeout(400)  # past the double-tap window
    page.mouse.dblclick(640, 360)
    g.expect_zoom("first.jpg", 1, 1)


def test_wheel_zooms_within_limits_and_moving_on_resets_it(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    page.mouse.move(640, 360)
    page.mouse.wheel(0, -300)
    g.expect_zoom("first.jpg", 1.5, 2.2)
    page.mouse.wheel(0, -5000)
    g.expect_zoom("first.jpg", 4.99, 5.01)
    page.keyboard.press("ArrowRight")
    g.expect_open("clip.mp4")
    page.keyboard.press("ArrowLeft")
    g.expect_open("first.jpg")
    g.expect_zoom("first.jpg", 1, 1)


@pytest.mark.only_browser("chromium")  # real touch input goes through Chrome's own protocol
def test_swipe_moves_between_items(phone):
    g = Gallery(phone)
    g.open_tile("exifcaption.jpg")
    g.swipe(MIDDLE, dx=-170)
    g.expect_open("stack1.jpg")
    g.swipe(MIDDLE, dx=170)
    g.expect_open("exifcaption.jpg")


@pytest.mark.only_browser("chromium")  # real touch input goes through Chrome's own protocol
def test_short_swipe_springs_back(phone):
    g = Gallery(phone)
    g.open_tile("exifcaption.jpg")
    g.swipe(MIDDLE, dx=-50)
    g.expect_open("exifcaption.jpg")


@pytest.mark.only_browser("chromium")  # real touch input goes through Chrome's own protocol
@pytest.mark.parametrize("dy", [200, -200])
def test_vertical_swipe_closes(phone, dy):
    g = Gallery(phone)
    g.open_tile("exifcaption.jpg")
    g.swipe(MIDDLE, dy=dy)
    g.expect_closed()


@pytest.mark.only_browser("chromium")  # real touch input goes through Chrome's own protocol
def test_pinch_zooms_and_a_drag_then_pans_instead_of_swiping(phone):
    g = Gallery(phone)
    g.open_tile("exifcaption.jpg")
    x, y = MIDDLE
    g.touch(((x - 40, y), (x - 120, y)), ((x + 40, y), (x + 120, y)))
    g.expect_zoom("exifcaption.jpg", 2.9, 3.1)
    phone.wait_for_timeout(400)
    before = g.image("exifcaption.jpg").bounding_box()["x"]
    g.swipe(MIDDLE, dx=-170)
    phone.wait_for_timeout(400)
    assert g.image("exifcaption.jpg").bounding_box()["x"] < before - 100
    g.expect_counter("exifcaption.jpg")

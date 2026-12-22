"""Videos really play (the clock moves, frames decode), seek, and stop when they should."""
import pytest
from playwright.sync_api import expect

from gallery import Gallery


@pytest.mark.parametrize("file", ["clip.mp4", "phone.mov"])
def test_video_plays_with_sound_as_soon_as_it_is_opened(page, file):
    g = Gallery(page)
    g.open_tile(file)
    g.expect_playing(g.video(file))
    assert g.video(file).evaluate("v => !v.muted && v.volume > 0 && v.controls")


def test_video_plays_when_reached_with_the_keyboard_and_pauses_when_left(page):
    g = Gallery(page)
    g.open_tile("first.jpg")
    page.keyboard.press("ArrowRight")
    g.expect_open("clip.mp4")
    g.expect_playing(g.video("clip.mp4"))
    page.keyboard.press("ArrowRight")
    g.expect_open("nogps.jpg")
    g.expect_paused(g.video("clip.mp4"))


@pytest.mark.parametrize("how", ["close", "map"])
def test_video_stops_when_the_viewer_is_left(page, how):
    g = Gallery(page)
    g.open_tile("clip.mp4")
    g.expect_playing(g.video("clip.mp4"))
    if how == "close":
        g.close_button.click()
    else:
        g.locate.click()
    g.expect_closed()
    g.expect_paused(g.video("clip.mp4"))


@pytest.mark.only_browser("chromium")  # clicks where Chrome draws its play button
def test_video_can_be_paused_and_seeked(page):
    g = Gallery(page)
    g.open_tile("clip.mp4")
    v = g.video("clip.mp4")
    g.expect_playing(v)
    g.click_play_button(v)
    g.expect_paused(v)
    v.evaluate("v => { v.currentTime = 15; }")
    page.wait_for_function("v => !v.seeking && Math.abs(v.currentTime - 15) < 0.2 && v.readyState >= 2",
                           arg=v.element_handle())
    g.click_play_button(v)
    g.expect_playing(v)
    assert v.evaluate("v => v.currentTime") > 15
    # clicking the player must not take the keyboard away from the page
    page.keyboard.press("ArrowRight")
    g.expect_open("nogps.jpg")


def test_clicking_the_picture_pauses_and_resumes(page):
    g = Gallery(page)
    g.open_tile("clip.mp4")
    v = g.video("clip.mp4")
    g.expect_playing(v)
    v.click()
    g.expect_paused(v)
    v.click()
    g.expect_playing(v)


def test_tapping_the_picture_leaves_playback_to_the_player(phone):
    g = Gallery(phone)
    g.open_tile("phone.mov")
    v = g.video("phone.mov")
    g.expect_playing(v)
    v.tap()  # a tap only brings up the controls
    phone.wait_for_timeout(500)
    g.expect_playing(v)


def test_server_answers_range_requests(page, site_url):
    r = page.request.get(site_url + "media/photos/clip.mp4", headers={"Range": "bytes=100-199"})
    assert r.status == 206
    assert len(r.body()) == 100
    assert r.headers["content-range"].startswith("bytes 100-199/")


def test_gallery_previews_play_muted_and_only_on_screen(page):
    g = Gallery(page)
    near, far = g.preview("clip.mp4"), g.preview("phone.mov")
    page.wait_for_timeout(500)
    assert near.get_attribute("src") is None  # nothing streams behind the globe
    g.tab("Gallery")
    g.expect_playing(near)
    assert near.evaluate("v => v.muted")
    expect(near).to_have_css("opacity", "1")
    assert far.get_attribute("src") is None

    far.scroll_into_view_if_needed()
    g.expect_playing(far)
    g.expect_paused(near)

    g.tab("Globe")
    g.expect_paused(far)


def test_gallery_previews_pause_behind_the_viewer(page):
    g = Gallery(page)
    g.tab("Gallery")
    g.expect_playing(g.preview("clip.mp4"))
    g.open_tile("first.jpg")
    g.expect_paused(g.preview("clip.mp4"))
    g.close_button.click()
    g.expect_playing(g.preview("clip.mp4"))


@pytest.mark.only_browser("chromium")  # real touch input goes through Chrome's own protocol
def test_swipe_across_a_video_moves_on_but_its_control_strip_does_not(phone):
    g = Gallery(phone)
    g.open_tile("phone.mov")
    v = g.video("phone.mov")
    g.expect_playing(v)
    box = v.bounding_box()
    x, bottom = box["x"] + box["width"] / 2, box["y"] + box["height"]
    g.swipe((x, bottom - 20), dx=-150)
    phone.wait_for_timeout(500)
    g.expect_open("phone.mov")
    g.swipe((x, box["y"] + box["height"] / 2), dx=-150)
    g.expect_open("last.jpg")
    g.expect_paused(v)

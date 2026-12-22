"""What a visitor does and sees on the page, so the tests read as behaviour rather than selectors."""
from playwright.sync_api import expect

from conftest import FILES, ITEMS


class Gallery:
    def __init__(self, page):
        self.page = page
        self.locate = page.get_by_label("Show on map")
        self.viewer = page.locator("div:has(> button[aria-label='Show on map'])")
        self.close_button = page.get_by_role("button", name="✕")
        self.tiles = page.locator("figure")
        self.pins = page.locator(".om-pin")
        self.info = self.viewer.locator("> div", has_text="tap to dismiss")

    # ---- moving around
    def tab(self, name):
        self.page.get_by_role("button", name=name, exact=True).click()

    def open_tile(self, file):
        self.tab("Gallery")
        self.tiles.nth(FILES.index(file)).locator("> div").first.click()
        self.expect_open(file)

    # ---- what is showing
    def expect_counter(self, file):
        text = f"{FILES.index(file) + 1:02d} / {len(ITEMS):02d}"
        expect(self.viewer.get_by_text(text, exact=True)).to_be_visible()

    def expect_open(self, file):
        expect(self.viewer).to_have_css("opacity", "1")
        self.expect_counter(file)
        # and it is really the one on screen, once the slide has finished
        self.page.wait_for_function(
            """i => { const r = document.querySelector(`[data-img][data-idx="${i}"], [data-video][data-idx="${i}"]`)
                        .getBoundingClientRect();
                      return r.width > 50 && Math.abs(r.left + r.width / 2 - innerWidth / 2) < 2; }""",
            arg=FILES.index(file))

    def expect_closed(self):
        expect(self.viewer).to_have_css("opacity", "0")
        expect(self.viewer).to_have_css("pointer-events", "none")

    def expect_info(self, shown, timeout=5000):
        expect(self.info).to_have_css("opacity", "1" if shown else "0", timeout=timeout)

    def image(self, file):
        return self.page.locator(f"[data-img][data-idx='{FILES.index(file)}']")

    def video(self, file):
        return self.page.locator(f"[data-video][data-idx='{FILES.index(file)}']")

    def preview(self, file):
        return self.page.locator(f"[data-tile-video][data-idx='{FILES.index(file)}']")

    def expect_zoom(self, file, low, high):
        """The open photo settles at a scale between low and high."""
        for _ in range(50):
            scale = self.image(file).evaluate("e => new DOMMatrix(getComputedStyle(e).transform).a")
            if low <= scale <= high:
                return
            self.page.wait_for_timeout(100)
        raise AssertionError(f"{file} is at zoom {scale}, expected {low} to {high}")

    # ---- video
    def expect_playing(self, video):
        """Playing means the clock moves and frames are decoded, not just that play() was called."""
        h = video.element_handle()
        self.page.wait_for_function(
            "v => !v.paused && v.readyState >= 2 && v.videoWidth > 0 && v.currentTime > 0", arg=h)
        t = h.evaluate("v => v.currentTime")
        self.page.wait_for_function("([v, t]) => v.currentTime > t + 0.4", arg=[h, t])

    def expect_paused(self, video):
        h = video.element_handle()
        self.page.wait_for_function("v => v.paused", arg=h)
        assert not h.evaluate("v => v.ended"), "the clip ran to its end instead of being paused"
        t = h.evaluate("v => v.currentTime")
        self.page.wait_for_timeout(400)
        assert h.evaluate("v => v.currentTime") == t

    def click_play_button(self, video):
        """Chrome's play/pause button, bottom left of the player. It is not in the DOM, hence the position."""
        box = video.bounding_box()
        self.page.mouse.click(box["x"] + 24, box["y"] + box["height"] - 48)

    # ---- fingers: real touch input through Chrome, as Playwright itself only offers single taps
    def touch(self, *fingers, steps=8):
        """Each finger is ((x0, y0), (x1, y1)); they go down, move and lift together."""
        cdp = self.page.context.new_cdp_session(self.page)

        def at(t):
            return [{"x": a[0] + (b[0] - a[0]) * t, "y": a[1] + (b[1] - a[1]) * t, "id": n}
                    for n, (a, b) in enumerate(fingers)]
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": at(0)})
        for s in range(1, steps + 1):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": at(s / steps)})
            self.page.wait_for_timeout(16)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        cdp.detach()

    def swipe(self, start, dx=0, dy=0):
        self.touch((start, (start[0] + dx, start[1] + dy)))

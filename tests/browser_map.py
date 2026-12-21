"""Drives the REAL map page (``app/map_web``: index.html + map.js + the bundled MapLibre and geodata) in headless
Chromium, with real mouse / touch input, using the state the REAL ``ThreatMap`` builds. Nothing of MapLibre is stubbed.

Needs ``pip install playwright`` and a Chromium (``playwright install chromium``). Without them every test that uses
this module is SKIPPED, never silently passed. WebGL comes from SwiftShader (software), so timings say nothing about a
phone; the camera maths and the gestures are what these tests check.
"""
from __future__ import annotations

import json
from typing import Optional

import pytest

from app.ui.components.web_map import PAGE_PATH, ThreatMap

try:  # pragma: no cover - environment dependent
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None
    PlaywrightError = Exception

ARGS = ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
        "--allow-file-access-from-files"]


def launch():
    """(playwright, browser) or a pytest skip when no browser can be started here."""
    if sync_playwright is None:
        pytest.skip("playwright is not installed")
    pw = sync_playwright().start()
    try:
        return pw, pw.chromium.launch(args=ARGS)
    except PlaywrightError as exc:  # pragma: no cover
        pw.stop()
        pytest.skip(f"no Chromium available: {str(exc).splitlines()[0]}")


class MapPage:
    def __init__(self, browser, width: int, height: int) -> None:
        self.context = browser.new_context(viewport={"width": width, "height": height}, has_touch=True)
        self.page = self.context.new_page()
        self.size = (width, height)
        self.messages: list[dict] = []
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.on("console", self._console)
        self.page.goto(PAGE_PATH.as_uri())
        self._cdp = self.context.new_cdp_session(self.page)

    def _console(self, message) -> None:
        text = message.text
        if text.startswith("AAMAP:"):
            self.messages.append(json.loads(text[6:]))

    def close(self) -> None:
        self.context.close()

    # --- state -------------------------------------------------------------

    def apply(self, threat_map: ThreatMap) -> None:
        """Send exactly what ThreatMap would send, then wait until the camera is at rest."""
        self.page.evaluate("s => window.AirMap.apply(s)", threat_map.state())
        self.page.wait_for_function("window.AirMap.loaded === true", timeout=30000)
        self.settle()

    def settle(self) -> None:
        self.page.wait_for_function("!AirMap.map.isMoving()", timeout=10000)
        self.page.wait_for_timeout(150)

    def camera(self) -> dict:
        return self.page.evaluate("""(() => { const m = AirMap.map, c = m.getCenter();
            return { zoom: m.getZoom(), minZoom: m.getMinZoom(), lng: c.lng, lat: c.lat }; })()""")

    # --- real geometry (independent of map.js: read straight from the bundled geodata) ---------------------

    def unit_box(self, kind: str, ids: list[str]) -> list[float]:
        """[west, south, east, north] of the named oblasts / districts, from MAP_BASE."""
        return self.page.evaluate("""([kind, ids]) => {
            const B = window.MAP_BASE, set = new Set(ids);
            const feats = kind === 'district' ? B.districts.features.filter(f => set.has(f.properties.k))
                                              : B.regions.features.filter(f => set.has(f.properties.r));
            let w = 180, s = 90, e = -180, n = -90;
            const walk = c => typeof c[0] === 'number' ? (w = Math.min(w, c[0]), e = Math.max(e, c[0]),
                                                           s = Math.min(s, c[1]), n = Math.max(n, c[1])) : c.forEach(walk);
            feats.forEach(f => walk(f.geometry.coordinates));
            return [w, s, e, n]; }""", [kind, ids])

    def screen_box(self, box: list[float]) -> dict:
        """Where that lon/lat box is on screen (px), plus the canvas and the control column."""
        return self.page.evaluate("""(box) => {
            const m = AirMap.map, a = m.project([box[0], box[3]]), b = m.project([box[2], box[1]]);
            const r = document.getElementById('controls').getBoundingClientRect();
            return { left: a.x, top: a.y, right: b.x, bottom: b.y, width: innerWidth, height: innerHeight, controlsLeft: r.left }; }""", box)

    # --- input -------------------------------------------------------------

    def click(self, element_id: str) -> None:
        self.page.click(f"#{element_id}")
        self.settle()

    def drag(self, dx: float, dy: float) -> None:
        """A one-finger swipe in the middle of the map (touch events, as on the phone)."""
        w, h = self.size
        x, y = w / 2, h / 2
        self._touch("touchStart", [(x, y)])
        steps = 8
        for i in range(1, steps + 1):
            self._touch("touchMove", [(x + dx * i / steps, y + dy * i / steps)])
        self._touch("touchEnd", [])
        self.settle()

    def pinch(self, start_gap: float, end_gap: float) -> None:
        """A two-finger pinch around the middle of the map: fingers go from start_gap to end_gap px apart."""
        w, h = self.size
        cx, cy = w / 2, h / 2
        self._touch("touchStart", [(cx - start_gap / 2, cy), (cx + start_gap / 2, cy)])
        steps = 10
        for i in range(1, steps + 1):
            gap = start_gap + (end_gap - start_gap) * i / steps
            self._touch("touchMove", [(cx - gap / 2, cy), (cx + gap / 2, cy)])
        self._touch("touchEnd", [])
        self.settle()

    def _touch(self, kind: str, points: list[tuple[float, float]]) -> None:
        self._cdp.send("Input.dispatchTouchEvent", {
            "type": kind, "touchPoints": [{"x": x, "y": y, "id": i + 1} for i, (x, y) in enumerate(points)]})
        self.page.wait_for_timeout(30)

    def toast(self) -> Optional[str]:
        return self.page.evaluate("(() => { const t = document.getElementById('toast'); return t.hidden ? null : t.textContent; })()")

    def visible(self, element_id: str) -> bool:
        return self.page.is_visible(f"#{element_id}")

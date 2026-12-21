"""REAL MapLibre in headless Chromium: regional fill colour, priority RED > ORANGE > YELLOW, in all three map styles.

Skipped when Playwright/Chromium is unavailable. Tile requests are stubbed, so this is offline and isolated; it checks
the GEOMETRY and fills the page really draws (queryRenderedFeatures + pixels), not just the state dict.
"""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from app.ui.components.web_map import ThreatMap  # noqa: E402

PAGE = Path(__file__).resolve().parents[1] / "app" / "map_web" / "index.html"
K, CH, LV, ZH, KC = "Київська область", "Чернігівська область", "Львівська область", "Житомирська область", "м. Київ"
BORYSPIL = K + "|Бориспільський район"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
BBOX = [[29.6, 49.9], [32.0, 51.1]]


@pytest.fixture(scope="module")
def page():
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist",
                                              "--no-sandbox", "--allow-file-access-from-files"])
        except Exception as exc:  # noqa: BLE001
            pytest.skip(f"no Chromium: {exc}")
        pg = browser.new_page(viewport={"width": 900, "height": 700})
        pg.route("**/tiles.maps.eox.at/**", lambda r: r.fulfill(status=200, content_type="image/png", body=PNG))
        pg.goto(PAGE.as_uri())
        pg.wait_for_function("window.AirMap !== undefined")
        yield pg
        browser.close()


def _base():
    tm = ThreatMap(fullscreen=True)
    tm.set_overview(True)
    return tm.state()


def _draw(page, areas, orange, mode="map"):
    s = deepcopy(_base()); s.update(areas=areas, orange=[{"k": k, "strong": False} for k in orange], mode=mode)
    page.evaluate("s => window.AirMap.apply(s)", s)
    page.wait_for_function("window.AirMap.loaded === true", timeout=60000)
    page.evaluate("s => window.AirMap.apply(s)", s)
    page.evaluate("b => window.AirMap.map.fitBounds(b, {duration: 0, padding: 10})", BBOX)
    page.wait_for_timeout(700)
    return page.evaluate("""() => { const m = window.AirMap.map, q = id =>
        [...new Set(m.queryRenderedFeatures({layers: [id]}).map(f => f.properties.k || f.properties.r))].sort();
      return {area: q('area'), orange: q('orange'),
              colors: m.getPaintProperty('area', 'fill-color')}; }""")


SCENARIOS = {
    "one yellow":                  ({ZH: "yellow"}, [], [ZH], []),
    "separate orange":             ({}, [BORYSPIL], [], [BORYSPIL]),
    "one red":                     ({CH: "red"}, [], [CH], []),
    "yellow and orange neighbours": ({ZH: "yellow"}, [BORYSPIL], [ZH], [BORYSPIL]),
    "orange inside yellow oblast": ({K: "yellow"}, [BORYSPIL], [K], [BORYSPIL]),
    "red beats orange":            ({K: "red"}, [BORYSPIL], [K], []),
    "city orange inside red oblast": ({K: "red"}, [KC + "|" + KC], [K], [KC + "|" + KC]),
    "partial cancel":              ({K: "yellow"}, [], [K], []),
    "full cancel":                 ({}, [], [], []),
}


@pytest.mark.parametrize("mode", ["map", "tactical", "satellite"])
@pytest.mark.parametrize("name", list(SCENARIOS))
def test_regions_drawn_with_priority_in_every_style(page, name, mode):
    areas, orange, want_area, want_orange = SCENARIOS[name]
    drawn = _draw(page, areas, orange, mode)
    assert drawn["area"] == sorted(areas)                      # exactly the oblasts that have a level, no others
    assert drawn["orange"] == sorted(want_orange)


def test_red_fill_colour_is_red_and_yellow_is_yellow(page):
    drawn = _draw(page, {CH: "red", ZH: "yellow"}, [])
    flat = json.dumps(drawn["colors"], ensure_ascii=False)
    assert flat.index(CH) < flat.index("#EF4444") < flat.index("#FACC15")      # red oblasts -> #EF4444, rest -> yellow
    assert ZH not in flat


def _pixel_at_raion_centre(page, areas, orange):
    _draw(page, areas, orange)
    base = json.loads((PAGE.parent / "data" / "base.js").read_text(encoding="utf-8").split("=", 1)[1].rstrip().rstrip(";"))
    from shapely.geometry import shape
    feature = next(f for f in base["districts"]["features"] if f["properties"]["k"] == BORYSPIL)
    p = shape(feature["geometry"]).representative_point()
    x, y = page.evaluate("p => { const q = window.AirMap.map.project(p); return [Math.round(q.x), Math.round(q.y)]; }", [p.x, p.y])
    from PIL import Image
    import io
    return Image.open(io.BytesIO(page.screenshot())).convert("RGB").getpixel((x, y))


def test_fills_never_stack_orange_replaces_yellow_and_red_replaces_orange(page):
    pytest.importorskip("shapely"); pytest.importorskip("PIL")
    orange_only = _pixel_at_raion_centre(page, {}, [BORYSPIL])
    assert _pixel_at_raion_centre(page, {K: "yellow"}, [BORYSPIL]) == orange_only
    red_only = _pixel_at_raion_centre(page, {K: "red"}, [])
    assert _pixel_at_raion_centre(page, {K: "red"}, [BORYSPIL]) == red_only
    assert len({orange_only, red_only}) == 2


def test_no_raion_pokes_into_another_oblast_or_kyiv_city():
    pytest.importorskip("shapely")
    from shapely.geometry import shape
    base = json.loads((PAGE.parent / "data" / "base.js").read_text(encoding="utf-8").split("=", 1)[1].rstrip().rstrip(";"))
    oblasts = {f["properties"]["r"]: shape(f["geometry"]).buffer(0) for f in base["regions"]["features"]}
    city = oblasts[KC]
    for f in base["districts"]["features"]:
        g = shape(f["geometry"]).buffer(0)
        own = oblasts[f["properties"]["r"]]
        assert g.difference(own).area <= 0.01 * g.area, f["properties"]["k"]
        assert g.intersection(city).area <= 1e-3 * city.area, f["properties"]["k"]
    assert {f["properties"]["k"] for f in base["districtHoles"]["features"]} == {f["properties"]["k"] for f in base["districts"]["features"]}


# --- event path: what the server's missile / MiG-31K events hand the map (see server/tests/test_event_path_vs_direct_alert_path.py)
UKRAINE_BBOX = [[22.0, 44.0], [41.0, 53.0]]


def _draw_wide(page, areas):
    s = deepcopy(_base()); s.update(areas=areas, orange=[], mode="map")
    page.evaluate("s => window.AirMap.apply(s)", s)
    page.wait_for_function("window.AirMap.loaded === true", timeout=60000)
    page.evaluate("s => window.AirMap.apply(s)", s)
    page.evaluate("b => window.AirMap.map.fitBounds(b, {duration: 0, padding: 10})", UKRAINE_BBOX)
    page.wait_for_timeout(900)
    return page.evaluate("""() => { const m = window.AirMap.map;
        return {area: [...new Set(m.queryRenderedFeatures({layers: ['area']}).map(f => f.properties.k || f.properties.r))].sort(),
                colors: m.getPaintProperty('area', 'fill-color')}; }""")


def test_nationwide_red_draws_every_oblast_outline_red(page):
    base = json.loads((PAGE.parent / "data" / "base.js").read_text(encoding="utf-8").split("=", 1)[1].rstrip().rstrip(";"))
    every = sorted(f["properties"]["r"] for f in base["regions"]["features"])
    assert len(every) == 27
    drawn = _draw_wide(page, {name: "red" for name in every})
    assert drawn["area"] == every                                   # all 27 real outlines are rendered
    flat = json.dumps(drawn["colors"], ensure_ascii=False)
    assert "#EF4444" in flat and all(name in flat for name in every)


def test_kyiv_missile_red_and_chernihiv_shahed_yellow_are_separate_outlines(page):
    drawn = _draw_wide(page, {KC: "red", K: "red", CH: "yellow"})
    assert drawn["area"] == sorted([KC, K, CH])
    flat = json.dumps(drawn["colors"], ensure_ascii=False)
    assert flat.index(KC) < flat.index("#EF4444") and CH not in flat[:flat.index("#EF4444")]   # Chernihiv is not in the red list

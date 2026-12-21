"""Map navigation in a REAL browser (see ``browser_map``): selecting a region must never lock the camera, and the
focus button must fly to the selected oblast / district computed from the bundled geodata.

Regression for: selecting an oblast set the page's zoom floor to that oblast's fit zoom, so the user could not zoom
out or look at the surroundings. The floor is now the whole country, whatever is selected.
"""
from __future__ import annotations

import pytest

from app.models.alert_models import Region
from app.ui.components.web_map import ThreatMap
from app.ukraine_geo import regions_bounding_box, unproject_to_lat_lon

from .browser_map import MapPage, launch

BORYSPIL = "Київська область|Бориспільський район"
PORTRAIT, LANDSCAPE = (412, 800), (800, 412)


@pytest.fixture(scope="module")
def browser():
    pw, b = launch()
    yield b
    b.close()
    pw.stop()


@pytest.fixture
def open_page(browser):
    pages: list[MapPage] = []

    def make(size=PORTRAIT) -> MapPage:
        pages.append(MapPage(browser, *size))
        return pages[-1]

    yield make
    for p in pages:
        assert not p.errors, p.errors
        p.close()


def full_map(regions=(), districts=()) -> ThreatMap:
    m = ThreatMap(fullscreen=True)
    m.set_selected_regions(set(regions))
    m.set_selected_districts(districts)
    return m


def assert_fits(p: MapPage, kind: str, ids: list[str]) -> None:
    """The WHOLE unit is on screen, clear of the control column, and the camera really zoomed to it."""
    box = p.screen_box(p.unit_box(kind, ids))
    assert box["left"] >= 0 and box["top"] >= 0, box
    assert box["right"] <= box["controlsLeft"] + 1, box          # not hidden under the buttons
    assert box["bottom"] <= box["height"], box
    used = max((box["right"] - box["left"]) / box["width"], (box["bottom"] - box["top"]) / box["height"])
    assert used > 0.45, f"unit fills only {used:.0%} of the screen: not zoomed to it ({box})"


# --- the lock itself --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_selecting_a_region_does_not_raise_the_zoom_floor(open_page, size):
    p = open_page(size)
    p.apply(full_map())
    floor_without_selection = p.camera()["minZoom"]
    p.apply(full_map([Region.KYIV_OBLAST]))
    cam = p.camera()
    assert cam["zoom"] > floor_without_selection + 1.0           # it did start on the oblast...
    assert cam["minZoom"] == pytest.approx(floor_without_selection, abs=1e-6)   # ...but is not caged there


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_user_can_pinch_out_to_the_whole_country_and_back_in_with_a_selection(open_page, size):
    p = open_page(size)
    p.apply(full_map([Region.KYIV_OBLAST]))
    start = p.camera()
    w = size[0]
    p.pinch(start_gap=w * 0.7, end_gap=w * 0.1)                   # pinch OUT of the map (zoom out)
    out = p.camera()
    assert out["zoom"] < start["zoom"] - 1.0, (start, out)
    for _ in range(2):
        p.pinch(start_gap=w * 0.7, end_gap=w * 0.1)
    assert p.camera()["zoom"] == pytest.approx(p.camera()["minZoom"], abs=0.05)   # all the way to the country
    p.pinch(start_gap=w * 0.1, end_gap=w * 0.8)                    # and back IN
    assert p.camera()["zoom"] > out["zoom"] + 0.5


def test_zoom_buttons_stay_usable_with_a_selection(open_page):
    p = open_page()
    p.apply(full_map([Region.KYIV_OBLAST]))
    z0 = p.camera()["zoom"]
    assert not p.page.is_disabled("#zout") and not p.page.is_disabled("#zin")   # a selection disables neither
    clicks = 0
    while not p.page.is_disabled("#zout") and clicks < 6:
        p.click("zout")
        clicks += 1
    assert clicks >= 2 and p.camera()["zoom"] < z0 - 1.5               # the user could leave the oblast with the button
    assert p.camera()["zoom"] == pytest.approx(p.camera()["minZoom"], abs=0.02)   # and only the whole country stops it
    assert not p.page.is_disabled("#zin")
    p.click("zin")
    assert p.camera()["zoom"] > p.camera()["minZoom"] + 0.5


def test_map_updates_never_move_the_camera(open_page):
    p = open_page()
    m = full_map([Region.KYIV_OBLAST])
    p.apply(m)
    p.drag(-150, 120)
    moved = p.camera()
    m.set_area_levels({Region.CHERNIHIV: "yellow"})        # a data update arrives while the user is looking around
    p.apply(m)
    p.page.wait_for_timeout(600)
    after = p.camera()
    assert (after["lng"], after["lat"], after["zoom"]) == pytest.approx((moved["lng"], moved["lat"], moved["zoom"]), abs=1e-6)


# --- the focus button ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_focus_button_full_flow_oblast_then_district(open_page, size):
    """The scenario from the task, steps 1-11, in a full-screen page (portrait, and rotated to landscape)."""
    p = open_page(size)
    w = size[0]
    m = full_map([Region.KYIV_OBLAST])                                  # 1. select Kyiv Oblast
    p.apply(m)
    p.drag(200, 160)                                                    # look elsewhere first, so the button has work to do
    p.click("focus")                                                    # 2. press the focus button
    assert_fits(p, "oblast", [Region.KYIV_OBLAST.value])                # 3. the entire oblast fits on screen
    oblast_cam = p.camera()

    p.drag(-180, -140)                                                  # 4. drag freely
    dragged = p.camera()
    assert (dragged["lng"], dragged["lat"]) != pytest.approx((oblast_cam["lng"], oblast_cam["lat"]), abs=0.05)
    p.page.wait_for_timeout(500)
    assert p.camera() == dragged                                        # ...and nothing pulls it back
    z = p.camera()["zoom"]
    p.pinch(w * 0.2, w * 0.7)                                           # 5. pinch in
    assert p.camera()["zoom"] > z + 0.3
    p.pinch(w * 0.7, w * 0.1)                                           #    and out
    assert p.camera()["zoom"] < z + 0.3

    m.set_selected_districts([BORYSPIL])                                # 6. select Boryspil District
    p.apply(m)
    p.click("focus")                                                    # 7. press the focus button again
    assert_fits(p, "district", [BORYSPIL])                              # 8. the map focuses on the district
    district_cam = p.camera()
    assert district_cam["zoom"] > oblast_cam["zoom"] + 0.5              #    (a district is zoomed in further than an oblast)
    district_box = p.unit_box("district", [BORYSPIL])
    assert district_box[0] <= district_cam["lng"] <= district_box[2] and district_box[1] <= district_cam["lat"] <= district_box[3]

    p.drag(300, 220)                                                    # 9. move the map away
    p.pinch(w * 0.6, w * 0.1)
    away = p.camera()
    assert away["zoom"] < district_cam["zoom"]
    p.click("focus")                                                    # 10. press the button again
    assert_fits(p, "district", [BORYSPIL])                              #     the camera returns to the selected district
    back = p.camera()
    assert (back["lng"], back["lat"], back["zoom"]) == pytest.approx(
        (district_cam["lng"], district_cam["lat"], district_cam["zoom"]), abs=1e-3)

    # the selection itself survived all the manual movement
    assert p.page.evaluate("AirMap.map && 1") == 1
    assert m.focus_target() == {"kind": "district", "ids": [BORYSPIL]}


def test_focus_target_is_the_latest_selection(open_page):
    p = open_page()
    m = full_map([Region.KYIV_OBLAST], [BORYSPIL])                     # both selected: the district came last
    p.apply(m)
    p.click("focus")
    assert_fits(p, "district", [BORYSPIL])
    m.set_selected_districts([])                                       # district removed: back to the oblast
    p.apply(m)
    p.click("focus")
    assert_fits(p, "oblast", [Region.KYIV_OBLAST.value])
    m.set_selected_regions({Region.LVIV})                       # another oblast: the target follows it
    p.apply(m)
    p.click("focus")
    assert_fits(p, "oblast", [Region.LVIV.value])


def test_focus_fits_several_selected_oblasts(open_page):
    p = open_page()
    regions = {Region.KYIV_OBLAST, Region.CHERNIHIV}
    p.apply(full_map(regions))
    p.drag(250, 250)
    p.click("focus")
    assert_fits(p, "oblast", sorted(r.value for r in regions))


def test_focus_bounds_come_from_the_domain_geometry(open_page):
    """The page's outline of Kyiv Oblast is the app's own (REGION_RINGS), not a separate hand-made box."""
    p = open_page()
    p.apply(full_map([Region.KYIV_OBLAST]))
    west, south, east, north = p.unit_box("oblast", [Region.KYIV_OBLAST.value])
    x0, y0, x1, y1 = regions_bounding_box({Region.KYIV_OBLAST})
    (lat_n, lon_w), (lat_s, lon_e) = unproject_to_lat_lon((x0, y0)), unproject_to_lat_lon((x1, y1))
    assert (west, east) == pytest.approx((lon_w, lon_e), abs=0.1)
    assert (south, north) == pytest.approx((min(lat_n, lat_s), max(lat_n, lat_s)), abs=0.1)


def test_focus_without_a_selection_explains_itself_and_moves_nothing(open_page):
    p = open_page()
    p.apply(full_map())
    before = p.camera()
    p.page.click("#focus")
    assert "оберіть область або район" in (p.toast() or "")
    assert p.camera() == before
    assert "idle" in p.page.get_attribute("#focus", "class")


def test_focus_button_is_not_the_reset_button(open_page):
    """Reset returns to the default view (selection / country); focus flies to the selected district."""
    p = open_page()
    p.apply(full_map([Region.KYIV_OBLAST], [BORYSPIL]))
    p.click("reset")
    reset = p.camera()
    p.click("focus")
    focus = p.camera()
    assert focus["zoom"] > reset["zoom"] + 0.5


# --- the card (non-fullscreen) map ---------------------------------------------------------------------------------

def test_card_map_shows_the_whole_selection_and_has_no_camera_controls(open_page):
    """The card is a tap-to-open preview by design (not interactive): it always shows the selection and offers no
    zoom / focus buttons; the interactive map is the full-screen one."""
    p = open_page((340, 300))
    m = ThreatMap(fullscreen=False)
    m.set_selected_regions({Region.KYIV_OBLAST})
    p.apply(m)
    assert not p.visible("focus") and not p.visible("zin") and not p.visible("reset")
    assert_card_fit = p.screen_box(p.unit_box("oblast", [Region.KYIV_OBLAST.value]))
    assert assert_card_fit["left"] >= 0 and assert_card_fit["right"] <= 340 and assert_card_fit["top"] >= 0 and assert_card_fit["bottom"] <= 300
    p.page.mouse.click(170, 150)                                       # a tap asks Python to open the full-screen page
    p.page.wait_for_function("true")                                   # let the console message arrive
    for _ in range(20):
        if {"t": "open"} in p.messages:
            break
        p.page.wait_for_timeout(100)
    assert {"t": "open"} in p.messages

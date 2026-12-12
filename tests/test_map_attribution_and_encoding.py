"""Compact credits control and the fast path encoder.

Provider terms these tests encode (checked Dec 2026):
* EOX Sentinel-2 cloudless 2016 (CC BY 4.0): the credit must be legible and visible whenever the imagery is shown.
* OpenStreetMap (ODbL; only the settlement points are OSM data): OSMF guideline accepts a corner credit that is
  collapsed behind an (i) button, as long as the licence information stays findable.
"""
from __future__ import annotations

import json
import random

import flet as ft
import flet.canvas as canvas
from flet.core.embed_json_encoder import EmbedJsonEncoder

from app.ui.components.movement_map import (
    MapMode, MovementMap, _credits_panel_lines, _fast_elements_json, _StaticPath,
)
from app.ui.components.tile_layer import EOX_S2_CLOUDLESS_2016


def _panel_text(m: MovementMap) -> str:
    return "".join(sp.text or "" for sp in m._credits_panel_text.spans)


def _urls(m: MovementMap) -> set[str]:
    return {sp.url for sp in m._credits_panel_text.spans if sp.url}


def _map(mode: MapMode) -> MovementMap:
    m = MovementMap(fullscreen=True)
    m.set_viewport(360, 740)
    m.set_map_mode(mode)
    return m


def test_satellite_keeps_the_mandatory_imagery_credit_visible_without_opening_anything():
    m = _map(MapMode.SATELLITE)
    assert not m._credits_open and not m._credits_panel.visible
    text = m._attribution_text.value
    assert m._attribution_text.visible and m._attribution_overlay.visible
    for required in ("Sentinel-2 cloudless", "s2maps.eu", "EOX IT Services GmbH", "Copernicus Sentinel data 2016 & 2017"):
        assert required in text
    assert EOX_S2_CLOUDLESS_2016.attribution_url in {sp.url for sp in m._attribution_text.spans if sp.url}


def test_map_mode_shows_a_short_osm_credit_and_the_i_button_opens_the_full_credits():
    m = _map(MapMode.MAP)
    assert m._attribution_text.value == "© OpenStreetMap" and m._credits_button.visible is not False
    assert len(m._attribution_text.value) < 30                        # compact: no multi-line block over the map
    m.toggle_credits()
    assert m._credits_panel.visible
    full = _panel_text(m)
    assert "OpenStreetMap contributors" in full and "ODbL" in full and "КАТОТТГ" in full
    assert "https://www.openstreetmap.org/copyright" in _urls(m) and any("odbl" in u.lower() for u in _urls(m))
    m.toggle_credits()
    assert not m._credits_panel.visible


def test_tactical_draws_no_third_party_map_data_so_no_visible_credit_text_only_the_button():
    m = _map(MapMode.TACTICAL)
    assert not m._attribution_text.visible and m._attribution_overlay.visible      # the (i) is still reachable
    assert "OpenStreetMap" not in _panel_text(m)


def test_satellite_panel_lists_every_source_and_never_names_google():
    m = _map(MapMode.SATELLITE)
    m.toggle_credits(True)
    full = _panel_text(m)
    for needed in ("OpenStreetMap contributors", "КАТОТТГ", "EOX IT Services GmbH", "CC BY 4.0", "2016"):
        assert needed in full
    assert "google" not in (full + m._attribution_text.value).lower()


def test_credit_panel_follows_the_mode_and_survives_zoom_redraws():
    m = _map(MapMode.MAP)
    m.toggle_credits(True)
    m.zoom_in()
    m.set_map_mode(MapMode.SATELLITE)
    assert m._credits_panel.visible and "EOX" in _panel_text(m)       # stayed open, content followed the mode
    assert _credits_panel_lines(MapMode.TACTICAL, EOX_S2_CLOUDLESS_2016)


def test_credit_controls_stay_inside_the_viewport_and_are_small():
    m = _map(MapMode.SATELLITE)
    assert m._attribution_overlay.width <= m._render_width - 40       # leaves the right-hand zoom buttons clear
    assert m._credits_panel.width <= m._render_width - 40
    assert m._credits_button.width <= 28 and m._credits_button.height <= 28


def test_fast_encoder_is_byte_identical_to_flets():
    rnd = random.Random(7)
    els = [canvas.Path.MoveTo(1.5, 2.25), canvas.Path.LineTo(3, 4), canvas.Path.LineTo(-0.1234567890123, 1e-7)]
    els += [canvas.Path.LineTo(rnd.uniform(-900, 900), rnd.uniform(-900, 900)) for _ in range(3000)]
    els.append(canvas.Path.Close())
    assert _fast_elements_json(els) == json.dumps(els, cls=EmbedJsonEncoder, separators=(",", ":"))


def test_fast_encoder_refuses_what_it_cannot_encode_identically():
    assert _fast_elements_json([canvas.Path.MoveTo(float("nan"), 1.0)]) is None
    assert _fast_elements_json([canvas.Path.MoveTo(float("inf"), 1.0)]) is None
    assert _fast_elements_json([canvas.Path.Arc(0, 0, 1, 1, 0, 0)]) is None


def test_static_path_sends_the_same_attributes_as_a_plain_path():
    els = [canvas.Path.MoveTo(1, 2), canvas.Path.LineTo(3.5, 4), canvas.Path.Close()]
    paint = ft.Paint(color="#fff", style=ft.PaintingStyle.STROKE, stroke_width=1.0)
    plain, fast = canvas.Path(list(els), paint=paint), _StaticPath(list(els), paint=paint)
    plain.before_update()
    fast.before_update()
    assert fast._get_attr("elements") == plain._get_attr("elements")
    assert fast._get_attr("paint") == plain._get_attr("paint")

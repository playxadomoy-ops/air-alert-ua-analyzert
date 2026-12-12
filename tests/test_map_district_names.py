"""District names on the threat map: hidden until strongly zoomed in."""
import flet.canvas as canvas
import pytest

from app.ui.components.movement_map import MapMode, MovementMap


def _names(m):
    return [s.text for s in m._canvas.shapes if isinstance(s, canvas.Text) and s.text.endswith(" р-н")]


@pytest.mark.parametrize("mode", [MapMode.MAP, MapMode.SATELLITE])
def test_district_names_appear_only_when_zoomed_in_and_hide_again(mode):
    m = MovementMap(fullscreen=True)
    m.set_viewport(360, 740)
    m.set_map_mode(mode)
    assert _names(m) == []
    m.zoom_in()                      # 2x: still hidden
    assert _names(m) == []
    m.zoom_in()                      # 4x
    assert _names(m)
    m.zoom_out()
    assert _names(m) == []

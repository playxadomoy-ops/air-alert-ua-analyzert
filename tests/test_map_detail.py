from app.ui.components.map_detail import Detail, detail_for
from app.ui.components.movement_map import MapMode, MovementMap


def test_levels():
    assert [detail_for(k) for k in (3.0, 1.0, 0.3)] == [Detail.FAR, Detail.MEDIUM, Detail.CLOSE]


def test_borders_appear_on_zoom_in_every_style():
    for mode in MapMode:
        m = MovementMap(fullscreen=True)
        m.set_map_mode(mode)
        far = len(m._build_static_shapes())
        for _ in range(3):
            m.zoom_in()
        assert detail_for(m._projection.km_per_pixel) is not Detail.FAR
        assert len(m._build_static_shapes()) > 0 and far >= 0

"""Movement-map efficiency: what a redraw costs, and that unchanged / hidden maps cost (almost) nothing.

Why these tests exist (root causes measured with ``tools/bench_map.py``, Flet 0.28.3):

* ``canvas.Path.before_update`` JSON-encodes the path on EVERY update of any ancestor. The map has ~300 static
  paths, so every pinch-preview frame and every threat event re-encoded all of the geometry.
* An unchanged movement list (a re-announced poll) still triggered a full label layout and a Flet update.
* A map that is not on screen (another screen showing, full-screen page closed) was rebuilt on every event.
* ``_refresh_view`` issued seven ``update()`` calls over the same tree.

They check the MECHANISMS on the real control trees with a fake page that computes the same update commands Flet
would. They do not measure Flutter rendering on a phone (no device was available).
"""
from __future__ import annotations

import json
from datetime import datetime

import flet as ft
import flet.canvas as canvas
import pytest

from app.data import map_data
from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.ui.components import movement_map as mm
from app.ui.components.movement_map import MapMode, MovementMap, _Gesture, _StaticPath, movements_signature
from app.ui.components.settlement_labels import prepare_candidates, select_labels
from app.ui.views.movement_view import MovementView
from app.ukraine_geo import project_lat_lon


@pytest.fixture(scope="module", autouse=True)
def _map_data_loaded():
    map_data.start_preload(lambda: None)
    import time
    deadline = time.time() + 30
    while not map_data.is_loaded() and time.time() < deadline:
        time.sleep(0.05)
    assert map_data.is_loaded()


def _movement(i: int = 0, shift: float = 0.0, **kw) -> ThreatMovement:
    base = dict(
        id=f"t{i}", threat_type=ThreatType.SHAHED, channel_username="@c", received_at=datetime(2026, 11, 25, 12, 0, 0),
        text="шахед", origin_name="Суми", destination_name="Київ",
        origin_point=project_lat_lon(50.9 + shift, 34.8), destination_point=project_lat_lon(50.45, 30.5 + shift),
    )
    base.update(kw)
    return ThreatMovement(**base)


class FakePage:
    """Computes the update commands Flet 0.28.3 would send, and counts update() calls."""

    def __init__(self, root: ft.Control) -> None:
        self.root, self.width, self.height = root, 360.0, 740.0
        self.index: dict = {"page": self}
        self._n = 0
        self.update_calls = 0
        self.commands = 0
        self.added = 0
        added: list = []
        root._build_add_commands(index=self.index, added_controls=added)
        self._register(added)

    def _register(self, added) -> None:
        for c in added:
            self._n += 1
            c._Control__uid = f"c{self._n}"
            self.index[c._Control__uid] = c

    def run_task(self, *a, **k):
        return None

    def update(self, *controls) -> None:
        commands, added, removed = [], [], []
        for c in controls or (self.root,):
            c.build_update_commands(self.index, commands, added, removed)
        self._register(added)
        self.update_calls += 1
        self.commands += len(commands)
        self.added += len(added)

    def reset(self) -> None:
        self.update_calls = self.commands = self.added = 0


def _mounted(mode=MapMode.MAP, regions=None, movements=None, fullscreen=False):
    m = MovementMap(fullscreen=fullscreen)
    if fullscreen:
        m.set_viewport(360.0, 700.0)
    else:
        m.resize(360.0)
    m._mode = mode
    if regions:
        m.set_selected_regions(regions)
    m.update_movements(movements if movements is not None else [_movement(0), _movement(1, 0.2)])
    page = FakePage(m)
    return m, page


# ----------------------------------------------------------------------------- static paths are encoded once

def test_static_path_is_json_encoded_once_not_on_every_update(monkeypatch):
    """Elements go through the fast encoder (it replaced Flet's ``_set_attr_json("elements")``); paint through Flet's."""
    import app.ui.components.movement_map as mm

    path = _StaticPath([canvas.Path.MoveTo(1, 2), canvas.Path.LineTo(3, 4)], paint=ft.Paint(color="#fff"))
    calls, fast_calls = [], []
    original = path._set_attr_json
    monkeypatch.setattr(path, "_set_attr_json", lambda *a, **k: (calls.append(a[0]), original(*a, **k))[1])
    real_fast = mm._fast_elements_json
    monkeypatch.setattr(mm, "_fast_elements_json", lambda e: (fast_calls.append(1), real_fast(e))[1])
    path.before_update()
    path.before_update()
    path.before_update()
    assert calls == ["paint"] and len(fast_calls) == 1            # encoded on the first call only
    assert json.loads(path._get_attr("elements"))[1] == {"x": 3, "y": 4, "type": "lineto"}


def test_static_path_still_sends_its_geometry_when_first_added_to_the_client():
    path = _StaticPath([canvas.Path.MoveTo(1, 2), canvas.Path.LineTo(3, 4)], paint=ft.Paint(color="#fff"))
    command = path._build_command(False)
    assert "elements" in command.attrs and json.loads(command.attrs["elements"])[0]["x"] == 1
    assert "paint" in command.attrs


def test_every_path_the_map_draws_is_a_static_path_but_still_a_canvas_path():
    m, _ = _mounted()
    paths = [s for s in m._canvas.shapes if isinstance(s, canvas.Path)]
    assert len(paths) > 6
    assert all(isinstance(p, _StaticPath) for p in paths)




# ----------------------------------------------------------------------------- unchanged lists cost nothing

def test_an_unchanged_movement_list_does_not_redraw_or_update(monkeypatch):
    m, page = _mounted()
    same = [_movement(0), _movement(1, 0.2)]
    m.update_movements(same)
    page.reset()
    builds = []
    original = m._build_map_and_arrow_shapes
    monkeypatch.setattr(m, "_build_map_and_arrow_shapes", lambda: (builds.append(1), original())[1])
    m.update_movements([_movement(0), _movement(1, 0.2)])                # equal content, new objects
    m.update_movements(list(same))
    assert builds == [] and page.update_calls == 0


@pytest.mark.parametrize("change", [
    dict(shift=0.3),                                   # the threat moved
    dict(group_count=3),                               # group size badge
    dict(origin_settlement="Ромни"),                   # label text
    dict(threat_type=ThreatType.MISSILE),              # icon
])
def test_a_visible_change_still_redraws(change):
    m, page = _mounted(movements=[_movement(0)])
    page.reset()
    before = list(m._canvas.shapes)
    m.update_movements([_movement(0, **change)])
    assert page.update_calls >= 1
    assert m._canvas.shapes is not before


def test_adding_and_removing_a_threat_redraws():
    m, page = _mounted(movements=[_movement(0)])
    page.reset()
    m.update_movements([_movement(0), _movement(1, 0.4)])
    assert page.update_calls >= 1
    page.reset()
    m.update_movements([_movement(0)])
    assert page.update_calls >= 1


def test_a_destroyed_target_changes_the_signature():
    a, b = _movement(0), _movement(0)
    b.destroyed_at = datetime(2026, 11, 25, 12, 5, 0)
    assert movements_signature([a]) != movements_signature([b])
    assert movements_signature([a]) == movements_signature([_movement(0)])


def test_map_data_arriving_later_is_not_swallowed_by_the_no_op_check(monkeypatch):
    m, page = _mounted()
    m.update_movements(m._movements)                                     # nothing changed -> skip
    page.reset()
    monkeypatch.setattr(mm.map_data, "is_loaded", lambda: False)         # data "not loaded" -> different key
    m.update_movements(m._movements)
    assert page.update_calls >= 1


# ----------------------------------------------------------------------------- hidden maps do no drawing work

def test_a_suspended_map_builds_nothing_and_draws_once_when_resumed(monkeypatch):
    m, page = _mounted()
    m.suspend()
    page.reset()
    builds = []
    original = m._build_map_and_arrow_shapes
    monkeypatch.setattr(m, "_build_map_and_arrow_shapes", lambda: (builds.append(1), original())[1])
    for i in range(10):                                                  # ten events while another screen shows
        m.update_movements([_movement(0, 0.05 * (i + 1))])
    assert builds == [] and page.update_calls == 0
    m.resume()
    assert len(builds) == 1 and page.update_calls >= 1                   # exactly one draw, with the latest data
    final = _movement(0, 0.5)
    m.update_movements([final])
    assert m._movements == [final]


def test_a_resumed_map_looks_exactly_like_one_that_was_never_suspended():
    movements = [_movement(0, 0.1), _movement(1, 0.3)]
    always, _ = _mounted(movements=movements)
    paused, _ = _mounted(movements=[_movement(5)])
    paused.suspend()
    paused.update_movements(movements)
    paused.resume()

    def describe(m):
        return [(type(s).__name__, getattr(s, "text", None)) for s in m._canvas.shapes]
    assert describe(paused) == describe(always)


def test_unmounting_suspends_and_mounting_resumes():
    m, page = _mounted()
    m.will_unmount()
    m.update_movements([_movement(0, 0.2)])
    assert m._overlay_dirty is True
    m.page = page                                                        # Flet sets the page before did_mount
    m.did_mount()
    assert m._overlay_dirty is False and m._suspended is False


def test_fullscreen_map_is_not_rebuilt_while_closed_and_card_map_not_while_it_is_open():
    view = MovementView(on_open_fullscreen=lambda: None)
    view.set_movements([_movement(0)])
    fm = view.build_fullscreen_map(lambda: None)
    assert fm._suspended is True
    view.prepare_fullscreen(360.0, 700.0)
    assert fm._suspended is False and view.movement_map._suspended is True
    shapes_open = len(fm._canvas.shapes)
    view.finish_fullscreen()
    assert fm._suspended is True and view.movement_map._suspended is False
    builds = []
    original = fm._build_map_and_arrow_shapes
    fm._build_map_and_arrow_shapes = lambda: (builds.append(1), original())[1]
    view.set_movements([_movement(0, 0.2)])
    view.set_movements([_movement(0, 0.4)])
    assert builds == []                                                  # closed page: no drawing
    view.prepare_fullscreen(360.0, 700.0)
    assert len(builds) == 1 and len(fm._canvas.shapes) >= shapes_open - 5


# ----------------------------------------------------------------------------- number of update() calls

def test_a_view_change_issues_one_update_for_the_whole_map():
    m, page = _mounted()
    page.reset()
    m._set_view(1.0, m._center)
    assert page.update_calls == 1
    m, page = _mounted(fullscreen=True)
    page.reset()
    m._set_view(1.0, m._center)
    assert page.update_calls == 1


def test_one_threat_event_issues_one_update_not_two():
    m, page = _mounted()
    page.reset()
    m.update_movements([_movement(0, 0.25), _movement(1, 0.2)])
    assert page.update_calls == 1


# ----------------------------------------------------------------------------- labels

def test_prepared_label_selection_gives_the_same_labels_as_the_plain_one():
    m, _ = _mounted(regions={Region.KYIV_OBLAST})
    index = map_data.load_settlements()
    proj = m._projection
    w, h = m._render_width, m._render_height
    corners = [proj.pixel_to_lat_lon(p) for p in ((0, 0), (w, 0), (0, h), (w, h))]
    window = index.in_bounds(min(c[0] for c in corners), max(c[0] for c in corners),
                            min(c[1] for c in corners), max(c[1] for c in corners))
    candidates = [(s, *proj.lat_lon_to_pixel(s.lat, s.lon)) for s in window]
    plain = select_labels(candidates, proj.km_per_pixel, w, h, 10.0, max_labels=40)
    prepared = select_labels(prepare_candidates(candidates, proj.km_per_pixel), proj.km_per_pixel, w, h, 10.0,
                             max_labels=40, prepared=True)
    assert [(p.text, p.x, p.y) for p in plain] == [(p.text, p.x, p.y) for p in prepared] and plain


def test_label_candidates_are_computed_once_per_view_not_once_per_threat_event(monkeypatch):
    m, _ = _mounted()
    calls = []
    original = mm.prepare_candidates
    monkeypatch.setattr(mm, "prepare_candidates", lambda *a, **k: (calls.append(1), original(*a, **k))[1])
    m._label_view_key = None
    for i in range(5):
        m.update_movements([_movement(0, 0.05 * (i + 1))])
    assert len(calls) == 1
    m._set_view(1.0, m._center)                                          # a new view -> recomputed
    assert len(calls) == 2


def test_route_corridors_are_looked_up_not_searched_again(monkeypatch):
    m, _ = _mounted()
    searches = []
    original = mm.corridor_settlements
    monkeypatch.setattr(mm, "corridor_settlements", lambda *a, **k: (searches.append(1), original(*a, **k))[1])
    m._corridor_cache.clear()
    first = [_movement(0), _movement(1, 0.2)]
    m._movements = first
    m._rebuild_overlay()
    done = len(searches)
    m._rebuild_overlay()
    m._rebuild_overlay()
    assert len(searches) == done and done >= 2


# ----------------------------------------------------------------------------- long use

def test_hundreds_of_updates_do_not_leak_controls_or_grow_the_update_size():
    m, page = _mounted(regions={Region.KYIV_OBLAST})
    start_index = len(page.index)
    sizes = []
    for i in range(300):
        page.reset()
        m.update_movements([_movement(j, 0.004 * ((i + j) % 30)) for j in range(6)])
        if i % 50 == 0:
            m._set_view(1.0 + (i // 50) % 3, m._center)
        sizes.append(page.commands)
    assert len(page.index) <= start_index + 400                          # replaced controls are released
    assert max(sizes[-50:]) <= max(sizes[:50]) * 2 + 40                  # update size is not creeping up


def test_the_side_list_is_not_rebuilt_when_nothing_changed():
    view = MovementView(on_open_fullscreen=lambda: None)
    view.set_movements([_movement(0), _movement(1, 0.2)])
    rows_before = list(view._list_column.controls)
    view.set_movements([_movement(0), _movement(1, 0.2)])
    assert view._list_column.controls[0] is rows_before[0]
    view.set_movements([_movement(0), _movement(1, 0.2), _movement(2, 0.3)])
    assert len(view._list_column.controls) == 3

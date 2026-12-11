"""Normal vs full-screen target sizes, and reuse of map controls between draws.

Checks the Python control tree and the Flet update commands. It does not measure rendering on a phone.
"""
from __future__ import annotations

import random
import time

import flet as ft
import pytest

from app.data import map_data
from app.ui.components import movement_map as mm
from app.ui.components.icon_sizing import FULLSCREEN_ICON_MAX_PX, MAP_ICON_MAX_PX, display_factor, map_icon_px
from app.ui.components.movement_map import MapMode, MovementMap, _Gesture
from app.ui.views.movement_view import MovementView
from app.models.movement_models import ThreatType
from tests.test_map_update_efficiency import FakePage, _movement


@pytest.fixture(scope="module", autouse=True)
def _loaded():
    map_data.start_preload(lambda: None)
    deadline = time.time() + 30
    while not map_data.is_loaded() and time.time() < deadline:
        time.sleep(0.05)
    assert map_data.is_loaded()


def _many(n: int):
    kinds = (ThreatType.SHAHED, ThreatType.MISSILE, ThreatType.AIRCRAFT)
    return [_movement(i, shift=0.05 * i, threat_type=kinds[i % 3]) for i in range(n)]


def _sizes(m: MovementMap) -> dict:
    return {e[0].id: e[4] for e in m._icon_render_entries}


def test_factor_follows_container_and_state():
    assert display_factor(328, 260, fullscreen=False) == 1.0
    assert 0.85 <= display_factor(240, 200, fullscreen=False) < 1.0
    assert 1.2 <= display_factor(360, 740, fullscreen=True) <= 1.4
    assert display_factor(740, 360, fullscreen=True) == display_factor(360, 740, fullscreen=True)
    assert 1.0 < display_factor(360, 740, fullscreen=True, targets=80) < 1.2
    assert map_icon_px(200, 5.0, display=1.0) == MAP_ICON_MAX_PX
    assert map_icon_px(200, 5.0, display=1.4) == FULLSCREEN_ICON_MAX_PX


def test_repeated_fullscreen_switching_gives_stable_sizes_and_positions():
    view = MovementView(on_open_fullscreen=lambda: None)
    view.resize(360.0, 740.0)
    view.set_movements(_many(3))
    card = view.movement_map
    normal = _sizes(card)
    big = None
    for _ in range(10):
        fm = view.build_fullscreen_map(lambda: None)
        view.prepare_fullscreen(360.0, 740.0)
        now = _sizes(fm)
        assert big is None or now == big
        big = now
        view.finish_fullscreen()
        assert _sizes(card) == normal
    assert all(big[k] > normal[k] for k in normal)
    # types stay distinguishable by size in both presentations
    assert normal["t0"] > normal["t2"] and big["t0"] > big["t2"]
    assert [m.origin_point for m in card._movements] == [m.origin_point for m in fm._movements]


def test_rotation_resizes_open_fullscreen_map():
    m = MovementMap(fullscreen=True)
    m.set_viewport(300.0, 400.0)
    m.update_movements(_many(2))
    small = _sizes(m)
    m.set_viewport(800.0, 600.0)
    assert _sizes(m)["t0"] > small["t0"]


class Client(FakePage):
    """FakePage that also applies the commands to a model of the client's tree (child ids per parent id)."""

    def __init__(self, root):
        super().__init__(root)
        self.tree: dict[str, list[str]] = {}
        self._seed(root)

    def _seed(self, control):
        self.tree[control._Control__uid] = [c._Control__uid for c in control._get_children()]
        for child in control._get_children():
            self._seed(child)

    def update(self, *controls) -> None:
        commands, added, removed = [], [], []
        for c in controls or (self.root,):
            c.build_update_commands(self.index, commands, added, removed)
        self._register(added)
        new_ids = iter(c._Control__uid for c in added)
        for cmd in commands:
            if cmd.name == "remove":
                for kids in self.tree.values():
                    kids[:] = [k for k in kids if k not in cmd.values]
            elif cmd.name == "add":
                parents: list[tuple[int, str]] = []
                for sub in cmd.commands:
                    uid = next(new_ids)
                    self.tree[uid] = []
                    while parents and parents[-1][0] >= sub.indent:
                        parents.pop()
                    if parents:
                        self.tree[parents[-1][1]].append(uid)
                    else:
                        self.tree[cmd.attrs["to"]].insert(int(cmd.attrs["at"]), uid)
                    parents.append((sub.indent, uid))

    def check(self, control):
        children = control._get_children()
        assert self.tree[control._Control__uid] == [c._Control__uid for c in children], type(control).__name__
        for child in children:
            self.check(child)


@pytest.mark.parametrize("mode", [MapMode.MAP, MapMode.TACTICAL])
def test_reused_controls_stay_consistent_through_add_remove_reorder(mode):
    m = MovementMap()
    m.set_map_mode(mode)
    pool = _many(12)
    m.update_movements(pool[:6])
    page = Client(m)
    rng = random.Random(1)
    for _ in range(60):
        picked = rng.sample(pool, rng.randint(0, 12))
        m.update_movements(picked)
        page.check(m)
        shown = m._overlay_stack.controls
        assert len({id(c) for c in shown}) == len(shown)
        assert len({id(s) for s in m._canvas.shapes}) == len(m._canvas.shapes)
        assert len(m._icon_controls) <= len(picked)


def test_icon_control_is_moved_not_recreated():
    m = MovementMap()
    m.update_movements([_movement(0)])
    before = m._icon_controls[("t0", 0)]
    left = before.left
    m.update_movements([_movement(0, shift=0.4)])
    assert m._icon_controls[("t0", 0)] is before and before.left != left


def test_unchanged_labels_keep_their_shapes():
    m = MovementMap()
    m.update_movements([_movement(0)])
    first = {k: [id(s) for s in v] for k, v in m._label_shapes.items()}
    m.update_movements([_movement(0), _movement(1, origin_point=None, origin_name=None)])
    kept = set(first) & set(m._label_shapes)
    assert kept and all([id(s) for s in m._label_shapes[k]] == first[k] for k in kept)


def test_corridor_cache_is_bounded_lru(monkeypatch):
    calls = []
    monkeypatch.setattr(mm, "corridor_settlements", lambda *a: calls.append(1) or [])
    m = MovementMap()
    index = object()
    for _ in range(3):
        for i in range(100):
            m._corridor(index, (float(i), 0.0), (0.0, 0.0))
    assert len(calls) == 100
    for i in range(1000):
        m._corridor(index, (float(i), 1.0), (0.0, 0.0))
    assert len(m._corridor_cache) == mm._CORRIDOR_CACHE_SIZE


def test_same_width_resize_keeps_zoom():
    m = MovementMap()
    m.resize(360.0)
    m.zoom_in()
    m.resize(360.0)
    assert m.zoom_steps == 1.0
    m.resize(500.0)
    assert m.zoom_steps == 0.0




def test_closing_fullscreen_after_switching_overview_does_not_crash():
    """The overview button is only on the full-screen page; the card map must not try to update it."""
    view = MovementView(on_open_fullscreen=lambda: None)
    view.resize(360.0, 740.0)
    FakePage(view)
    fm = view.build_fullscreen_map(lambda: None)
    view.prepare_fullscreen(360.0, 716.0)
    FakePage(fm)
    fm.toggle_overview()
    view.finish_fullscreen()
    assert view.movement_map.overview_active and view.movement_map._suspended is False

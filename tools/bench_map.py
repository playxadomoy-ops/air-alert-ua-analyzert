"""Benchmark for the movement map (no device needed): Python rebuild time and the Flet update-command volume.

Run:  cd mobile && python tools/bench_map.py [--json out.json]

It attaches a MovementMap to a fake connection-less index, "sends" an initial add, then repeats the scenarios the app
really performs and measures, per scenario:
  * ms      -- wall time of the Python side (rebuild + the diff Flet would compute for the update)
  * cmds    -- number of Flet commands the update would send (add/remove/set)
  * kB      -- approximate size of those commands (attrs serialised as JSON)
  * added   -- number of NEW controls that would be created on the client
This measures the Python side and the amount of data sent. It does NOT measure Flutter rendering on a phone.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
import tracemalloc
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import flet as ft  # noqa: E402

from app.models.alert_models import Region  # noqa: E402
from app.models.movement_models import ThreatMovement  # noqa: E402
from app.ui.components.movement_map import MapMode, MovementMap  # noqa: E402


def make_movements(n: int, shift: float = 0.0) -> list[ThreatMovement]:
    from app.models.movement_models import ThreatType
    from app.ukraine_geo import project_lat_lon
    base = [
        ((50.9, 34.8), (50.45, 30.5)), ((49.9, 36.2), (50.0, 32.0)), ((51.5, 31.3), (50.45, 30.5)),
        ((46.9, 32.0), (46.4, 30.7)), ((46.4, 30.7), (47.1, 32.1)), ((49.6, 34.5), (50.4, 30.9)),
        ((50.2, 30.0), (50.45, 30.5)), ((48.5, 35.0), (49.3, 33.5)),
    ]
    out = []
    for i in range(n):
        o, d = base[i % len(base)]
        out.append(ThreatMovement(
            id=f"t{i}", threat_type=ThreatType.SHAHED, channel_username="@bench", received_at=datetime.now(),
            text=f"шахед {i}", origin_name=f"Origin{i}", destination_name=f"Dest{i}",
            origin_point=project_lat_lon(o[0] + shift, o[1]), destination_point=project_lat_lon(d[0], d[1] + shift),
        ))
    return out


class Sim:
    """Stand-in for ``ft.Page``: ``update(*controls)`` computes exactly the commands Flet 0.28.3 would send, and keeps
    running totals so a scenario can be measured over EVERY update() the map issues (not just one)."""

    def __init__(self, root: ft.Control) -> None:
        self.root = root
        self.width = 360.0
        self.index: dict = {"page": self}
        self._n = 0
        self.updates = 0
        self.cmds = 0
        self.bytes = 0
        self.added = 0

    # -- Page API used by the map ------------------------------------------------------------------------------
    def run_task(self, *a, **k):   # background tasks are not part of the measured UI work
        return None

    def update(self, *controls) -> None:
        commands: list = []
        added: list = []
        removed: list = []
        for c in controls or (self.root,):
            c.build_update_commands(self.index, commands, added, removed)
        for c in added:
            self._n += 1
            c._Control__uid = f"c{self._n}"
            self.index[c._Control__uid] = c

        def size(cmd) -> int:
            s = len(json.dumps(cmd.attrs, default=str)) if getattr(cmd, "attrs", None) else 0
            return s + sum(size(x) for x in (cmd.commands or []))
        self.updates += 1
        self.cmds += len(commands)
        self.bytes += sum(size(c) for c in commands)
        self.added += len(added)

    # -- helpers ---------------------------------------------------------------------------------------------------
    def initial_add(self) -> None:
        added: list = []
        self.root._build_add_commands(index=self.index, added_controls=added)
        for c in added:
            self._n += 1
            c._Control__uid = f"c{self._n}"
            self.index[c._Control__uid] = c
        self.reset()

    def reset(self) -> None:
        self.updates = self.cmds = self.bytes = self.added = 0


def prepared_map(mode: MapMode, regions: set[Region], n: int):
    m = MovementMap(fullscreen=False)
    m.set_viewport(360.0, 700.0) if hasattr(m, "set_viewport") else None
    m.resize(360.0)
    m._mode = mode
    if regions:
        m.set_selected_regions(regions)
    m.update_movements(make_movements(n))
    sim = Sim(m)
    sim.initial_add()
    return m, sim


def measure(label: str, action, sim: Sim, root, repeat: int = 7) -> dict:
    times, last = [], None
    for i in range(repeat):
        sim.reset()
        t = time.perf_counter()
        action(i)
        times.append((time.perf_counter() - t) * 1000)
        last = (sim.updates, sim.cmds, sim.bytes / 1024, sim.added)
    return {"scenario": label, "ms_median": round(statistics.median(times), 1), "update_calls": last[0],
            "cmds": last[1], "kB": round(last[2], 1), "new_controls": last[3]}


def _wait_map_data() -> None:
    from app.ui.components import movement_map as mm
    mm.map_data.start_preload(lambda: None)
    deadline = time.time() + 30
    while not mm.map_data.is_loaded() and time.time() < deadline:
        time.sleep(0.05)


def pinch_frame(m: MovementMap, i: int) -> None:
    """One gesture-preview frame exactly as the handler issues it (client-side transform of the map layer)."""
    from app.ui.components.movement_map import _Gesture
    g = _Gesture(0.0, (180.0, 200.0), (180.0 + i, 200.0 + i))
    g.factor = 1.0 + 0.02 * i
    m._apply_preview(g)


def run() -> list[dict]:
    rows = []
    _wait_map_data()
    for mode in (MapMode.MAP, MapMode.TACTICAL):
        for regions, rlabel in ((set(), "вся Україна"), ({Region.KYIV_OBLAST}, "1 область")):
            for n in (1, 8):
                m, sim = prepared_map(mode, regions, n)
                tag = f"{mode.value}/{rlabel}/{n} загроз"
                rows.append(measure(f"{tag}: загроза зрушила", lambda i: m.update_movements(
                    make_movements(n, shift=0.01 * (i + 1))), sim, m))
                same = make_movements(n)
                m.update_movements(same); sim.reset()
                rows.append(measure(f"{tag}: без змін", lambda i: m.update_movements(list(same)), sim, m))
                rows.append(measure(f"{tag}: кадр щипка (preview)", lambda i: pinch_frame(m, i), sim, m, repeat=15))
                rows.append(measure(f"{tag}: підтвердження зуму", lambda i: m._set_view(
                    1.0 + (i % 2), m._center), sim, m))
    return rows


def soak(iterations: int = 400) -> dict:
    """Hundreds of live updates + zoom commits on one map: do the registered controls / heap keep growing?"""
    _wait_map_data()
    m, sim = prepared_map(MapMode.MAP, {Region.KYIV_OBLAST}, 6)
    import gc
    gc.collect()
    tracemalloc.start()
    start_index, (start_mem, _) = len(sim.index), tracemalloc.get_traced_memory()
    t0 = time.perf_counter()
    for i in range(iterations):
        m.update_movements(make_movements(6, shift=0.003 * (i % 40)))
        if i % 25 == 0:
            m._set_view(1.0 + (i // 25) % 3, m._center)
    gc.collect()
    elapsed = time.perf_counter() - t0
    end_mem, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {"iterations": iterations, "index_start": start_index, "index_end": len(sim.index),
            "heap_growth_kB": round((end_mem - start_mem) / 1024, 1), "ms_per_iter": round(elapsed / iterations * 1000, 1)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()
    rows = run()
    for r in rows:
        print(f"{r['scenario']:<58} {r['ms_median']:>7} ms {r['update_calls']:>3} upd {r['cmds']:>5} cmds {r['kB']:>8} kB {r['new_controls']:>6} new")
    sk = soak()
    print("soak:", sk)
    if args.json:
        json.dump({"rows": rows, "soak": sk}, open(args.json, "w"), ensure_ascii=False, indent=1)

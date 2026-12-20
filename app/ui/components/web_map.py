"""The "Рух загроз" map: MapLibre GL JS (``app/map_web``) inside ``flet-webview``.

Python owns the DATA (movements, selection, mode, Orange districts, preferences) and the meaning of a tap. The page
owns everything visual: rendering, pinch, drag, +/- buttons, level of detail, tiles. No message crosses the bridge
while fingers move; the page reports the camera once a movement has ended.

Bridge: Python -> page ``AirMap.apply(<state JSON>)`` (only when the state changed);
page -> Python ``console.log("AAMAP:<json>")`` with ``t`` = ready | camera | tap | open | error.
"""
from __future__ import annotations

import json
import math
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

import flet as ft
from flet_webview import WebView

from app.data.map_data import load_settlements
from app.services.district_geo import district_from_key
from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement, ThreatType
from app.models.ui_prefs import UiPrefs
from app.ui.components.icon_sizing import CRUISE_MULTIPLIER, MAP_ICON_BASE_PX, SHAHED_MULTIPLIER
from app.ui.components.settlement_labels import corridor_settlements
from app.ui.components.ukraine_map import OnDistrictTapped, OnRegionTapped
from app.ui.icon_assets import color_for_movement, icon_for_movement, missile_subtype
from app.ui.theme import colors as theme
from app.ui.theme.colors import CARD_PADDING, PAGE_PADDING
from app.ukraine_geo import (
    REGION_RINGS,
    VIEWBOX_HEIGHT,
    VIEWBOX_WIDTH,
    district_at_point,
    project_lat_lon_exact,
    region_at_point,
    regions_bounding_box,
    unproject_to_lat_lon,
)

OnMovementTapped = Callable[[ThreatMovement], None]

PAGE_PATH = Path(__file__).resolve().parents[2] / "map_web" / "index.html"
MESSAGE_PREFIX = "AAMAP:"
_SUPPORTED = (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS, ft.PagePlatform.MACOS)
_CROP_MARGIN = 0.10
_FRAME_BG = "#0B0F17"


class MapMode(str, Enum):
    MAP = "map"
    TACTICAL = "tactical"
    SATELLITE = "satellite"


MODE_LABELS = {MapMode.MAP: "Стандартна", MapMode.TACTICAL: "Тактична", MapMode.SATELLITE: "Супутник"}


def movements_signature(movements: list[ThreatMovement]) -> tuple:
    """Everything about the movements that is shown on the map or in the list."""
    return tuple(
        (m.id, m.threat_type, m.origin_point, m.destination_point, tuple(m.position_history), m.group_count,
         m.missile_class, tuple(m.matched_keywords), m.origin_name, m.destination_name, m.origin_settlement,
         m.destination_settlement, m.target_status, m.status_label, m.destroyed_at)
        for m in movements
    )


def _lonlat(point: tuple[float, float]) -> list[float]:
    lat, lon = unproject_to_lat_lon(point)
    return [round(lon, 5), round(lat, 5)]


def _size_multiplier(movement: ThreatMovement) -> float:
    if movement.threat_type in (ThreatType.SHAHED, ThreatType.UAV):
        return SHAHED_MULTIPLIER
    if movement.threat_type is ThreatType.MISSILE and missile_subtype(movement) != "ballistic":
        return CRUISE_MULTIPLIER
    return 1.0


class ThreatMap(ft.Container):
    """The map card on the "Рух загроз" tab, or (``fullscreen=True``) the body of the full-screen page."""

    def __init__(
        self,
        on_movement_tap: Optional[OnMovementTapped] = None,
        on_region_tap: Optional[OnRegionTapped] = None,
        on_district_tap: Optional[OnDistrictTapped] = None,
        fullscreen: bool = False,
        on_open_fullscreen: Optional[Callable[[], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
        start_suspended: bool = False,
    ) -> None:
        self._on_movement_tap = on_movement_tap
        self._on_region_tap = on_region_tap
        self._on_district_tap = on_district_tap
        self._on_open_fullscreen = on_open_fullscreen
        self._on_close = on_close
        self._fullscreen = bool(fullscreen)
        self._suspended = bool(start_suspended)
        self._movements: list[ThreatMovement] = []
        self._selected_regions: set[Region] = set()
        #: Selected districts (``DistrictRef.key``), from the same "Області та райони" selection as the oblasts.
        self._selected_districts: tuple[str, ...] = ()
        #: Which selection the focus button targets: the one that was changed last ("oblast" | "district").
        self._focus_kind = "oblast"
        self._orange_districts: dict[tuple[Region, str], str] = {}
        self._area_levels: dict[Region, str] = {}
        self._overview = False
        self._mode = MapMode.MAP
        self._icon_percent = self._text_percent = self._element_percent = 100
        self._page_width = 340.0 + 2 * PAGE_PADDING + 2 * CARD_PADDING
        self._card_height: Optional[float] = None
        #: (lng, lat, zoom) as last reported by the full-screen page; survives closing and reopening it.
        self._camera: Optional[tuple[float, float, float]] = None
        self._ready = False           # the page has announced itself and accepts apply()
        self._sent: Optional[str] = None
        self._corridors: dict[tuple, list] = {}

        #: Created on mount (the platform is known only then).
        self.webview: Optional[WebView] = None
        self._frame = ft.Container(bgcolor=_FRAME_BG, expand=self._fullscreen,
                                   border_radius=0 if self._fullscreen else theme.RADIUS_MD,
                                   clip_behavior=ft.ClipBehavior.HARD_EDGE)
        self._empty_hint = ft.Text("Активних повідомлень з відомим напрямком немає.", size=12,
                                   color=theme.TEXT_MUTED)
        self._title_text = ft.Text("Карта руху загроз", size=15 if self._fullscreen else 14,
                                   weight=ft.FontWeight.W_600, color=theme.TEXT_SECONDARY, expand=True)
        self._overview_button = ft.IconButton(
            icon=ft.Icons.SWAP_HORIZ_ROUNDED, icon_size=22, icon_color=theme.TEXT_SECONDARY,
            tooltip="Показати всю Україну", on_click=lambda _: self.toggle_overview())
        self._mode_selector = ft.SegmentedButton(
            segments=[ft.Segment(value=m.value, label=ft.Text(MODE_LABELS[m], size=12, max_lines=1,
                                                              overflow=ft.TextOverflow.ELLIPSIS)) for m in MapMode],
            selected={self._mode.value}, allow_empty_selection=False, allow_multiple_selection=False,
            show_selected_icon=False, on_change=self._handle_mode_change, expand=True)

        if self._fullscreen:
            back = ft.IconButton(icon=ft.Icons.ARROW_BACK_ROUNDED, icon_color=theme.TEXT_PRIMARY, tooltip="Назад",
                                 on_click=lambda _: self._on_close() if self._on_close else None)
            super().__init__(expand=True, bgcolor=_FRAME_BG, content=ft.Column(expand=True, spacing=0, controls=[
                ft.Row(spacing=4, controls=[back, self._title_text, self._overview_button]),
                self._frame,
                ft.Container(padding=8, content=ft.Column(spacing=2, tight=True, controls=[
                    self._empty_hint, ft.Row(controls=[self._mode_selector])])),
            ]))
        else:
            super().__init__(
                padding=CARD_PADDING, border_radius=theme.RADIUS_LG, bgcolor=theme.SURFACE_ELEVATED,
                border=ft.border.all(1, theme.BORDER), shadow=theme.elevation_shadow(),
                content=ft.Column(spacing=10, controls=[
                    ft.Row(controls=[self._title_text]), self._frame,
                    ft.Row(controls=[self._mode_selector]), self._empty_hint]))
        self._size_frame()
        self._update_empty_hint()

    # --- WebView lifecycle ------------------------------------------------

    def did_mount(self) -> None:
        if self.page is None:
            return
        if self.page.platform not in _SUPPORTED:
            self._frame.content = ft.Text("Карта доступна лише в мобільному застосунку.", color=theme.TEXT_MUTED,
                                          text_align=ft.TextAlign.CENTER)
            self._frame.update()
            return
        if not self._fullscreen and self.page.width:
            self.resize(float(self.page.width))
        # Flutter builds a new platform view every time this control is put back on screen: start the handshake again.
        self._ready, self._sent = False, None
        if self.webview is None:
            self.webview = WebView(url="about:blank", bgcolor=_FRAME_BG, expand=True,
                                   on_page_ended=self._handle_page_ended,
                                   on_console_message=self._handle_console,
                                   on_web_resource_error=self._handle_resource_error)
            self._frame.content = self.webview
            self._frame.update()

    def will_unmount(self) -> None:
        self._ready, self._sent = False, None

    def _handle_page_ended(self, e) -> None:
        # flet-webview 0.1.0 starts with JavaScript OFF: enable it on the blank page, then load the map.
        if self.webview is not None and str(e.data or "").startswith("about:blank"):
            self._ready, self._sent = False, None
            self.webview.enable_javascript = True
            self.webview.load_file(str(PAGE_PATH))

    def _handle_resource_error(self, e) -> None:
        # Satellite tile failures are handled inside the page; only report, never replace the map.
        print(f"[map] web resource error: {e.data}")

    def _handle_console(self, e) -> None:
        text = e.message or ""
        if not text.startswith(MESSAGE_PREFIX):
            return
        try:
            message = json.loads(text[len(MESSAGE_PREFIX):])
            kind = message["t"]
            if kind == "ready":
                self._ready, self._sent = True, None
                self._push()
            elif kind == "camera" and self._fullscreen:
                self._camera = (float(message["lng"]), float(message["lat"]), float(message["zoom"]))
            elif kind == "open" and not self._fullscreen and self._on_open_fullscreen:
                self._on_open_fullscreen()
            elif kind == "tap" and self._fullscreen:
                self._handle_tap(float(message["lat"]), float(message["lon"]), message.get("id"))
            elif kind == "error":
                print(f"[map] {message.get('msg')}")
        except (ValueError, KeyError, TypeError) as exc:
            print(f"[map] bad message from page: {exc}")

    def _handle_tap(self, lat: float, lon: float, movement_id: Optional[str]) -> None:
        """A movement icon wins; else a district of a selected oblast; else the oblast."""
        if movement_id is not None:
            for movement in self._movements:
                if movement.id == movement_id:
                    if self._on_movement_tap:
                        self._on_movement_tap(movement)
                    return
        point = project_lat_lon_exact(lat, lon)
        region = region_at_point(point)
        if region is None:
            return
        cropped = bool(self._selected_regions) and not self._overview
        if cropped and region not in self._selected_regions:
            return
        if cropped and self._mode is not MapMode.SATELLITE and self._on_district_tap:
            name = district_at_point(region, point)
            if name is not None:
                self._on_district_tap(region, name)
                return
        if self._on_region_tap:
            self._on_region_tap(region)

    # --- State sent to the page -------------------------------------------

    def _world_bounds(self) -> list[list[float]]:
        """The whole drawn country (not the padded viewBox). It is also the zoom floor of the page: a selection only
        decides where the camera starts, it never limits how far the user may zoom out."""
        xs = [x for rings in REGION_RINGS.values() for ring in rings for x, _ in ring]
        ys = [y for rings in REGION_RINGS.values() for ring in rings for _, y in ring]
        box = (min(xs), min(ys), max(xs), max(ys))
        return [_lonlat((box[0], box[3])), _lonlat((box[2], box[1]))]

    def _default_bounds(self) -> list[list[float]]:
        if self._overview or not self._selected_regions:
            return self._world_bounds()
        box = regions_bounding_box(self._selected_regions)
        mx, my = (box[2] - box[0]) * _CROP_MARGIN, (box[3] - box[1]) * _CROP_MARGIN
        return [_lonlat((box[0] - mx, box[3] + my)), _lonlat((box[2] + mx, box[1] - my))]

    def focus_target(self) -> Optional[dict]:
        """What the focus button flies to: ``{"kind": "oblast" | "district", "ids": [...]}`` or ``None``.

        The ids are the real selection (oblast names as in ``Region.value``, district keys ``<oblast>|<raion>``);
        the page looks their outlines up in its bundled geodata. The most recently changed kind wins; when that one
        is empty the other is used, and with no selection at all there is no target.
        """
        found = {"oblast": sorted(r.value for r in self._selected_regions),
                 "district": [k for k in self._selected_districts if district_from_key(k) is not None]}
        for kind in (("district", "oblast") if self._focus_kind == "district" else ("oblast", "district")):
            if found[kind]:
                return {"kind": kind, "ids": found[kind]}
        return None

    def _movement_states(self) -> list[dict]:
        out = []
        for m in self._movements:
            if not m.has_any_location:
                continue
            start = m.origin_point or (None if m.has_direction else m.destination_point)
            end = m.destination_point if m.has_direction else None
            out.append({
                "id": m.id,
                "icon": Path(icon_for_movement(m)).stem,
                "from": _lonlat(start) if start else None,
                "to": _lonlat(end) if end else None,
                "hist": [_lonlat(p) for p in m.position_history],
                "count": m.group_count,
                "color": color_for_movement(m),
                "size": round(MAP_ICON_BASE_PX * self._icon_percent / 100 * _size_multiplier(m), 1),
                "fromName": (m.origin_settlement or m.origin_name or "") if m.origin_point else
                            (m.destination_settlement or m.destination_name or ""),
                "toName": m.destination_settlement or m.destination_name or "",
                "off": [0, 0],
            })
        # Targets reported at the same place are fanned out on screen (display only; positions are not changed).
        groups: dict[tuple, list[dict]] = {}
        for item in out:
            a, b = item["from"] or item["to"], item["to"] or item["from"]
            groups.setdefault((round((a[0] + b[0]) / 2, 2), round((a[1] + b[1]) / 2, 2)), []).append(item)
        for items in groups.values():
            if len(items) > 1:
                for i, item in enumerate(items):
                    angle = 2 * math.pi * i / len(items)
                    item["off"] = [round(34 * math.cos(angle)), round(34 * math.sin(angle))]
        return out

    def _corridor_labels(self) -> list[list]:
        """Settlements passed by each route (from the bundled dataset), labelled at every zoom."""
        labels: dict[tuple, list] = {}
        current: dict[tuple, list] = {}
        for m in self._movements:
            if not m.has_direction:
                continue
            key = (m.origin_point, m.destination_point)
            found = self._corridors.get(key)
            if found is None:
                found = [[s.lon, s.lat, s.name] for s in corridor_settlements(
                    load_settlements(), unproject_to_lat_lon(key[0]), unproject_to_lat_lon(key[1]))]
            current[key] = found
            for item in found:
                labels[tuple(item)] = item
        self._corridors = current
        return list(labels.values())

    def state(self) -> dict:
        return {
            "fullscreen": self._fullscreen,
            "mode": self._mode.value,
            "overview": self._overview,
            "selected": sorted(r.value for r in self._selected_regions),
            "bounds": self._default_bounds(),
            "worldBounds": self._world_bounds(),
            "districts": list(self._selected_districts),
            "focus": self.focus_target(),
            "movements": self._movement_states(),
            "corridor": self._corridor_labels(),
            "orange": [{"k": f"{r.value}|{n}", "strong": level == "toward"}
                       for (r, n), level in sorted(self._orange_districts.items(), key=lambda i: (i[0][0].value, i[0][1]))],
            "areas": {r.value: level for r, level in sorted(self._area_levels.items(), key=lambda i: i[0].value)},
            "textScale": self._text_percent / 100,
            "buttonScale": self._element_percent / 100,
            "camera": list(self._camera) if self._camera else None,
        }

    def _push(self) -> None:
        if not self._ready or self._suspended or self.webview is None or self.webview.page is None:
            return
        state = self.state()
        # The camera only matters for a freshly loaded page; a change of it alone is not a reason to send.
        signature = json.dumps({k: v for k, v in state.items() if k != "camera"}, sort_keys=True)
        if signature == self._sent:
            return
        if self._sent is not None:
            state["camera"] = None
        self._sent = signature
        self.webview.run_javascript(f"window.AirMap.apply({json.dumps(state)});")

    # --- Public API -------------------------------------------------------

    @property
    def map_mode(self) -> MapMode:
        return self._mode

    @property
    def overview_active(self) -> bool:
        return self._overview

    @property
    def selected_regions(self) -> set[Region]:
        return set(self._selected_regions)

    @property
    def card_height(self) -> Optional[float]:
        return self._card_height

    def suspend(self) -> None:
        self._suspended = True

    def resume(self) -> None:
        self._suspended = False
        self._push()

    def update_movements(self, movements: list[ThreatMovement]) -> None:
        self._movements = list(movements)
        hint_before = self._empty_hint.visible
        self._update_empty_hint()
        if self._empty_hint.visible != hint_before and self._empty_hint.page is not None:
            self._empty_hint.update()
        self._push()

    def set_selected_regions(self, regions: set[Region]) -> None:
        if set(regions) != self._selected_regions:
            self._selected_regions = set(regions)
            if self._selected_regions:
                self._focus_kind = "oblast"
            self._camera = None
            self._push()

    def set_selected_districts(self, keys) -> None:
        """The selected districts (``DistrictRef.key``). They only decide what the focus button flies to; unlike the
        oblast selection they neither crop nor dim the map, and they never move the camera by themselves."""
        keys = tuple(dict.fromkeys(k for k in keys if district_from_key(k) is not None))
        if keys != self._selected_districts:
            self._selected_districts = keys
            if keys:
                self._focus_kind = "district"
            self._push()

    def set_orange_districts(self, states: dict[tuple[Region, str], str]) -> None:
        self._orange_districts = dict(states)
        self._push()

    def set_area_levels(self, levels: dict[Region, str]) -> None:
        self._area_levels = dict(levels)
        self._push()

    def set_ui_prefs(self, prefs: UiPrefs) -> None:
        self._icon_percent = prefs.movement_icon_percent
        self._text_percent = prefs.text_size_percent
        self._element_percent = getattr(prefs, "element_size_percent", 100)
        self._push()

    def toggle_overview(self) -> None:
        self.set_overview(not self._overview)

    def set_overview(self, active: bool) -> None:
        if bool(active) == self._overview:
            return
        self._overview = bool(active)
        self._camera = None
        self._style_overview_button()
        self._push()

    def set_map_mode(self, mode: MapMode) -> None:
        mode = MapMode(mode)
        if mode is self._mode:
            return
        self._mode = mode
        self._mode_selector.selected = {mode.value}
        if self._mode_selector.page is not None:
            self._mode_selector.update()
        self._push()

    def resize(self, page_width: float) -> None:
        self._page_width = page_width
        self._size_frame(update=True)

    def set_card_height(self, height: Optional[float]) -> None:
        if not self._fullscreen:
            self._card_height = None if height is None else max(120.0, float(height))
            self._size_frame(update=True)

    def export_view_state(self) -> dict:
        return {"mode": self._mode, "overview": self._overview, "selected": set(self._selected_regions),
                "districts": self._selected_districts, "focus_kind": self._focus_kind}

    def restore_view_state(self, state: dict) -> None:
        self._mode = MapMode(state.get("mode", self._mode))
        self._mode_selector.selected = {self._mode.value}
        self._overview = bool(state.get("overview", self._overview))
        self._selected_regions = set(state.get("selected", self._selected_regions))
        self._selected_districts = tuple(state.get("districts", self._selected_districts))
        self._focus_kind = state.get("focus_kind", self._focus_kind)
        self._style_overview_button()
        self._push()

    # --- Small chrome helpers ---------------------------------------------

    def _handle_mode_change(self, e) -> None:
        for value in e.control.selected or ():
            self.set_map_mode(MapMode(value))
            break

    def _style_overview_button(self) -> None:
        active = self._overview
        self._overview_button.icon_color = theme.ACCENT_BLUE if active else theme.TEXT_SECONDARY
        self._overview_button.tooltip = "Повернутися до обраних областей" if active else "Показати всю Україну"
        if self._overview_button.page is not None:
            self._overview_button.update()

    def _update_empty_hint(self) -> None:
        self._empty_hint.visible = not any(m.has_any_location for m in self._movements)

    def _size_frame(self, update: bool = False) -> None:
        if self._fullscreen:
            return
        width = max(240.0, self._page_width - 2 * PAGE_PADDING - 2 * CARD_PADDING)
        height = self._card_height or width * VIEWBOX_HEIGHT / VIEWBOX_WIDTH
        if (self._frame.width, self._frame.height) != (width, height):
            self._frame.width, self._frame.height = width, height
            if update and self._frame.page is not None:
                self._frame.update()

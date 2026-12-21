"""'Рух загроз' (Threat Movement) tab content.

Four blocks, top to bottom: the map card (map, with the Стандартна / Тактична / Супутник selector directly
under it), a scrollable list of all currently active movements, and a compact "Вибрати області" button that
opens Налаштування -> Області та райони (the one place the oblast selection is edited; the map above crops/zooms
to that selection). Every list entry comes straight from
:mod:`app.services.movement_parser` -- no prediction, no invented
routes; entries without a resolvable place simply aren't drawn on the
map but still appear in this list, since their type/time/channel/text
are still real, explicit information from the message.
"""

from __future__ import annotations

from typing import Callable, Optional

import flet as ft

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement
from app.models.ui_prefs import UiPrefs
from app.ui.components.icon_glyph import icon_glyph
from app.ui.components.icon_sizing import list_icon_px
from app.ui.components import map_tab_layout as layout
from app.ui.components.web_map import ThreatMap, OnMovementTapped, OnRegionTapped, movements_signature
from app.ui.components.ukraine_map import OnDistrictTapped
from app.ui.icon_assets import color_for_movement, icon_for_movement
from app.ui.text_scale import apply_text_scale
from app.ui.theme import colors as theme

_MAX_VISIBLE_ENTRIES = 100

OnSelectedRegionsChanged = Callable[[set[Region]], None]


class MovementView(ft.Column):
    """The 'Рух загроз' tab: map, active-messages list, then oblast picker."""

    def __init__(
        self,
        on_movement_tap: Optional[OnMovementTapped] = None,
        on_region_tap: Optional[OnRegionTapped] = None,
        on_district_tap: Optional[OnDistrictTapped] = None,
        on_selected_regions_changed: Optional[OnSelectedRegionsChanged] = None,
        on_open_fullscreen: Optional[Callable[[], None]] = None,
        on_choose_regions: Optional[Callable[[], None]] = None,
    ) -> None:
        """Build the tab shell; call :meth:`set_movements`/:meth:`set_selected_regions` to populate it.

        The map on this tab is a small PREVIEW when ``on_open_fullscreen`` is given: tapping it opens the dedicated
        full-screen map (see :mod:`app.ui.views.fullscreen_map_view`), which is built once, on first use, and then
        kept so its mode / zoom / position survive closing and reopening it.

        ``on_choose_regions``: the "Вибрати області" button was pressed (the app opens Налаштування -> Області та райони).
        """
        self.movement_map = ThreatMap(
            on_movement_tap=on_movement_tap,
            on_region_tap=on_region_tap,
            on_district_tap=on_district_tap,
            on_open_fullscreen=on_open_fullscreen,
        )
        self.fullscreen_map: Optional[ThreatMap] = None
        self._orange_states: dict = {}
        self._area_levels: dict = {}
        self._fullscreen_args = (on_movement_tap, on_region_tap, on_district_tap)
        self._prefs = UiPrefs()

        self._on_choose_regions = on_choose_regions
        self._page_height: float = 0.0
        self._inset_v: float = 0.0
        #: The list scrolls inside its card: many messages never push the blocks below them off the screen.
        self._list_column = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)
        self._empty_text = ft.Row(
            spacing=8,
            controls=[
                ft.Icon(ft.Icons.RADAR, size=16, color=theme.TEXT_MUTED),
                ft.Text(
                    "Активних повідомлень про рух загроз ще немає.",
                    size=12,
                    color=theme.TEXT_MUTED,
                ),
            ],
        )
        self._on_movement_tap = on_movement_tap
        self._on_selected_regions_changed = on_selected_regions_changed

        self._all_movements: list[ThreatMovement] = []
        self._list_signature: Optional[tuple] = None
        self._selected_regions: set[Region] = set()
        self._selected_districts: tuple[str, ...] = ()

        self._messages_card = ft.Container(
            padding=16,
            height=layout.DEFAULT_MESSAGES_H,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(
                spacing=8,
                expand=True,
                controls=[
                    ft.Text(
                        "Активні повідомлення",
                        size=14,
                        weight=ft.FontWeight.W_600,
                        color=theme.TEXT_SECONDARY,
                    ),
                    self._empty_text,
                    self._list_column,
                ],
            ),
        )
        # Same size/icon style as "Вибрати головну область" in Налаштування (height 48), but a dark fill (the same
        # SURFACE the list rows above use) so it does not stand out from the other map controls.
        self._choose_regions_button = ft.ElevatedButton(
            text="Вибрати області",
            icon=ft.Icons.MAP_ROUNDED,
            bgcolor=theme.SURFACE,
            color=ft.Colors.WHITE,
            expand=True,
            height=layout.AREA_BUTTON_H,
            on_click=self._handle_choose_regions,
        )
        self._regions_card = ft.Container(
            padding=ft.padding.symmetric(horizontal=theme.CARD_PADDING, vertical=layout.AREA_CARD_PAD_V),
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Row(controls=[self._choose_regions_button]),
        )

        super().__init__(
            spacing=12,
            expand=True,
            scroll=ft.ScrollMode.ADAPTIVE,
            controls=[self.movement_map, self._messages_card, self._regions_card],
        )

    def _handle_choose_regions(self, _: Optional[ft.ControlEvent] = None) -> None:
        if self._on_choose_regions is not None:
            self._on_choose_regions()

    # --- Layout -----------------------------------------------------------

    def resize(self, page_width: float, page_height: Optional[float] = None, inset_v: float = 0.0) -> None:
        """Size the blocks for the page: map frame and messages card get their share of the height, the area
        button keeps its own. Without a usable height the map sizes itself from the width, as before."""
        self.movement_map.resize(page_width)
        if not page_height or page_height <= 0:
            return
        self._page_height, self._inset_v = float(page_height), max(0.0, float(inset_v))
        heights = layout.tab_heights(self._page_height, self._inset_v)
        self.movement_map.set_card_height(heights.map_frame)
        self._relayout()

    def _map_card_height(self) -> float:
        """Real height of the map card right now: frame + chrome, plus the hint lines that are showing."""
        mm = self.movement_map
        frame = mm.card_height if mm.card_height is not None else 0.0
        extra = 0.0
        if not mm._empty_hint.visible:
            extra -= 16.0
        return frame + layout.MAP_CARD_CHROME + extra

    def _relayout(self) -> None:
        """Messages card = what the page has left under the map card (hint lines come and go without a redraw)."""
        if self._page_height <= 0 or self.movement_map.card_height is None:
            return
        height = layout.messages_height(self._page_height, self._inset_v, self._map_card_height())
        if height != self._messages_card.height:
            self._messages_card.height = height
            if self._messages_card.page is not None:
                self._messages_card.update()

    # --- Full-screen map --------------------------------------------------

    def build_fullscreen_map(self, on_close: Callable[[], None]) -> ThreatMap:
        """The full-screen map (created on first call, then reused so its zoom/pan/mode are preserved)."""
        if self.fullscreen_map is None:
            on_movement_tap, on_region_tap, on_district_tap = self._fullscreen_args
            fm = ThreatMap(
                on_movement_tap=on_movement_tap, on_region_tap=on_region_tap, on_district_tap=on_district_tap,
                fullscreen=True, on_close=on_close,
                start_suspended=True,   # not shown yet: collect the settings below and draw ONCE, in prepare_fullscreen
            )
            fm.set_ui_prefs(self._prefs)
            fm.restore_view_state(self.movement_map.export_view_state())   # first open: start as the card looks
            fm.update_movements(self._all_movements)
            fm.set_orange_districts(self._orange_states)
            fm.set_area_levels(self._area_levels)
            self.fullscreen_map = fm
        else:
            self.fullscreen_map._on_close = on_close
        return self.fullscreen_map

    def prepare_fullscreen(self, width: float = 0.0, height: float = 0.0) -> None:
        """Right before the page is shown: hand over today's selection and data. The WebView sizes itself."""
        fm = self.fullscreen_map
        if fm is None:
            return
        # The card map underneath is hidden by the full-screen page: stop redrawing it until the page is left.
        self.movement_map.suspend()
        fm.set_selected_regions(self._selected_regions)
        fm.set_selected_districts(self._selected_districts)
        fm.update_movements(self._all_movements)
        fm.resume()                   # the page receives all of the above once, when it reports ready

    def finish_fullscreen(self) -> None:
        """The page was left: show the card the map mode / overview the user chose there. Zoom stays on the page."""
        fm = self.fullscreen_map
        if fm is None:
            return
        fm.suspend()                  # closed: it must not keep redrawing for every threat event
        state = fm.export_view_state()
        self.movement_map.set_map_mode(state["mode"])
        self.movement_map.set_overview(state["overview"])
        self.movement_map.update_movements(self._all_movements)   # events that arrived while it was hidden
        self.movement_map.resume()
        self._relayout()                                          # the overview hint may have appeared / gone

    def apply_ui_prefs(self, prefs: UiPrefs) -> None:
        """Apply icon/text size preferences to the map, the active-messages list and its headings."""
        self._prefs = prefs
        self.movement_map.set_ui_prefs(prefs)
        if self.fullscreen_map is not None:
            self.fullscreen_map.set_ui_prefs(prefs)
        apply_text_scale(self._messages_card, prefs.text_size_percent)
        apply_text_scale(self._regions_card, prefs.text_size_percent)
        self._render()
        if self.page is not None:
            self.update()

    def set_orange_districts(self, states: dict) -> None:
        """Show the Orange per-district states on the card map and on the full-screen map (``{}`` clears them)."""
        self._orange_states = dict(states)
        self.movement_map.set_orange_districts(states)
        if self.fullscreen_map is not None:
            self.fullscreen_map.set_orange_districts(states)

    def set_area_levels(self, levels: dict) -> None:
        """Red / yellow oblast fills on both maps (``{}`` clears them)."""
        self._area_levels = dict(levels)
        self.movement_map.set_area_levels(levels)
        if self.fullscreen_map is not None:
            self.fullscreen_map.set_area_levels(levels)

    def set_movements(self, movements: list[ThreatMovement]) -> None:
        """Replace the currently displayed set of active movements."""
        self._all_movements = movements
        self._render()

    def set_selected_regions(self, regions: set[Region]) -> None:
        """Apply a selection loaded from storage (or cleared on reset) to the maps (it is edited in Налаштування)."""
        if regions == self._selected_regions:
            return
        self._selected_regions = set(regions)
        self.movement_map.set_selected_regions(self._selected_regions)
        if self.fullscreen_map is not None:
            self.fullscreen_map.set_selected_regions(self._selected_regions)

    def set_selected_districts(self, keys) -> None:
        """The districts chosen in Налаштування -> Області та райони. They only steer the focus button of the maps."""
        keys = tuple(keys)
        if keys == self._selected_districts:
            return
        self._selected_districts = keys
        self.movement_map.set_selected_districts(keys)
        if self.fullscreen_map is not None:
            self.fullscreen_map.set_selected_districts(keys)

    def _render(self) -> None:
        """Push the (always unfiltered) movement list to the map + side list."""
        self.movement_map.update_movements(self._all_movements)
        if self.fullscreen_map is not None:
            self.fullscreen_map.update_movements(self._all_movements)
        self._relayout()                      # the "no movement with a known direction" line may have appeared / gone

        ordered = sorted(self._all_movements, key=lambda m: m.received_at, reverse=True)[
            :_MAX_VISIBLE_ENTRIES
        ]
        # The side list is rebuilt (a row of controls per movement) only when what it shows changed.
        list_signature = (
            movements_signature(ordered), tuple(m.received_at for m in ordered),
            self._prefs.movement_icon_percent, self._prefs.text_size_percent,
        )
        if list_signature == self._list_signature:
            return
        self._list_signature = list_signature
        self._list_column.controls = [self._build_row(m) for m in ordered]
        self._empty_text.visible = len(ordered) == 0

        if self.page is not None:
            self._list_column.update()
            self._empty_text.update()

    def _build_row(self, movement: ThreatMovement) -> ft.Control:
        """One row in the side list: icon, time, channel, direction, tap to open."""
        icon_px = list_icon_px(self._prefs.movement_icon_percent)
        row = ft.Container(
            padding=10,
            border_radius=10,
            bgcolor=theme.SURFACE,
            ink=True,
            on_click=lambda e, m=movement: self._handle_tap(m),
            content=ft.Row(
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    icon_glyph(icon_for_movement(movement), color_for_movement(movement), size=icon_px),
                    ft.Column(
                        spacing=2,
                        expand=True,
                        controls=[
                            ft.Row(
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                controls=[
                                    ft.Text(
                                        movement.threat_type.label_uk,
                                        size=12,
                                        weight=ft.FontWeight.W_600,
                                        color=theme.TEXT_PRIMARY,
                                    ),
                                    ft.Text(
                                        f"{movement.received_at:%H:%M:%S}",
                                        size=10,
                                        color=theme.TEXT_MUTED,
                                    ),
                                ],
                            ),
                            ft.Text(
                                movement.short_description,
                                size=11,
                                color=theme.ACCENT_BLUE,
                            ),
                            ft.Text(
                                movement.channel_username,
                                size=10,
                                color=theme.TEXT_MUTED,
                            ),
                        ],
                    ),
                ],
            ),
        )
        apply_text_scale(row, self._prefs.text_size_percent)
        return row

    def _handle_tap(self, movement: ThreatMovement) -> None:
        if self._on_movement_tap is not None:
            self._on_movement_tap(movement)

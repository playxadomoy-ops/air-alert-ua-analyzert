"""'Огляд' (Overview) tab content -- the main dashboard screen.

Default layout, top to bottom (the user can re-order these five sections in
Налаштування -> Налаштування інтерфейсу; see ``app.models.ui_prefs``):
  1. the "тривога" status card (time + threat status + risk level/percentage),
  2. the tap-to-expand "Статистика" panel (active threats, last update),
  3. the real geographic Ukraine map,
  4. (below the fold, scrollable) the stats grid,
  5. a live feed of the most recently processed threat events.

The separate "Офіційна тривога" card is no longer shown here. That is a UI-only
removal: the official regional alert state is still received, stored in the
:class:`ThreatSnapshot` and used by notifications; only its Home card is gone
(the component itself remains in ``region_alert_card.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

import flet as ft

from app.models.alert_models import Region, RegionState, ThreatSnapshot
from app.models.channel_models import ChannelMessage
from app.ui.components.statistics_panel import StatisticsPanel
from app.ui.components.stats_panel import StatsPanel
from app.ui.components.threat_card import ThreatCard
from app.ui.components.ukraine_map import OnDistrictTapped, OnRegionTapped, UkraineMap
from app.models.ui_prefs import HOME_SECTIONS, UiPrefs
from app.ui.text_scale import apply_text_scale
from app.ui.theme import colors as theme

_MAX_VISIBLE_MESSAGES = 30
#: How many recent message keys are remembered for de-duplication (well above what the list shows).
_MAX_FEED_KEYS = 300


class OverviewView(ft.Column):
    """The main dashboard: alert status, server connection, map, stats, and feed."""

    def __init__(
        self,
        on_region_tap: Optional[OnRegionTapped] = None,
        on_district_tap: Optional[OnDistrictTapped] = None,
    ) -> None:
        """Build the full dashboard shell."""
        self.threat_card = ThreatCard()
        self.statistics_panel = StatisticsPanel()
        self.ukraine_map = UkraineMap(on_region_tap=on_region_tap, on_district_tap=on_district_tap)
        self.stats_panel = StatsPanel()
        self._messages_list = ft.ListView(spacing=6, height=260, auto_scroll=True)
        self._feed_keys: dict[str, None] = {}
        self._messages_empty = ft.Row(
            spacing=8,
            controls=[
                ft.Icon(ft.Icons.MARK_CHAT_UNREAD_OUTLINED, size=16, color=theme.TEXT_MUTED),
                ft.Text(
                    "Повідомлень ще немає. Вони з'являться тут, щойно сервер "
                    "почне надсилати оброблені події.",
                    size=12,
                    color=theme.TEXT_MUTED,
                ),
            ],
        )

        self._messages_card = ft.Container(
            padding=16,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(
                spacing=8,
                controls=[
                    ft.Text(
                        "Останні повідомлення",
                        size=14,
                        weight=ft.FontWeight.W_600,
                        color=theme.TEXT_SECONDARY,
                    ),
                    self._messages_empty,
                    self._messages_list,
                ],
            ),
        )
        #: Section key -> its control. The order of the Home column is just a permutation of these five.
        self._sections: dict[str, ft.Control] = {
            "status": self.threat_card,
            "statistics": self.statistics_panel,
            "map": self.ukraine_map,
            "tiles": self.stats_panel,
            "messages": self._messages_card,
        }
        self._text_percent = 100
        self._element_percent = 100
        self._page_width = 360.0

        super().__init__(
            spacing=12,
            expand=True,
            scroll=ft.ScrollMode.ADAPTIVE,
            controls=[self._sections[key] for key in HOME_SECTIONS],
        )

    # --- Interface preferences -----------------------------------------

    @property
    def section_order(self) -> tuple[str, ...]:
        """The sections' current top-to-bottom order (keys of :data:`HOME_SECTIONS`)."""
        return tuple(key for control in self.controls for key, c in self._sections.items() if c is control)

    def apply_ui_prefs(self, prefs: UiPrefs) -> None:
        """Apply the persisted order and text size. Safe to call repeatedly; an invalid order is ignored."""
        order = prefs.home_section_order
        if set(order) == set(HOME_SECTIONS) and len(order) == len(HOME_SECTIONS):
            self.controls = [self._sections[key] for key in order]
        self._text_percent = prefs.text_size_percent
        self._element_percent = getattr(prefs, "element_size_percent", 100)
        for control in (self.threat_card, self.statistics_panel, self.stats_panel, self._messages_card):
            apply_text_scale(control, self._text_percent)
        # The text scale above resets every size to design size x percent; fit the numbers to their tiles again.
        self._apply_layout()
        if self.page is not None:
            self.update()

    def resize(self, page_width: float) -> None:
        """The page width changed (rotation, split screen, first layout): refit the numbers inside their cards."""
        self._page_width = float(page_width)
        self._apply_layout()
        if self.page is not None:
            self.update()

    def _apply_layout(self) -> None:
        self.threat_card.apply_layout(self._page_width, self._text_percent, self._element_percent)
        self.stats_panel.apply_layout(self._page_width, self._text_percent, self._element_percent)
        self.statistics_panel.apply_layout(self._page_width, self._text_percent)

    # --- Forwarded updates ---------------------------------------------

    def update_snapshot(self, snapshot: ThreatSnapshot) -> None:
        """Refresh the status card and the stats grid from a new snapshot."""
        self.threat_card.update_snapshot(snapshot)
        self.stats_panel.update_snapshot(snapshot)
        self.statistics_panel.update_snapshot(snapshot)

    def tick(self, now: datetime) -> None:
        """Advance the live clock on the alert card. Called every second."""
        self.threat_card.tick(now)

    def update_region_states(self, region_states: dict[Region, RegionState]) -> None:
        """Refresh the map's per-region colors."""
        self.ukraine_map.update_region_states(region_states)

    def add_message(self, message: ChannelMessage, key: Optional[str] = None) -> bool:
        """Append a newly analyzed message to the live feed.

        ``key`` identifies the message: a second call with a key already shown is ignored, so a replayed
        or re-announced server state never produces a duplicate row. Returns True if a row was added.
        """
        if key is not None:
            if key in self._feed_keys:
                return False
            self._feed_keys[key] = None
            while len(self._feed_keys) > _MAX_FEED_KEYS:
                self._feed_keys.pop(next(iter(self._feed_keys)))
        self._messages_empty.visible = False
        risk_note = (
            f"+{message.risk_contribution:.0f}" if message.risk_contribution > 0 else "0"
        )
        row = ft.Container(
            padding=10,
            border_radius=10,
            bgcolor=theme.SURFACE,
            content=ft.Column(
                spacing=2,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(
                                message.channel_username,
                                size=11,
                                color=theme.ACCENT_BLUE,
                                weight=ft.FontWeight.W_600,
                            ),
                            ft.Text(
                                f"{message.received_at:%H:%M:%S} · ризик {risk_note}",
                                size=10,
                                color=theme.TEXT_MUTED,
                            ),
                        ],
                    ),
                    ft.Text(message.text, size=12, color=theme.TEXT_PRIMARY, max_lines=3),
                ],
            ),
        )
        apply_text_scale(row, self._text_percent)
        self._messages_list.controls.append(row)
        if len(self._messages_list.controls) > _MAX_VISIBLE_MESSAGES:
            self._messages_list.controls.pop(0)
        if self.page is not None:
            self._messages_empty.update()
            self._messages_list.update()
        return True

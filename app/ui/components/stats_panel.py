"""Compact stat tiles under the map (active oblasts, messages)."""

from __future__ import annotations

import flet as ft

from app.models.alert_models import ThreatSnapshot
from app.ui.components import home_layout as hl
from app.ui.fit_text import fit_font_size
from app.ui.text_scale import remember_base_size
from app.ui.theme import colors as theme


class StatsPanel(ft.Container):
    """Two large stat tiles (active oblasts / messages), matching the reference design.

    The risk percentage lives only in the green card (ThreatCard) and the last-update time in the
    Statistics panel, so neither is repeated here.
    """

    def __init__(self) -> None:
        """Build the static shell of the stats tiles."""
        self._active_value = ft.Text(
            "0", size=30, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
        )
        self._messages_value = ft.Text(
            "0", size=30, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
        )
        self._messages_label = ft.Text("Повідомлень (сервер)", size=14, color=theme.TEXT_SECONDARY)
        self._tiles: list[ft.Container] = []
        self._page_width = 360.0
        self._text_percent = 100
        self._element_percent = 100

        self._tiles = [
            self._stat_tile(ft.Text("Активні області", size=14, color=theme.TEXT_SECONDARY), self._active_value),
            self._stat_tile(self._messages_label, self._messages_value),
        ]
        super().__init__(
            content=ft.Row(
                spacing=hl.STAT_TILE_SPACING,
                controls=self._tiles,
            ),
        )
        for value in (self._active_value, self._messages_value):
            remember_base_size(value)
        self._refit()

    def apply_layout(self, page_width: float, text_percent: int = 100, element_percent: int = 100) -> None:
        """Fit the two big counters to the tile width of a page ``page_width`` px wide (call after a resize or a
        text/element-size change; it always recomputes from the design size)."""
        self._page_width = float(page_width) if page_width else 360.0
        self._text_percent = text_percent
        self._element_percent = element_percent
        self._refit()
        if self.page is not None:
            self.update()

    def _refit(self) -> None:
        """Largest size <= the design size at which each counter fits its tile (no ``update()``)."""
        for value in (self._active_value, self._messages_value):
            value.size = hl.stat_tile_value_font(self._page_width, value.value or "0", text_percent=self._text_percent)
        pad_v = hl.STAT_TILE_PAD_V * hl.element_scale(self._element_percent)
        for tile in self._tiles:
            tile.padding = ft.padding.symmetric(horizontal=hl.STAT_TILE_PAD_H, vertical=pad_v)

    @staticmethod
    def _stat_tile(label_control: ft.Text, value_control: ft.Text) -> ft.Container:
        """Build one labeled stat tile."""
        return ft.Container(
            expand=True,
            padding=ft.padding.symmetric(horizontal=hl.STAT_TILE_PAD_H, vertical=hl.STAT_TILE_PAD_V),
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(spacing=2, controls=[label_control, value_control]),
        )

    def update_snapshot(self, snapshot: ThreatSnapshot) -> None:
        """Refresh the stat values from a new threat snapshot."""
        self._active_value.value = str(snapshot.active_regions_count)
        # Server count and device-local count are different numbers: label which one is shown.
        if snapshot.server_messages_processed is not None:
            self._messages_label.value = "Повідомлень (сервер)"
            self._messages_value.value = str(snapshot.server_messages_processed)
        else:
            self._messages_label.value = "Проаналізовано на пристрої"
            self._messages_value.value = str(snapshot.total_messages_analyzed)
        self._refit()  # a longer number must shrink to stay inside its tile
        if self.page is not None:
            self.update()

"""'Статистика' panel of the Overview screen (replaces the old user-facing 'сервер' row).

Visually follows the reference design: a rounded dark card with a small three-bar chart icon, the title
"Статистика" and a chevron. Tapping the card expands it to show live figures taken from the current
:class:`ThreatSnapshot` -- the number of active threats and the time of the last data update. Nothing here is
hard-coded: every value comes from the snapshot passed to :meth:`update_snapshot`.
"""

from __future__ import annotations

import flet as ft

from app.models.alert_models import ThreatSnapshot
from app.ui.components import home_layout as hl
from app.ui.text_scale import remember_base_size
from app.ui.theme import colors as theme

#: The three bars of the chart icon (reference: blue, light blue, amber; heights differ).
_BAR_COLORS = ("#1D6FF2", "#8CC4FF", "#F5B914")
_BAR_HEIGHTS = (18, 28, 22)


def _chart_icon() -> ft.Row:
    return ft.Row(
        spacing=3,
        height=30,
        vertical_alignment=ft.CrossAxisAlignment.END,
        controls=[
            ft.Container(width=8, height=h, bgcolor=c, border_radius=3)
            for c, h in zip(_BAR_COLORS, _BAR_HEIGHTS)
        ],
    )


class StatisticsPanel(ft.Container):
    """Tap-to-expand statistics card: active threats + last update time."""

    def __init__(self) -> None:
        self._expanded = False
        self._page_width = 360.0
        self._text_percent = 100
        # One line each, ellipsised as a last resort: a tile is only ~half of a phone's width.
        self._threats_value = ft.Text(
            "0", size=22, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
        )
        self._updated_value = ft.Text(
            "—", size=22, weight=ft.FontWeight.BOLD, color=theme.TEXT_PRIMARY, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS
        )
        self._chevron = ft.Icon(name=ft.Icons.CHEVRON_RIGHT_ROUNDED, size=28, color=theme.TEXT_SECONDARY)
        self._details = ft.Row(
            visible=False,
            spacing=hl.STATISTICS_TILE_SPACING,
            controls=[
                self._tile("Активні загрози", self._threats_value),
                self._tile("Оновлено", self._updated_value),
            ],
        )

        super().__init__(
            padding=ft.padding.symmetric(horizontal=hl.STATISTICS_PAD_H, vertical=14),
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            ink=True,
            animate=theme.ANIM_FAST,
            on_click=self._handle_tap,
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Row(
                                spacing=16,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                controls=[
                                    _chart_icon(),
                                    ft.Text(
                                        "Статистика",
                                        size=18,
                                        weight=ft.FontWeight.W_700,
                                        color=theme.TEXT_PRIMARY,
                                    ),
                                ],
                            ),
                            self._chevron,
                        ],
                    ),
                    self._details,
                ],
            ),
        )

        for value in (self._threats_value, self._updated_value):
            remember_base_size(value)
        self._refit()

    def apply_layout(self, page_width: float, text_percent: int = 100) -> None:
        """Fit the two values of the expanded panel to the tile width of a page ``page_width`` px wide."""
        self._page_width = float(page_width) if page_width else 360.0
        self._text_percent = text_percent
        self._refit()
        if self.page is not None:
            self.update()

    def _refit(self) -> None:
        for value in (self._threats_value, self._updated_value):
            value.size = hl.statistics_value_font(self._page_width, value.value or "0", text_percent=self._text_percent)

    @staticmethod
    def _tile(label: str, value: ft.Text) -> ft.Container:
        return ft.Container(
            expand=True,
            padding=hl.STATISTICS_TILE_PAD,
            border_radius=theme.RADIUS_MD,
            bgcolor=theme.SURFACE,
            content=ft.Column(
                spacing=2,
                controls=[ft.Text(label, size=12, color=theme.TEXT_SECONDARY), value],
            ),
        )

    def did_mount(self) -> None:
        self._refit()

    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        """Show/hide the figures and turn the chevron to match."""
        self._expanded = expanded
        self._details.visible = expanded
        self._chevron.name = ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED if expanded else ft.Icons.CHEVRON_RIGHT_ROUNDED
        if self.page is not None:
            self.update()

    def _handle_tap(self, _: ft.ControlEvent) -> None:
        self.set_expanded(not self._expanded)

    def update_snapshot(self, snapshot: ThreatSnapshot) -> None:
        """Refresh the figures from a new threat snapshot (real data only)."""
        self._threats_value.value = str(snapshot.active_threats_count)
        self._updated_value.value = f"{snapshot.last_update:%H:%M:%S}"
        self._refit()
        if self.page is not None:
            self.update()

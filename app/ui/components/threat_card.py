"""Main "тривога" status card at the top of the Overview tab.

Visually modeled on the project's reference design: a bordered clock-style
time readout on the left, and a glowing colored square with a short status
word (e.g. "Чисто") on the right. The clock ticks live every second
(:meth:`tick`, driven by main.py's background loop); the color, status
word, and meta line react to the current :class:`ThreatSnapshot`
(:meth:`update_snapshot`).
"""

from __future__ import annotations

from datetime import datetime

import flet as ft

from app.models.alert_models import ApiStatus, RiskLevel, ThreatSnapshot
from app.ui.components import home_layout as hl
from app.ui.fit_text import fit_font_size, longest_word
from app.ui.text_scale import remember_base_size, scaled_size
from app.ui.theme import colors as theme


#: Original size of the two coloured indicator tiles (the design the app had before the Nov 23 layout change).
#: The WIDTH is only an upper bound now: ``apply_layout`` shrinks the tiles and the clock together on a phone too
#: narrow for these sizes (see ``app.ui.components.home_layout``).
_SQUARE_W = hl.TILE_W
_SQUARE_H = hl.TILE_H

#: Phone width assumed until the real one is known (360 dp is the common small Android phone).
_DEFAULT_PAGE_WIDTH = 360.0


def format_risk_percent(risk_score: float) -> str:
    """The risk score exactly as the existing calculation gives it, as a whole-number percentage (``0%``)."""
    return f"{int(round(risk_score))}%"


class ThreatCard(ft.Container):
    """A card whose clock ticks live and whose color/status track the snapshot."""

    def __init__(self) -> None:
        """Build the static shell; call :meth:`tick`/:meth:`update_snapshot` to refresh it."""
        self._time_text = ft.Text(
            f"{datetime.now():%H:%M}",
            size=hl.CLOCK_FONT,
            weight=ft.FontWeight.BOLD,
            color=theme.TEXT_PRIMARY,
            style=ft.TextStyle(letter_spacing=hl.CLOCK_LETTER_SPACING),
            no_wrap=True,
        )
        self._time_box = ft.Container(
            padding=ft.padding.symmetric(horizontal=hl.CLOCK_PAD_H, vertical=hl.CLOCK_PAD_V),
            border_radius=16,
            border=ft.border.all(hl.CLOCK_BORDER, theme.BORDER),
            alignment=ft.alignment.center,
            content=self._time_text,
        )

        # --- Indicator 1: "Статус загрози" -- plain yes/no, independent
        # of the calculated risk score (see ThreatSnapshot.has_active_threat).
        # Same square design/glow/animation as Indicator 2, just a binary
        # green/red palette instead of the graduated risk-level one.
        self._threat_square = ft.Container(
            width=_SQUARE_W,
            height=_SQUARE_H,
            border_radius=18,
            bgcolor=theme.THREAT_STATUS_CLEAR_COLOR,
            animate=theme.ANIM_NORMAL,
        )
        self._threat_status_text = ft.Text(
            "Завантаження...",
            size=hl.STATUS_FONT,
            weight=ft.FontWeight.W_700,
            color=theme.TEXT_SECONDARY,
            text_align=ft.TextAlign.CENTER,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._threat_label = ft.Text(
            "статус загрози",
            size=10,
            weight=ft.FontWeight.W_600,
            color=theme.TEXT_MUTED,
            text_align=ft.TextAlign.CENTER,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        # --- Indicator 2: "Рівень ризику" -- the existing graduated
        # risk-level indicator (unchanged colors/behavior), just labeled.
        # The live risk percentage sits INSIDE the coloured square (large, white), with the status word
        # and the "рівень ризику" label underneath -- the only place the percentage is shown on Home.
        self._risk_percent_text = ft.Text(
            "0%",
            size=hl.PERCENT_FONT,
            weight=ft.FontWeight.W_800,
            color=theme.TEXT_PRIMARY,
            text_align=ft.TextAlign.CENTER,
            no_wrap=True,
        )
        self._square = ft.Container(
            width=_SQUARE_W,
            height=_SQUARE_H,
            border_radius=18,
            bgcolor=theme.RISK_COLORS[RiskLevel.NONE],
            alignment=ft.alignment.center,
            animate=theme.ANIM_NORMAL,
            content=self._risk_percent_text,
        )
        self._status_text = ft.Text(
            "Завантаження...",
            size=hl.STATUS_FONT,
            weight=ft.FontWeight.W_700,
            color=theme.TEXT_SECONDARY,
            text_align=ft.TextAlign.CENTER,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._risk_label = ft.Text(
            "рівень ризику",
            size=10,
            weight=ft.FontWeight.W_600,
            color=theme.TEXT_MUTED,
            text_align=ft.TextAlign.CENTER,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._meta_text = ft.Text("", size=11, color=theme.TEXT_MUTED)
        self._orange_banner = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=10, vertical=6),
            border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.15, theme.ORANGE_WARNING_COLOR),
            content=ft.Text(
                "",
                size=11,
                weight=ft.FontWeight.W_600,
                color=theme.ORANGE_WARNING_COLOR,
                max_lines=3,
            ),
        )
        self._warning_banner = ft.Container(
            visible=False,
            padding=ft.padding.symmetric(horizontal=10, vertical=6),
            border_radius=8,
            bgcolor=ft.Colors.with_opacity(0.15, theme.WARNING_COLOR),
            content=ft.Text(
                "",
                size=11,
                weight=ft.FontWeight.W_600,
                color=theme.WARNING_COLOR,
                max_lines=2,
            ),
        )

        # Layout (restored original design): the "тривога" title on its own line, then the clock box on the left and
        # the two indicator columns on the right -- exactly the arrangement of the reference screenshot.
        #
        # Root cause of the old overflow: the indicator columns had no fixed width, so each grew to its widest child
        # (a 15 px bold status word is ~130 px) and the row needed ~410 px inside a ~290 px card on a 360 dp phone.
        # Now every indicator column has a FIXED width (tile + a little slack) in which its text wraps, and
        # ``apply_layout`` picks all widths/font sizes so the row fits the card's real width.
        self._indicator_column_threat = ft.Column(
            width=_SQUARE_W + hl.COLUMN_EXTRA,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[self._threat_square, self._threat_status_text, self._threat_label],
        )
        self._indicator_column_risk = ft.Column(
            width=_SQUARE_W + hl.COLUMN_EXTRA,
            spacing=4,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[self._square, self._status_text, self._risk_label],
        )
        self._indicators_row = ft.Row(
            spacing=hl.INDICATOR_GAP,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[self._indicator_column_threat, self._indicator_column_risk],
        )
        super().__init__(
            padding=hl.STATUS_CARD_PADDING,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            animate=theme.ANIM_NORMAL,
            content=ft.Column(
                spacing=14,
                controls=[
                    ft.Text(
                        "тривога",
                        size=13,
                        weight=ft.FontWeight.W_600,
                        color=theme.TEXT_SECONDARY,
                    ),
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[self._time_box, self._indicators_row],
                    ),
                    self._warning_banner,
                    self._orange_banner,
                    self._meta_text,
                ],
            ),
        )
        # The design sizes are what a later text-size preference scales from, whatever ``apply_layout`` shrinks to.
        for text in (self._time_text, self._risk_percent_text, self._threat_status_text, self._status_text,
                     self._threat_label, self._risk_label):
            remember_base_size(text)
        self._page_width = _DEFAULT_PAGE_WIDTH
        self._text_percent = 100
        self._element_percent = 100
        self.apply_layout(self._page_width, self._text_percent, self._element_percent)

    # --- Responsive sizing ------------------------------------------------

    def apply_layout(self, page_width: float, text_percent: int = 100, element_percent: int = 100) -> None:
        """Fit the clock, the tiles and their numbers/words into the card on a page ``page_width`` px wide.

        Called when the page is (re)sized and after a text/element-size preference changes. Idempotent: it always
        recomputes from the design sizes, never from the previous result, so nothing drifts.
        """
        self._page_width = float(page_width) if page_width else _DEFAULT_PAGE_WIDTH
        self._text_percent = text_percent
        self._element_percent = element_percent
        self._refit()
        if self.page is not None:
            self.update()

    def _refit(self) -> None:
        """Recompute every size for the current width, preferences and displayed values (no ``update()``)."""
        inner = hl.card_inner_width(self._page_width, hl.STATUS_CARD_PADDING)
        m = hl.status_card_metrics(
            inner,
            text_percent=self._text_percent,
            element_percent=self._element_percent,
            clock_text=self._time_text.value or "00:00",
            status_text=max((self._status_text.value or "", self._threat_status_text.value or ""), key=len),
        )
        self._metrics = m
        self._time_text.size = m.clock_font
        self._time_box.padding = ft.padding.symmetric(horizontal=m.clock_pad_h, vertical=m.clock_pad_v)
        for tile in (self._square, self._threat_square):
            tile.width, tile.height = m.tile_w, m.tile_h
        for column in (self._indicator_column_threat, self._indicator_column_risk):
            column.width = m.column_w
        # The big percentage is fitted to ITS CURRENT VALUE ("0%" may stay large, "100%" shrinks to fit the tile).
        preferred_pct = scaled_size(hl.PERCENT_FONT, self._text_percent) * min(1.0, 0.6 + m.shrink * 0.4)
        self._risk_percent_text.size = fit_font_size(
            self._risk_percent_text.value or "0%", m.tile_w - 12, preferred_pct, weight="heavy"
        )
        for text in (self._status_text, self._threat_status_text):
            text.size = fit_font_size(
                longest_word(text.value or ""), m.column_w - 2, scaled_size(hl.STATUS_FONT, self._text_percent),
                weight="bold",
            )
        for text in (self._risk_label, self._threat_label):
            text.size = m.label_font

    @property
    def metrics(self) -> "hl.StatusCardMetrics":
        """The sizes currently applied (for tests and diagnostics)."""
        return self._metrics

    def set_orange_notice(self, text: str) -> None:
        """Show (or, with an empty string, hide) the informational Orange early-warning line under the indicators.

        This is NOT an official alert and never changes the red/green indicators above it.
        """
        self._orange_banner.visible = bool(text)
        self._orange_banner.content.value = text
        if self.page is not None:
            self._orange_banner.update()

    def did_mount(self) -> None:
        """Show the correct current time the instant the card is mounted."""
        self.tick(datetime.now())

    def tick(self, now: datetime) -> None:
        """Advance the live clock. Called every second from the background loop."""
        new_value = f"{now:%H:%M}"
        if self._time_text.value == new_value:
            return
        self._time_text.value = new_value
        if self.page is not None:
            self._time_text.update()

    def update_snapshot(self, snapshot: ThreatSnapshot) -> None:
        """Refresh the card's color, status word, and meta line from a new snapshot.

        Critically: if the official alerts.in.ua source failed
        (``ApiStatus.ERROR``) and nothing else (Telegram analysis)
        indicates danger either, this must NOT show the green "Чисто"
        all-clear -- that would be a false negative. It shows an explicit
        "Дані недоступні" warning instead.
        """
        api_unavailable = snapshot.api_status == ApiStatus.ERROR
        looks_clean = snapshot.overall_risk == RiskLevel.NONE

        if api_unavailable and looks_clean:
            # We have no real signal at all right now -- neither confirmed
            # clean nor confirmed dangerous. Never claim "Чисто" here.
            color = theme.WARNING_COLOR
            self._status_text.value = "Дані недоступні"
        else:
            color = theme.risk_color(snapshot.overall_risk)
            self._status_text.value = snapshot.overall_risk.short_label_uk

        self._status_text.color = color

        if api_unavailable:
            reason = snapshot.api_error_message or "невідома причина"
            self._warning_banner.visible = True
            self._warning_banner.content.value = f"⚠ alerts.in.ua недоступне: {reason}"
        else:
            self._warning_banner.visible = False

        # Two different counters must never share one label: the server's processed-message count, and
        # the messages analysed on this device (0 when the data comes from the server).
        if snapshot.server_messages_processed is not None:
            messages_part = f"Повідомлень сервера: {snapshot.server_messages_processed} · "
        elif snapshot.total_messages_analyzed > 0:
            messages_part = f"Проаналізовано на пристрої: {snapshot.total_messages_analyzed} · "
        else:
            messages_part = ""
        self._meta_text.value = (
            f"Активних областей: {snapshot.active_regions_count} · "
            f"{messages_part}"
            f"Дані: {snapshot.last_update:%H:%M:%S}"
        )

        self._risk_percent_text.value = format_risk_percent(snapshot.risk_score)
        self._square.bgcolor = color
        self._square.shadow = ft.BoxShadow(
            spread_radius=1,
            blur_radius=22,
            color=ft.Colors.with_opacity(0.55, color),
            offset=ft.Offset(0, 0),
        )
        self.border = ft.border.all(1, ft.Colors.with_opacity(0.4, color))

        # Indicator 1: plain "is there a threat right now" -- deliberately
        # NOT derived from `color`/risk level above (see ThreatSnapshot.
        # has_active_threat's docstring for why these can legitimately
        # disagree, e.g. a still-decaying risk score with no active event).
        threat_color = (
            theme.THREAT_STATUS_ACTIVE_COLOR
            if snapshot.has_active_threat
            else theme.THREAT_STATUS_CLEAR_COLOR
        )
        # With a server-provided status (potential / active / elevated / critical / all-clear / stale)
        # show its label; with none, or "none", keep the plain yes/no text exactly as before.
        if snapshot.threat_status_label and snapshot.threat_status not in ("", "none"):
            self._threat_status_text.value = snapshot.threat_status_label
        else:
            self._threat_status_text.value = "Активна загроза" if snapshot.has_active_threat else "Чисто"
        self._threat_status_text.color = threat_color
        self._threat_square.bgcolor = threat_color
        self._threat_square.shadow = ft.BoxShadow(
            spread_radius=1,
            blur_radius=22,
            color=ft.Colors.with_opacity(0.55, threat_color),
            offset=ft.Offset(0, 0),
        )

        # New words/numbers may be longer or shorter than before: fit them again before drawing.
        self._refit()
        if self.page is not None:
            self.update()

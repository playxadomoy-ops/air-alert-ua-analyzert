"""Official alert state of the user's selected oblast ("Тривога" / "Відбій" / "Немає даних").

Shows what has been *announced* for that oblast (as routed by the server from its regional Telegram
channels). It is deliberately a separate card from the analytical :class:`ThreatCard` (threat status and
risk level), and it never reads those fields: official alert, analytical status and risk level are three
different things and can disagree -- e.g. "Тривога" with analytical status "Активна загроза" and level
"Високий", or "Відбій" while tracked objects are still on the map.
"""

from __future__ import annotations

import flet as ft

from app.models.alert_models import ThreatSnapshot
from app.ui.theme import colors as theme

_STATE_COLORS = {
    "alert": theme.THREAT_STATUS_ACTIVE_COLOR,
    "clear": theme.THREAT_STATUS_CLEAR_COLOR,
}
_STALE_TEXT = "Дані застарілі — стан міг змінитися"


class RegionAlertCard(ft.Container):
    def __init__(self) -> None:
        self._title = ft.Text("Офіційна тривога", size=12, color=theme.TEXT_SECONDARY)
        self._region = ft.Text("", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self._state = ft.Text("Немає даних", size=22, weight=ft.FontWeight.BOLD, color=theme.TEXT_MUTED)
        self._updated = ft.Text("", size=11, color=theme.TEXT_MUTED)
        self._stale = ft.Text(_STALE_TEXT, size=11, color=theme.WARNING_COLOR, visible=False)
        self._nationwide = ft.Text("", size=11, color=theme.WARNING_COLOR, visible=False)
        super().__init__(
            padding=16,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            content=ft.Column(
                spacing=4,
                controls=[self._title, self._region, self._state, self._updated, self._stale, self._nationwide],
            ),
        )

    def update_snapshot(self, snapshot: ThreatSnapshot) -> None:
        self._region.value = snapshot.selected_region
        has_data = bool(snapshot.region_alert_state)
        if not has_data:
            self._state.value = "Немає даних"
            self._state.color = theme.TEXT_MUTED
            self._updated.value = "Очікування даних від сервера"
            self._stale.visible = False
            self._nationwide.visible = False
        else:
            self._state.value = snapshot.region_alert_label or "Немає даних"
            self._state.color = _STATE_COLORS.get(snapshot.region_alert_state, theme.TEXT_MUTED)
            stamp = snapshot.region_alert_updated_at
            self._updated.value = f"Оновлено: {stamp:%d.%m %H:%M:%S}" if stamp else "Оновлень ще не було"
            self._stale.visible = snapshot.region_alert_stale
            self._nationwide.visible = snapshot.nationwide_danger
            self._nationwide.value = "Загроза по всій Україні" if snapshot.nationwide_danger else ""
        if self.page is not None:
            self.update()

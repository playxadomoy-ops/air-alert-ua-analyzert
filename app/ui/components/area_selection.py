"""Settings -> "Області та райони": one search field for oblasts and districts, and the district checklist.

Holds no selection of its own: oblasts and districts are read and written through the callbacks.
"""

from __future__ import annotations

from typing import Callable

import flet as ft

from app.models.alert_models import Region
from app.models.orange_prefs import OrangePrefs
from app.services import area_search
from app.services import district_geo as geo
from app.ui.theme import colors as theme


def _checkbox(label: str, on_change) -> ft.Checkbox:
    return ft.Checkbox(label=label, label_style=ft.TextStyle(size=12, color=theme.TEXT_PRIMARY),
                       active_color=theme.ACCENT_PURPLE, on_change=on_change)


def _box(content: ft.Control, **kw) -> ft.Container:
    return ft.Container(border_radius=12, bgcolor=theme.SURFACE, padding=8, content=content, **kw)


class AreaSelection:
    def __init__(
        self,
        get_oblasts: Callable[[], list[str]],
        toggle_oblast: Callable[[Region, bool], None],
        get_prefs: Callable[[], OrangePrefs],
        set_districts: Callable[[list[str]], None],
    ) -> None:
        self._get_oblasts = get_oblasts
        self._toggle_oblast = toggle_oblast
        self._get_prefs = get_prefs
        self._set_districts = set_districts

        self.search_field = ft.TextField(
            hint_text="Пошук області або району", prefix_icon=ft.Icons.SEARCH_ROUNDED, text_size=13,
            border_color=theme.BORDER, focused_border_color=theme.ACCENT_PURPLE, color=theme.TEXT_PRIMARY,
            on_change=lambda _: self.show_results(),
        )
        self.results = ft.Column(scroll=ft.ScrollMode.AUTO, spacing=2)
        self._results_box = _box(self.results, height=220, visible=False)
        self.search_block = ft.Column(spacing=8, controls=[self.search_field, self._results_box])

        self.district_boxes: dict[str, ft.Checkbox] = {}
        rows: list[ft.Control] = []
        region = None
        for unit in area_search.raions():
            if unit.region != region:
                region = unit.region
                rows.append(ft.Text(region.value, size=11, weight=ft.FontWeight.W_700, color=theme.TEXT_SECONDARY))
            self.district_boxes[unit.key] = _checkbox(
                unit.name, lambda e, key=unit.key: self.toggle_district(key, bool(e.control.value)))
            rows.append(self.district_boxes[unit.key])

        self.selected = ft.Row(wrap=True, spacing=6, run_spacing=6)
        self.summary = ft.Text("", size=11, color=theme.TEXT_SECONDARY)
        self._off_hint = ft.Text(
            "Помаранчеві попередження вимкнено: вибір районів почне діяти, коли ви увімкнете їх нижче.",
            size=11, color=theme.WARNING_COLOR)
        self.clear_button = ft.OutlinedButton(text="Зняти всі райони", on_click=lambda _: self._set_districts([]))
        self.district_block = ft.Column(spacing=8, controls=[
            ft.Text("Райони для сповіщень", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
            ft.Text("Райони діють лише для помаранчевих попереджень. Офіційні тривоги надходять за областями. "
                    "Якщо обрано всю область, її райони вже охоплені попередженнями щодо області.",
                    size=11, color=theme.TEXT_MUTED),
            self._off_hint, self.summary, self.selected, ft.Row(controls=[self.clear_button]),
            _box(ft.ListView(spacing=2, controls=rows), height=260),
        ])
        self.refresh()

    def toggle_district(self, key: str, selected: bool) -> None:
        keys = [k for k in self._get_prefs().all_district_keys if k != key]
        self._set_districts(keys + [key] if selected else keys)

    def show_results(self) -> None:
        """Rebuild the result rows for the current query, with their current ticks."""
        query = (self.search_field.value or "").strip()
        oblasts, districts = set(self._get_oblasts()), set(self._get_prefs().all_district_keys)
        rows: list[ft.Control] = []
        for area in area_search.search(query):
            if area.district is None:
                box = _checkbox(area.label_uk, lambda e, r=area.region: self._toggle_oblast(r, bool(e.control.value)))
                box.value = area.region.value in oblasts
            else:
                box = _checkbox(area.label_uk,
                                lambda e, k=area.district.key: self.toggle_district(k, bool(e.control.value)))
                box.value = area.district.key in districts
            rows.append(box)
        self.results.controls = rows or [ft.Text("Нічого не знайдено", size=12, color=theme.TEXT_MUTED)]
        self._results_box.visible = bool(query)
        if self.search_block.page is not None:
            self.search_block.update()

    def refresh(self) -> None:
        """Reflect the current selection everywhere (checkboxes, removable chips, search results)."""
        prefs = self._get_prefs()
        keys = prefs.all_district_keys
        for key, box in self.district_boxes.items():
            box.value = key in keys
        units = [u for u in map(geo.district_from_key, keys) if u is not None]
        self.selected.controls = [
            ft.Chip(
                label=ft.Text(u.label_uk + (" · ваш район" if u.key == prefs.district_key else ""), size=11),
                delete_icon=ft.Icon(ft.Icons.CLOSE_ROUNDED, size=14),
                on_delete=lambda _, k=u.key: self.toggle_district(k, False),
            )
            for u in units
        ]
        self.summary.value = f"Обрано районів: {len(units)}" if units else "Райони не обрано."
        self.clear_button.disabled = not units
        self._off_hint.visible = not prefs.enabled
        if self.district_block.page is not None:
            self.district_block.update()
        self.show_results()

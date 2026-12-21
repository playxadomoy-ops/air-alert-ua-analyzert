"""Settings card for the optional Orange early-warning level.

One self-contained card: a master switch, the user's district, the three warning types and the three delivery
channels. Every change is saved at once (like the other notification switches) through ``on_changed``.

The card only edits :class:`~app.models.orange_prefs.OrangePrefs`. It has no connection to the official alert
settings, so nothing here can disable a red alert or another mandatory safety notification, and the card says so.
"""

from __future__ import annotations

import dataclasses
from typing import Callable, Optional

import flet as ft

from app.models.alert_models import Region
from app.models.orange_prefs import DISTANCE_CHOICES_KM, OrangePrefs
from app.services import district_geo as geo
from app.services.orange_warning import DISCLAIMER_UK, TITLE_UK
from app.ui.theme import colors as theme

OnOrangePrefsChanged = Callable[[OrangePrefs], None]

_NO_DISTRICT = "—"
DISTANCE_TITLE_UK = "Відстань реагування помаранчевого рівня"
DISTANCE_STANDARD_UK = "Стандартна (район 15 км, область 30 км)"
#: Why the voice switch cannot be turned on in this build (there is no speech engine in the app package).
VOICE_UNAVAILABLE_UK = ("Голосові оголошення потребують модуля мовлення, якого немає в цій збірці. "
                        "Перемикач стане доступним, коли його буде додано.")


def _switch(label_value: bool, on_change) -> ft.Switch:
    return ft.Switch(value=label_value, active_color=theme.ORANGE_WARNING_COLOR, on_change=on_change)


class OrangeSettingsCard(ft.Container):
    """The "Помаранчевий рівень" settings card."""

    def __init__(self, on_changed: Optional[OnOrangePrefsChanged] = None, voice_available: bool = False) -> None:
        self._on_changed = on_changed
        self._voice_available = voice_available
        self._prefs = OrangePrefs()
        self._enabled = _switch(False, self._handle_switch)
        self._nearby = _switch(True, self._handle_switch)
        self._toward_district = _switch(True, self._handle_switch)
        self._toward_oblast = _switch(True, self._handle_switch)
        self._push = _switch(True, self._handle_switch)
        self._sound = _switch(True, self._handle_switch)
        self._voice = _switch(False, self._handle_switch)
        self._voice.disabled = not voice_available

        # A button that opens a picker dialog (not a Dropdown): the same pattern the primary-oblast picker uses.
        self._district_button = ft.ElevatedButton(
            text="Обрати район", icon=ft.Icons.PLACE_ROUNDED, on_click=self._open_picker,
        )
        self._clear_district_button = ft.TextButton(
            text="Не вибирати район", on_click=lambda _: self.choose_district(""), visible=False,
        )
        self._distance_button = ft.ElevatedButton(
            text=DISTANCE_STANDARD_UK, icon=ft.Icons.SOCIAL_DISTANCE_ROUNDED, on_click=self._open_distance_picker,
        )
        self._picker: Optional[ft.AlertDialog] = None
        self._picker_step: tuple[str, list[ft.Control]] = ("", [])
        self._status_text = ft.Text("", size=11, color=theme.TEXT_MUTED)
        self._scope_hint = ft.Text("", size=11, color=theme.TEXT_MUTED)

        def row(title: str, description: str, switch: ft.Switch) -> ft.Control:
            return ft.Row(
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Column(
                        expand=True,
                        spacing=2,
                        controls=[
                            ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                            ft.Text(description, size=11, color=theme.TEXT_MUTED),
                        ],
                    ),
                    switch,
                ],
            )

        distance_box = ft.Column(spacing=6, controls=[
            ft.Text(DISTANCE_TITLE_UK, size=13, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
            ft.Text("Відстань до межі обраного району (або області, якщо район не обрано). Коли обрано відстань, "
                    "район замінює свою область. Якщо місце загрози невідоме або застаріле, діють стандартні правила.",
                    size=11, color=theme.TEXT_MUTED),
            ft.Row(controls=[self._distance_button], wrap=True),
        ])
        self._dependent_rows = [
            distance_box,
            row("Загроза поблизу", "Повітряну загрозу виявлено поблизу вашого району або вашої області.", self._nearby),
            row("Загроза рухається в бік району", "Лише коли повідомлення вказує маршрут або ціль у вашому районі.",
                self._toward_district),
            row("Загроза рухається в бік області", "Лише коли повідомлення вказує маршрут або ціль у вашій області.",
                self._toward_oblast),
            ft.Divider(height=1, color=theme.BORDER),
            ft.Text("Як повідомляти", size=13, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
            row("Сповіщення на екрані", "Короткий напис і рядок на головному екрані.", self._push),
            row("Звук", "Звуковий сигнал або вібрація.", self._sound),
            row("Голос", VOICE_UNAVAILABLE_UK if not voice_available else "Голосове оголошення.", self._voice),
        ]
        self._dependents_box = ft.Column(spacing=10, controls=self._dependent_rows)

        super().__init__(
            padding=16,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Row(spacing=8, controls=[
                        ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, size=20, color=theme.ORANGE_WARNING_COLOR),
                        ft.Text(TITLE_UK, size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_SECONDARY, expand=True),
                    ]),
                    ft.Text(
                        f"{DISCLAIMER_UK} Попередження з'являється лише тоді, коли є надійні географічні дані "
                        "(відоме місце або вказаний маршрут). Якщо даних недостатньо, загроза позначається як "
                        "«Не підтверджено», а не як попередження. Червоні тривоги та інші обов'язкові сповіщення "
                        "працюють завжди, незалежно від цих налаштувань.",
                        size=11,
                        color=theme.TEXT_MUTED,
                    ),
                    row("Помаранчеві попередження", "Вимкнено за замовчуванням. Увімкніть, щоб отримувати ранні попередження.",
                        self._enabled),
                    ft.Container(
                        padding=12, border_radius=theme.RADIUS_MD, bgcolor=theme.SURFACE,
                        content=ft.Column(spacing=8, controls=[
                            ft.Text("Ваш район", size=13, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
                            ft.Text("Оберіть область і район. Для Києва й Севастополя район — це місто. "
                                    "Без району діють лише попередження щодо області.", size=11, color=theme.TEXT_MUTED),
                            ft.Row(controls=[self._district_button, self._clear_district_button], wrap=True),
                            self._scope_hint,
                        ]),
                    ),
                    self._dependents_box,
                    self._status_text,
                ],
            ),
        )
        self._refresh()

    # --- Public API ----------------------------------------------------------

    @property
    def prefs(self) -> OrangePrefs:
        return self._prefs

    def set_prefs(self, prefs: OrangePrefs) -> None:
        """Show ``prefs`` (loaded from storage); does not call the change callback."""
        self._prefs = prefs
        self._refresh()
        if self.page is not None:
            self.update()

    def set_districts(self, keys: list[str]) -> None:
        """Save the district selection (own district included). Dropping the own district clears it."""
        known = [k for k in dict.fromkeys(keys) if geo.district_from_key(k) is not None]
        own = self._prefs.district_key if self._prefs.district_key in known else ""
        self._commit(dataclasses.replace(
            self._prefs, district_key=own, district_keys=tuple(k for k in known if k != own)))

    # --- Internals -------------------------------------------------------------

    def _refresh(self) -> None:
        p = self._prefs
        for switch, value in ((self._enabled, p.enabled), (self._nearby, p.nearby),
                              (self._toward_district, p.toward_district), (self._toward_oblast, p.toward_oblast),
                              (self._push, p.push), (self._sound, p.sound),
                              (self._voice, p.voice and self._voice_available)):
            switch.value = value
        unit = geo.district_from_key(p.district_key)
        self._district_button.text = f"Район: {unit.name}" if unit is not None else "Обрати район"
        self._clear_district_button.visible = unit is not None
        self._distance_button.text = f"{p.distance_km} км" if p.distance_km else DISTANCE_STANDARD_UK
        self._distance_button.disabled = not p.enabled
        for switch in (self._nearby, self._toward_district, self._toward_oblast, self._push, self._sound):
            switch.disabled = not p.enabled
        self._voice.disabled = not (p.enabled and self._voice_available)
        # A district-level warning needs a district; say so instead of leaving a dead switch.
        self._toward_district.disabled = not p.enabled or not p.all_district_keys
        self._scope_hint.value = (
            f"Обрано: {unit.label_uk}." if unit is not None
            else "Свій район не обрано." if p.all_district_keys
            else "Район не обрано: попередження щодо району вимкнено, щодо області діють.")
        self._status_text.value = ("Помаранчеві попередження увімкнено." if p.enabled
                                   else "Помаранчеві попередження вимкнено.")

    def _commit(self, prefs: OrangePrefs) -> None:
        self._prefs = prefs
        self._refresh()
        if self.page is not None:
            self.update()
        if self._on_changed is not None:
            self._on_changed(prefs)

    def _handle_switch(self, _: ft.ControlEvent) -> None:
        self._commit(dataclasses.replace(
            self._prefs,
            enabled=bool(self._enabled.value), nearby=bool(self._nearby.value),
            toward_district=bool(self._toward_district.value), toward_oblast=bool(self._toward_oblast.value),
            push=bool(self._push.value), sound=bool(self._sound.value),
            voice=bool(self._voice.value) and self._voice_available,
        ))

    # --- District picker (two steps: oblast, then district) ------------------------------------------

    def choose_district(self, key: str) -> None:
        """Save ``key`` as the user's district (``""`` = none) and close the picker. Unknown keys become ``""``."""
        unit = geo.district_from_key(key)
        self._close_picker()
        self._commit(dataclasses.replace(self._prefs, district_key=unit.key if unit is not None else ""))

    def choose_oblast(self, region: Region) -> None:
        """Step 1 done: Kyiv City / Sevastopol ARE the district (chosen at once); other oblasts show their raions."""
        units = geo.districts_of(region)
        if len(units) == 1 and units[0].is_city_unit:
            self.choose_district(units[0].key)
        else:
            self._show_picker(self._district_step(region))

    def choose_distance(self, km: int) -> None:
        """Save the reaction distance (0 = standard); values outside the offered list become standard."""
        self._close_picker()
        self._commit(dataclasses.replace(self._prefs, distance_km=km if km in DISTANCE_CHOICES_KM else 0))

    def _distance_step(self) -> tuple[str, list[ft.Control]]:
        return DISTANCE_TITLE_UK, [
            ft.TextButton(text=f"{km} км" if km else DISTANCE_STANDARD_UK,
                          on_click=lambda _, value=km: self.choose_distance(value))
            for km in (0, *DISTANCE_CHOICES_KM)
        ]

    def _open_distance_picker(self, _: Optional[ft.ControlEvent]) -> None:
        self._show_picker(self._distance_step())

    def _oblast_step(self) -> tuple[str, list[ft.Control]]:
        return "Оберіть область", [
            ft.TextButton(text=r.value, on_click=lambda _, region=r: self.choose_oblast(region)) for r in Region
        ]

    def _district_step(self, region: Region) -> tuple[str, list[ft.Control]]:
        rows: list[ft.Control] = [ft.TextButton(text="← Інша область", on_click=lambda _: self._show_picker(self._oblast_step()))]
        rows += [ft.TextButton(text=u.name, on_click=lambda _, key=u.key: self.choose_district(key))
                 for u in geo.districts_of(region)]
        return f"Оберіть район ({region.value})", rows

    def _open_picker(self, _: Optional[ft.ControlEvent]) -> None:
        self._show_picker(self._oblast_step())

    def _show_picker(self, step: tuple[str, list[ft.Control]]) -> None:
        title, rows = step
        self._picker_step = (title, rows)
        if self.page is None:
            return                                   # not on a page (tests): the step is still available above
        dialog = self._picker or ft.AlertDialog(modal=False)
        dialog.title = ft.Text(title, size=16)
        dialog.content = ft.Container(width=320, height=420, content=ft.Column(rows, scroll=ft.ScrollMode.AUTO, spacing=0))
        dialog.actions = [ft.TextButton(text="Скасувати", on_click=lambda _: self._close_picker())]
        if self._picker is None:
            self._picker = dialog
            self.page.open(dialog)
        else:
            dialog.update()

    def _close_picker(self) -> None:
        if self._picker is not None and self.page is not None:
            self.page.close(self._picker)
        self._picker = None

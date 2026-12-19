"""'Налаштування' (Settings) tab content.

Also owns the "Сповіщення за областями" (region-alert) checkbox picker --
edits the same AppSettings.watched_regions list as the "Рух загроз" tab's
oblast chips (see app/ui/views/movement_view.py); both write through the
same main.py persistence handler (_persist_selected_regions), so there is
exactly one place that saves this list no matter which screen the user
used to change it, and each screen's control reflects a change made on
the other via the existing set_selected_regions()/set_watched_regions()
push-back calls.

The screen has three sections only: Області та райони / Сповіщення / Інтерфейс. The alerts.in.ua token, the
update interval and the monitoring autostart flag are still part of ``AppSettings`` and are read by the app,
but this view no longer shows controls for them: it only carries their last loaded values along so that
saving never resets them.
"""

from __future__ import annotations

from typing import Callable, Optional

import flet as ft

from app.config import DEFAULTS
from app.models.alert_models import Region
from app.models.notification_options import SOUNDS, VIBRATION_PATTERNS, valid_sound, valid_vibration
from app.models.settings_models import AppSettings
from app.models.ui_prefs import (
    ELEMENT_SIZE_RANGE,
    GENERAL_ICON_RANGE,
    HOME_SECTION_LABELS,
    MOVEMENT_ICON_RANGE,
    TEXT_SIZE_RANGE,
    UiPrefs,
)
from app.ui.components import home_layout
from app.ui.components.icon_glyph import icon_glyph
from app.models.orange_prefs import OrangePrefs
from app.ui.components.icon_sizing import list_icon_px
from app.ui.components.orange_settings import OrangeSettingsCard
from app.ui.components.area_selection import AreaSelection
from app.ui.icon_assets import ICON_SHAHED_UAV
from app.ui.text_scale import scaled_size
from app.services.alert_service import DEFAULT_SELECTED_REGION
from app.services.app_version import APP_NAME, UNAVAILABLE_LABEL, AppVersion
from app.services.region_selection import Outcome, decide_selection_change
from app.ui.components.primary_region_dialog import build_primary_region_dialog
from app.ui.theme import colors as theme

OnSave = Callable[[AppSettings], None]
OnReset = Callable[[], None]
#: Same shape as movement_view.py's OnSelectedRegionsChanged -- both
#: views edit the same underlying AppSettings.watched_regions list, and
#: both changes flow through the same main.py persistence handler (see
#: module docstring below).
OnWatchedRegionsChanged = Callable[[set[Region]], None]
OnSelectedRegionChanged = Callable[[str], None]
#: (notifications_enabled, vibration_enabled, risk_change_alerts_enabled) -- the three notification switches are
#: persisted the moment they are flipped (a toggle that only took effect after a distant "Зберегти" button
#: would be easy to forget on a phone); main.py's handler saves them and applies them to the live app.
OnNotificationPrefsChanged = Callable[[bool, bool, bool], None]

#: The "critical alerts in silent mode" switch was flipped (bool), or its help button pressed ("dnd" / "notifications").
OnCriticalAlertsChanged = Callable[[bool], None]
OnCriticalAlertsAction = Callable[[str], None]
#: The interface preferences (icon/text sizes, Home order) changed or were reset: main.py persists and applies them.
OnUiPrefsChanged = Callable[[UiPrefs], None]
#: The Orange early-warning preferences changed (saved at once, like the notification switches).
OnOrangePrefsChanged = Callable[[OrangePrefs], None]

#: The only interface language the app is actually localized into: every label, message and log line in the
#: app is written in Ukrainian and there is no translation catalogue. See the "Мова та інтерфейс" card.
APP_LANGUAGE_NAME = "Українська"

TAB_REGIONS = "regions"
TAB_NOTIFICATIONS = "notifications"
TAB_INTERFACE = "interface"

#: (key, label, icon, selected icon) of the three buttons fixed at the bottom of the Settings screen.
#: Fill opacity of the bottom bar (slightly see-through, like Telegram's; it sits below the content, not over it).
NAV_BAR_OPACITY = 0.88

SETTINGS_TABS = (
    (TAB_REGIONS, "Області та райони", ft.Icons.MAP_OUTLINED, ft.Icons.MAP_ROUNDED),
    (TAB_NOTIFICATIONS, "Сповіщення", ft.Icons.NOTIFICATIONS_OUTLINED, ft.Icons.NOTIFICATIONS_ROUNDED),
    (TAB_INTERFACE, "Інтерфейс", ft.Icons.TUNE_OUTLINED, ft.Icons.TUNE_ROUNDED),
)


class SettingsView(ft.Column):
    """Editable form for all persisted application settings."""

    def __init__(
        self,
        on_save: OnSave,
        on_reset: OnReset,
        on_watched_regions_changed: Optional[OnWatchedRegionsChanged] = None,
        on_selected_region_changed: Optional[OnSelectedRegionChanged] = None,
        on_notification_prefs_changed: Optional[OnNotificationPrefsChanged] = None,
        on_critical_alerts_changed: Optional[OnCriticalAlertsChanged] = None,
        on_critical_alerts_action: Optional[OnCriticalAlertsAction] = None,
        on_ui_prefs_changed: Optional[OnUiPrefsChanged] = None,
        on_orange_prefs_changed: Optional[OnOrangePrefsChanged] = None,
        on_notification_options_changed: Optional[Callable[[str, str, bool], None]] = None,
        on_notification_action: Optional[Callable[[str], None]] = None,
        voice_available: bool = False,
    ) -> None:
        """Build the form; call :meth:`set_settings` to populate its values.

        ``on_notification_options_changed(sound, vibration_pattern, voice)`` fires when any of the three changes.
        ``on_notification_action(name)`` is one of ``preview_sound``, ``preview_vibration``, ``preview_voice``,
        ``request_permission``, ``open_notification_settings``, ``install_voice``, ``battery``.
        """
        self._on_save = on_save
        self._on_reset = on_reset
        self._on_watched_regions_changed = on_watched_regions_changed
        self._on_selected_region_changed = on_selected_region_changed
        self._on_notification_prefs_changed = on_notification_prefs_changed
        self._on_critical_alerts_changed = on_critical_alerts_changed
        self._on_critical_alerts_action = on_critical_alerts_action
        self._critical_action: Optional[str] = None
        self._on_ui_prefs_changed = on_ui_prefs_changed
        self._on_orange_prefs_changed = on_orange_prefs_changed
        self._on_notification_options_changed = on_notification_options_changed
        self._on_notification_action = on_notification_action
        self._system_action: Optional[str] = None
        self._orange_card = OrangeSettingsCard(on_changed=self._handle_orange_changed, voice_available=voice_available)
        #: Current interface preferences. Kept here so "Зберегти" (which rebuilds AppSettings from the form)
        #: carries them along instead of resetting them.
        self._ui_prefs: UiPrefs = UiPrefs()
        self._build_ui_pref_controls()

        # PRIMARY oblast ("головна область"): the one oblast whose risk the Home screen shows. Chosen with the
        # button below FROM the selected oblasts, and kept apart from them (the selected oblasts are the ones
        # that generate notifications). "" = never chosen -> the Kyiv Oblast default.
        self._current_selected_region: str = ""
        self._primary_button = ft.ElevatedButton(
            text="Вибрати головну область",
            icon=ft.Icons.STAR_ROUNDED,
            bgcolor=theme.ACCENT_BLUE,
            color=ft.Colors.WHITE,
            expand=True,
            height=48,
            on_click=self._handle_choose_primary,
        )
        self._primary_caption = ft.Text(
            "", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY
        )
        self._primary_hint = ft.Text("", size=11, color=theme.WARNING_COLOR, visible=False)
        #: A selection change that would remove the primary, waiting for the user's decision:
        #: ``(candidates, new selection, previous selection)``. Nothing is applied until they choose.
        self._pending_primary_choice: Optional[tuple[list[str], list[str], list[str]]] = None
        self._open_dialog_ref: Optional[ft.AlertDialog] = None

        # Values of settings that no longer have controls here (the Поведінка / Сервер / Джерела даних sections were
        # removed from the screen, not from the app). They are filled by set_settings() and written back unchanged by
        # _build_settings_from_form(), so saving the visible settings can never reset them.
        self._alerts_api_token: str = ""
        self._update_interval_seconds: int = DEFAULTS.UPDATE_INTERVAL_SECONDS
        self._auto_start_monitoring: bool = DEFAULTS.AUTO_START_MONITORING
        self._notifications_switch = ft.Switch(
            active_color=theme.ACCENT_BLUE, on_change=self._handle_notification_pref_change
        )
        self._vibration_switch = ft.Switch(
            active_color=theme.ACCENT_BLUE, on_change=self._handle_notification_pref_change
        )
        self._risk_change_switch = ft.Switch(
            active_color=theme.ACCENT_BLUE, on_change=self._handle_notification_pref_change
        )
        # Critical alerts in silent mode: OFF by default; the status line says exactly what Android has granted.
        self._critical_switch = ft.Switch(active_color=theme.ACCENT_BLUE, value=False,
                                          on_change=self._handle_critical_change)
        self._critical_status = ft.Text("", size=11, color=theme.TEXT_SECONDARY)
        self._critical_button = ft.TextButton("", visible=False, on_click=self._handle_critical_action)

        # Sound / vibration pattern / Ukrainian voice. Each applies at once (like the switches above) and each has a
        # "try it" button so the choice can be heard or felt before relying on it.
        self._sound_dropdown = ft.Dropdown(
            expand=True, dense=True, value=valid_sound(""),
            options=[ft.dropdown.Option(key, label) for key, label in SOUNDS],
            on_change=self._handle_notification_option_change,
        )
        self._sound_preview_button = ft.TextButton(
            "Прослухати", icon=ft.Icons.PLAY_ARROW_ROUNDED, on_click=lambda e: self._notification_action("preview_sound"))
        self._vibration_pattern_dropdown = ft.Dropdown(
            expand=True, dense=True, value=valid_vibration(""),
            options=[ft.dropdown.Option(key, label) for key, (label, _p) in VIBRATION_PATTERNS.items()],
            on_change=self._handle_notification_option_change,
        )
        self._vibration_preview_button = ft.TextButton(
            "Перевірити вібрацію", icon=ft.Icons.VIBRATION_ROUNDED,
            on_click=lambda e: self._notification_action("preview_vibration"))
        self._voice_switch = ft.Switch(active_color=theme.ACCENT_BLUE, value=False,
                                       on_change=self._handle_notification_option_change)
        self._voice_status = ft.Text("", size=11, color=theme.TEXT_SECONDARY)
        self._voice_preview_button = ft.TextButton(
            "Прослухати голос", icon=ft.Icons.RECORD_VOICE_OVER_ROUNDED,
            on_click=lambda e: self._notification_action("preview_voice"))
        self._voice_install_button = ft.TextButton(
            "Встановити український голос", visible=False,
            on_click=lambda e: self._notification_action("install_voice"))
        self._system_status = ft.Text("", size=11, color=theme.TEXT_SECONDARY)
        self._system_button = ft.TextButton("", visible=False, on_click=self._handle_system_action)
        self._background_status = ft.Text("", size=11, color=theme.TEXT_SECONDARY)
        self._background_button = ft.TextButton(
            "Налаштувати роботу у фоні", visible=False, on_click=lambda e: self._notification_action("battery"))

        # Oblast selection is edited here AND on the "Рух загроз" chips
        # (see module docstring) -- both write through the same
        # AppSettings.watched_regions list via the same main.py handler.
        self._current_watched_regions: list[str] = []
        self._region_checkboxes: dict[Region, ft.Checkbox] = {
            region: ft.Checkbox(
                label=region.value,
                label_style=ft.TextStyle(size=12, color=theme.TEXT_PRIMARY),
                active_color=theme.ACCENT_PURPLE,
                on_change=self._make_checkbox_toggle_handler(region),
            )
            for region in Region
        }

        # The Сповіщення section only SHOWS which oblasts its notifications cover (read from the same selection the
        # Області та райони section edits -- no second copy) and jumps there to change them.
        self._notify_scope_text = ft.Text("", size=12, color=theme.TEXT_SECONDARY)
        self._notify_scope_button = ft.TextButton(
            "Змінити області", icon=ft.Icons.MAP_OUTLINED, on_click=lambda e: self.select_tab(TAB_REGIONS)
        )

        # Search over oblasts and districts, and the district list. Oblasts are the selection above (same rules);
        # districts are kept in the Orange preferences.
        self._areas = AreaSelection(
            get_oblasts=lambda: self._current_watched_regions,
            toggle_oblast=self._toggle_oblast,
            get_prefs=lambda: self._orange_card.prefs,
            set_districts=self._orange_card.set_districts,
        )

        regions_section = self._section(
            "Області",
            [
                ft.Row(controls=[self._primary_button]),
                self._primary_caption,
                ft.Text(
                    "Рівень ризику на головному екрані рахується лише для головної області: "
                    "загрози в інших областях його не змінюють, хіба що їхній маршрут веде в головну.",
                    size=11,
                    color=theme.TEXT_MUTED,
                ),
                self._primary_hint,
                ft.Divider(height=1, color=theme.BORDER),
                ft.Text("Області для сповіщень", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ft.Text(
                    "Сповіщення надходять окремо для кожної обраної області, незалежно від головної. "
                    "Той самий вибір звужує карту на вкладці «Рух загроз».",
                    size=11,
                    color=theme.TEXT_MUTED,
                ),
                self._areas.search_block,
                ft.Row(
                    spacing=8,
                    run_spacing=8,
                    wrap=True,                       # two buttons may not fit one line with a large system font
                    controls=[
                        ft.OutlinedButton(text="Обрати всі", on_click=self._handle_select_all),
                        ft.OutlinedButton(text="Зняти всі", on_click=self._handle_clear_all),
                    ],
                ),
                ft.Container(
                    height=260,
                    border_radius=12,
                    bgcolor=theme.SURFACE,
                    padding=8,
                    content=ft.Column(
                        scroll=ft.ScrollMode.AUTO,
                        spacing=2,
                        controls=list(self._region_checkboxes.values()),
                    ),
                ),
                ft.Divider(height=1, color=theme.BORDER),
                self._areas.district_block,
            ],
        )
        notifications_section = self._section(
            "Сповіщення",
            [
                self._pref_row(
                    ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
                    "Сповіщення",
                    "Головний перемикач: вимкнення вимикає все нижче.",
                    self._notifications_switch,
                ),
                ft.Column(spacing=0, controls=[
                    ft.Text("Для яких областей", size=12, color=theme.TEXT_SECONDARY),
                    self._notify_scope_text,
                    self._notify_scope_button,
                ]),
                self._pref_row(
                    ft.Icons.VIBRATION_ROUNDED,
                    "Вібрація",
                    "Вібрувати, коли в обраній області починається тривога або з'являється загроза. "
                    "Працює лише на пристроях із вібромотором.",
                    self._vibration_switch,
                ),
                ft.Column(spacing=2, controls=[
                    ft.Text("Тип вібрації", size=12, color=theme.TEXT_SECONDARY),
                    ft.Row(controls=[self._vibration_pattern_dropdown]),      # fills the width: no fixed size to clip
                    self._vibration_preview_button,
                ]),
                ft.Column(spacing=2, controls=[
                    ft.Text("Звук сповіщення", size=12, color=theme.TEXT_SECONDARY),
                    ft.Row(controls=[self._sound_dropdown]),
                    self._sound_preview_button,
                    ft.Text("Звук і вібрацію відтворює Android за налаштуваннями каналу сповіщень: беззвучний режим "
                            "і «Не турбувати» їх вимкнуть, якщо не увімкнено критичні тривоги нижче.",
                            size=11, color=theme.TEXT_MUTED),
                ]),
                self._pref_row(
                    ft.Icons.RECORD_VOICE_OVER_ROUNDED,
                    "Голосові оголошення",
                    "Українською: «Увага! Повітряна тривога в …». Потрібен встановлений український голос "
                    "синтезатора мовлення Android.",
                    self._voice_switch,
                ),
                ft.Row(wrap=True, spacing=8, controls=[self._voice_preview_button, self._voice_install_button]),
                self._voice_status,
                ft.Divider(height=1, color=theme.BORDER),
                ft.Text("Дозволи Android", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                self._system_status,
                self._system_button,
                self._background_status,
                self._background_button,
                ft.Divider(height=1, color=theme.BORDER),
                self._pref_row(
                    ft.Icons.TRENDING_UP_ROUNDED,
                    "Зміна рівня загрози",
                    "Показувати повідомлення, коли рівень ризику головної області змінюється.",
                    self._risk_change_switch,
                ),
                self._pref_row(
                    ft.Icons.NOTIFICATIONS_ACTIVE_ROUNDED,
                    "Критичні тривоги в беззвучному режимі",
                    "Дозволяє сповіщенню про тривогу в обраній області звучати, коли телефон у беззвучному "
                    "режимі або «Не турбувати». Потребує вашого дозволу в налаштуваннях Android.",
                    self._critical_switch,
                ),
                ft.Row([self._critical_status], wrap=True),
                self._critical_button,
            ],
        )
        language_section = self._section(
            "Мова та інтерфейс",
            [
                self._pref_row(
                    ft.Icons.LANGUAGE_ROUNDED,
                    "Мова застосунку",
                    "Поки що доступна лише українська: увесь інтерфейс написано нею, "
                    "готових перекладів немає. Інші мови з'являться тут після додавання перекладу.",
                    ft.Text(APP_LANGUAGE_NAME, size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ),
            ],
        )
        # Three sections, each existing control placed in EXACTLY ONE of them. Every control instance is created
        # once (above / in __init__) and only its section's visibility is toggled, so a value switched in one
        # section is still there after visiting another: switching sections can never reset a setting.
        self._tab_bodies: dict[str, ft.Column] = {
            TAB_REGIONS: ft.Column(spacing=16, controls=[regions_section, self._orange_card]),
            TAB_NOTIFICATIONS: ft.Column(spacing=16, controls=[notifications_section]),
            TAB_INTERFACE: ft.Column(
                spacing=16,
                controls=[language_section, self._build_interface_card()],
            ),
        }
        self._active_tab = TAB_REGIONS
        self._tab_buttons: dict[str, ft.Container] = {}
        self._version_name = ft.Text(APP_NAME, size=11, color=theme.TEXT_MUTED, text_align=ft.TextAlign.CENTER)
        self._version_label = ft.Text(UNAVAILABLE_LABEL, size=11, color=theme.TEXT_MUTED, text_align=ft.TextAlign.CENTER)
        #: The very last thing in the scrolling content (not a settings section): the installed version and build.
        self._version_footer = ft.Container(
            alignment=ft.alignment.center, padding=ft.padding.only(top=8, bottom=16),
            content=ft.Column(spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                              controls=[self._version_name, self._version_label]),
        )
        self._content_scroller = ft.Column(
            spacing=16, expand=True, scroll=ft.ScrollMode.AUTO,
            controls=[*self._tab_bodies.values(), self._version_footer],
        )
        self._nav_bar = self._build_nav_bar()
        self._apply_active_tab()

        super().__init__(
            spacing=0,
            expand=True,
            controls=[
                ft.Container(expand=True, content=self._content_scroller),
                self._nav_bar,
            ],
        )
        self._refresh_primary_marks()
        self._refresh_notify_scope()

    # --- Bottom navigation between the three settings sections -----------------------------------------------------

    def _build_nav_bar(self) -> ft.Container:
        """Three compact buttons fixed at the bottom of THIS view only (never on Home, never app-wide navigation).

        Telegram-style: a light bar (semi-transparent fill, hairline top edge, no shadow, no blur -- blur is costly on
        low-end GPUs), small icon over a small label, and a soft rounded tint behind the active item. The row sits in a
        ``SafeArea`` (bottom/left/right only) INSIDE the bar's container, so the bar's own fill continues under the
        system gesture/navigation area while the buttons stay clear of it. The bar is content-sized and is NOT part of
        the scrolling column, so scrolling never moves it.
        """
        buttons: list[ft.Control] = []
        for key, label, icon, selected_icon in SETTINGS_TABS:
            button = ft.Container(
                expand=1,
                ink=True,
                border_radius=14,
                padding=ft.padding.symmetric(horizontal=4, vertical=4),
                tooltip=label,
                on_click=lambda e, k=key: self.select_tab(k),
                content=ft.Column(
                    spacing=1,
                    tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Icon(icon, size=20),
                        ft.Text(label, size=10.5, max_lines=2, text_align=ft.TextAlign.CENTER,
                                overflow=ft.TextOverflow.ELLIPSIS, weight=ft.FontWeight.W_600),
                    ],
                ),
            )
            button.data = {"key": key, "icon": icon, "selected_icon": selected_icon}
            self._tab_buttons[key] = button
            buttons.append(button)
        # NOT CrossAxisAlignment.STRETCH: this row sits in the NON-expanded bottom slot of a Column, where Flutter gives
        # it unbounded height, and "stretch" then forces an infinite height -> the whole Settings screen (content AND bar)
        # was not drawn at all. Reproduced in a real Flutter client with controlled experiments (see DIAGNOSTIC_REPORT.md):
        # only this alignment changed -> everything renders; with it restored -> blank screen.
        row = ft.Row(spacing=4, controls=buttons, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self._nav_row = row
        return ft.Container(
            padding=ft.padding.only(left=8, right=8, top=4, bottom=4),
            bgcolor=ft.Colors.with_opacity(NAV_BAR_OPACITY, theme.SURFACE),
            border=ft.border.only(top=ft.BorderSide(1, ft.Colors.with_opacity(0.6, theme.BORDER))),
            content=ft.SafeArea(content=row, top=False, left=True, right=True, bottom=True),
        )

    def _apply_active_tab(self) -> None:
        """Show the active section, hide the others, and mark the active button (colour, icon, tinted background)."""
        for key, body in self._tab_bodies.items():
            body.visible = key == self._active_tab
        for key, button in self._tab_buttons.items():
            selected = key == self._active_tab
            icon_control, text_control = button.content.controls
            icon_control.name = button.data["selected_icon"] if selected else button.data["icon"]
            icon_control.color = theme.ACCENT_BLUE if selected else theme.TEXT_SECONDARY
            text_control.color = theme.ACCENT_BLUE if selected else theme.TEXT_SECONDARY
            button.bgcolor = ft.Colors.with_opacity(0.16, theme.ACCENT_BLUE) if selected else None

    def set_app_version(self, version: Optional[AppVersion]) -> None:
        """Show the installed version and build in the footer (``None``: say it is unavailable)."""
        self._version_label.value = version.label if version is not None else UNAVAILABLE_LABEL
        if self._version_label.page is not None:
            self._version_label.update()

    @property
    def active_tab(self) -> str:
        return self._active_tab

    def select_tab(self, key: str) -> None:
        """Switch the visible section. Only visibility changes: no value is read, written or reset."""
        if key not in self._tab_bodies or key == self._active_tab:
            return
        self._active_tab = key
        self._apply_active_tab()
        if self.page is not None:
            self._content_scroller.update()
            self._nav_bar.update()
            try:
                self._content_scroller.scroll_to(offset=0, duration=0)    # a new section starts at its top
            except Exception:  # noqa: BLE001 - scrolling is cosmetic
                pass

    def open_regions(self) -> None:
        """Jump to Області та райони (used by the "Вибрати області" button on Рух загроз)."""
        self.select_tab(TAB_REGIONS)

    # --- Interface preferences ("Налаштування інтерфейсу") ------------------

    #: slider key -> (value label attribute, range spec). One table drives the three live handlers below.
    _UI_KEYS = {
        "movement_icon_percent": ("_movement_value", MOVEMENT_ICON_RANGE),
        "general_icon_percent": ("_general_value", GENERAL_ICON_RANGE),
        "text_size_percent": ("_text_value", TEXT_SIZE_RANGE),
        "element_size_percent": ("_element_value", ELEMENT_SIZE_RANGE),
    }

    def _build_ui_pref_controls(self) -> None:
        """Create the four size sliders, the preview and the Home-order list (``_refresh_ui_pref_controls`` fills in values)."""

        def slider(spec: tuple[int, int, int, int], key: str) -> ft.Slider:
            low, high, step, default = spec
            return ft.Slider(
                min=low,
                max=high,
                divisions=(high - low) // step,
                value=default,
                label="{value}%",
                active_color=theme.ACCENT_BLUE,
                on_change=lambda e, k=key: self._handle_ui_slider_live(k, e),
                on_change_end=lambda e, k=key: self._handle_ui_slider_commit(k, e),
            )

        self._movement_slider = slider(MOVEMENT_ICON_RANGE, "movement_icon_percent")
        self._general_slider = slider(GENERAL_ICON_RANGE, "general_icon_percent")
        self._text_slider = slider(TEXT_SIZE_RANGE, "text_size_percent")
        self._element_slider = slider(ELEMENT_SIZE_RANGE, "element_size_percent")
        self._movement_value = ft.Text("100%", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self._general_value = ft.Text("100%", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self._text_value = ft.Text("100%", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self._element_value = ft.Text("100%", size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY)
        self._order_column = ft.Column(spacing=4)
        self._build_preview()
        self._refresh_ui_pref_controls()

    # -- the card ---------------------------------------------------------

    def _build_interface_card(self) -> ft.Control:
        """The whole "Налаштування інтерфейсу" card: preview, three clearly separated groups, order, reset."""

        def group(icon: str, title: str, subtitle: str, rows: list[ft.Control]) -> ft.Control:
            return ft.Container(
                padding=12,
                border_radius=theme.RADIUS_MD,
                bgcolor=theme.SURFACE,
                content=ft.Column(
                    spacing=8,
                    controls=[
                        ft.Row(
                            spacing=8,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            controls=[
                                ft.Icon(icon, size=18, color=theme.ACCENT_BLUE),
                                ft.Text(title, size=14, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY),
                            ],
                        ),
                        ft.Text(subtitle, size=11, color=theme.TEXT_MUTED),
                        *rows,
                    ],
                ),
            )

        self._reset_ui_button = ft.TextButton(
            text="Повернути за замовчуванням",
            icon=ft.Icons.RESTORE_ROUNDED,
            on_click=self._handle_ui_prefs_reset,
        )
        return ft.Container(
            padding=16,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Text("Налаштування інтерфейсу", size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_SECONDARY),
                    ft.Text(
                        "Підлаштуйте вигляд застосунку під себе. Рухайте повзунки — зразок нижче змінюється одразу. "
                        "Усе зберігається автоматично й лишається після перезапуску. Цей екран налаштувань завжди "
                        "залишається у звичайному розмірі.",
                        size=11,
                        color=theme.TEXT_MUTED,
                    ),
                    self._reset_ui_button,
                    self._preview,
                    group(
                        ft.Icons.CATEGORY_ROUNDED,
                        "Значки",
                        "Розмір маленьких картинок-позначок.",
                        [
                            self._size_row(
                                "Значки руху",
                                "Шахеди, ракети й літаки на карті руху та в списку активних повідомлень.",
                                self._movement_value, self._movement_slider, MOVEMENT_ICON_RANGE,
                            ),
                            self._size_row(
                                "Інші значки",
                                "Значок статусу тривоги у вікні області.",
                                self._general_value, self._general_slider, GENERAL_ICON_RANGE,
                            ),
                        ],
                    ),
                    group(
                        ft.Icons.TEXT_FIELDS_ROUNDED,
                        "Текст",
                        "Розмір букв і цифр.",
                        [
                            self._size_row(
                                "Розмір тексту",
                                "Тексти та цифри на головному екрані й на екрані «Рух загроз».",
                                self._text_value, self._text_slider, TEXT_SIZE_RANGE,
                            ),
                        ],
                    ),
                    group(
                        ft.Icons.WIDGETS_ROUNDED,
                        "Елементи інтерфейсу",
                        "Розмір кнопок і кольорових плиток (не тексту й не значків).",
                        [
                            self._size_row(
                                "Розмір елементів",
                                "Висота кольорових індикаторів, відступи плиток і кнопки карти (+ та −). "
                                "Ширина підлаштовується під екран сама.",
                                self._element_value, self._element_slider, ELEMENT_SIZE_RANGE,
                            ),
                        ],
                    ),
                    group(
                        ft.Icons.SWAP_VERT_ROUNDED,
                        "Порядок блоків на головному екрані",
                        "Натискайте стрілки ▲ ▼ праворуч від блока, щоб підняти або опустити його. "
                        "Номер 1 — найвищий блок. Жоден блок не зникає, змінюється лише місце.",
                        [self._order_column],
                    ),
                ],
            ),
        )

    # -- the live preview -------------------------------------------------

    def _build_preview(self) -> None:
        """A small «Зразок» that shows the selected sizes with the app's real components, updated while dragging."""
        self._preview_tile_text = ft.Text("0%", weight=ft.FontWeight.W_800, color=theme.TEXT_PRIMARY, no_wrap=True)
        self._preview_tile = ft.Container(alignment=ft.alignment.center, border_radius=14,
                                          bgcolor=theme.THREAT_STATUS_CLEAR_COLOR, content=self._preview_tile_text)
        self._preview_icon_slot = ft.Container()
        self._preview_text = ft.Text("Шахед → Київ", color=theme.TEXT_PRIMARY, weight=ft.FontWeight.W_600)
        self._preview_sub = ft.Text("Приклад тексту повідомлення", color=theme.TEXT_SECONDARY)
        self._preview_button = ft.Container(alignment=ft.alignment.center, border_radius=19, bgcolor=theme.SURFACE_ELEVATED,
                                            border=ft.border.all(1, theme.BORDER),
                                            content=ft.Icon(ft.Icons.ADD_ROUNDED, color=theme.TEXT_PRIMARY))
        self._preview = ft.Container(
            padding=12,
            border_radius=theme.RADIUS_MD,
            bgcolor=theme.BACKGROUND,
            border=ft.border.all(1, theme.BORDER),
            content=ft.Column(
                spacing=8,
                controls=[
                    ft.Text("Зразок", size=11, weight=ft.FontWeight.W_700, color=theme.TEXT_MUTED),
                    ft.Row(
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            self._preview_tile,
                            self._preview_icon_slot,
                            ft.Column(spacing=2, expand=True, controls=[self._preview_text, self._preview_sub]),
                            self._preview_button,
                        ],
                    ),
                ],
            ),
        )

    def _update_preview(self, prefs: UiPrefs) -> None:
        """Re-draw the preview for ``prefs`` (sizes only; the settings screen itself is never scaled)."""
        elem = home_layout.element_scale(prefs.element_size_percent)
        self._preview_tile.width = 56
        self._preview_tile.height = round(home_layout.TILE_H * 0.7 * elem, 1)
        self._preview_tile_text.size = scaled_size(18, prefs.text_size_percent)
        self._preview_text.size = scaled_size(14, prefs.text_size_percent)
        self._preview_sub.size = scaled_size(11, prefs.text_size_percent)
        icon_px = list_icon_px(prefs.movement_icon_percent)
        self._preview_icon_slot.content = icon_glyph(ICON_SHAHED_UAV, theme.THREAT_ICON_UAV, size=icon_px)
        self._preview_icon_slot.width = icon_px
        self._preview_icon_slot.height = icon_px
        self._preview_button.width = round(38 * elem)
        self._preview_button.height = round(38 * elem)

    @staticmethod
    def _size_row(title: str, description: str, value_text: ft.Text, slider: ft.Slider,
                  spec: tuple[int, int, int, int] = (0, 0, 0, 100)) -> ft.Control:
        """One size setting: its name, what it changes, the current value, the slider and its range."""
        low, high = spec[0], spec[1]
        return ft.Column(
            spacing=0,
            controls=[
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    controls=[
                        ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY, expand=True),
                        value_text,
                    ],
                ),
                ft.Text(description, size=11, color=theme.TEXT_MUTED),
                slider,
                ft.Row(
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    controls=[
                        ft.Text(f"менше ({low}%)" if high else "", size=10, color=theme.TEXT_MUTED),
                        ft.Text("стандарт — 100%", size=10, color=theme.TEXT_MUTED),
                        ft.Text(f"більше ({high}%)" if high else "", size=10, color=theme.TEXT_MUTED),
                    ],
                ),
            ],
        )

    @staticmethod
    def _percent_label(value: int) -> str:
        """«120%», or «100% (стандарт)» when it is the default, so the current value is always readable."""
        return f"{value}% (стандарт)" if value == 100 else f"{value}%"

    def _refresh_ui_pref_controls(self) -> None:
        """Show the current preferences in the sliders, the preview and the order list (does not notify anyone)."""
        prefs = self._ui_prefs
        for slider, text, value in (
            (self._movement_slider, self._movement_value, prefs.movement_icon_percent),
            (self._general_slider, self._general_value, prefs.general_icon_percent),
            (self._text_slider, self._text_value, prefs.text_size_percent),
            (self._element_slider, self._element_value, prefs.element_size_percent),
        ):
            slider.value = value
            text.value = self._percent_label(value)
        self._update_preview(prefs)
        order = prefs.home_section_order
        rows: list[ft.Control] = []
        for index, key in enumerate(order):
            rows.append(
                ft.Container(
                    padding=ft.padding.symmetric(horizontal=10, vertical=2),
                    border_radius=theme.RADIUS_SM,
                    bgcolor=theme.SURFACE_ELEVATED,
                    content=ft.Row(
                        spacing=0,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[
                            ft.Text(f"{index + 1}. {HOME_SECTION_LABELS[key]}", size=13, color=theme.TEXT_PRIMARY,
                                    expand=True),
                            ft.IconButton(
                                icon=ft.Icons.KEYBOARD_ARROW_UP_ROUNDED,
                                icon_size=22,
                                tooltip="Підняти вище",
                                disabled=index == 0,
                                on_click=lambda e, k=key: self._move_section(k, -1),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED,
                                icon_size=22,
                                tooltip="Опустити нижче",
                                disabled=index == len(order) - 1,
                                on_click=lambda e, k=key: self._move_section(k, 1),
                            ),
                        ],
                    ),
                )
            )
        self._order_column.controls = rows

    @property
    def ui_prefs(self) -> UiPrefs:
        """The interface preferences currently shown in the form."""
        return self._ui_prefs

    def set_ui_prefs(self, prefs: UiPrefs) -> None:
        """Show ``prefs`` (pushed from storage / a reset); does not call the change callback."""
        self._ui_prefs = prefs
        self._refresh_ui_pref_controls()
        if self.page is not None:
            self._order_column.update()
            self._preview.update()
            for control in (self._movement_slider, self._general_slider, self._text_slider, self._element_slider,
                            self._movement_value, self._general_value, self._text_value, self._element_value):
                control.update()

    def _commit_ui_prefs(self, prefs: UiPrefs) -> None:
        """Take a user's change: show it and hand it to main.py to persist and apply."""
        self.set_ui_prefs(prefs)
        if self._on_ui_prefs_changed is not None:
            self._on_ui_prefs_changed(prefs)

    def _handle_ui_slider_live(self, key: str, e: ft.ControlEvent) -> None:
        """While dragging, the value label and the preview follow; nothing is applied to the app or saved yet."""
        attr, spec = self._UI_KEYS[key]
        text = getattr(self, attr)
        value = int(round(float(e.control.value)))
        text.value = self._percent_label(value)
        # The preview shows ALL four sliders as they are right now (validated like a commit would; never stored).
        self._update_preview(self._prefs_from_sliders(**{key: value}))
        if text.page is not None:
            text.update()
            self._preview.update()

    def _prefs_from_sliders(self, **override: int) -> UiPrefs:
        """The stored preferences with every size replaced by what its slider currently shows (``override`` wins)."""
        sliders = {"movement_icon_percent": self._movement_slider, "general_icon_percent": self._general_slider,
                   "text_size_percent": self._text_slider, "element_size_percent": self._element_slider}
        shown = {key: int(round(float(slider.value))) for key, slider in sliders.items()}
        return UiPrefs.from_dict({**self._ui_prefs.to_dict(), **shown, **override})

    def _handle_ui_slider_commit(self, key: str, e: ft.ControlEvent) -> None:
        """Dragging finished: validate the value (an out-of-range one falls back to default) and apply it."""
        value = int(round(float(e.control.value)))
        candidate = UiPrefs.from_dict({**self._ui_prefs.to_dict(), key: value})
        self._commit_ui_prefs(candidate)

    def _move_section(self, key: str, delta: int) -> None:
        self._commit_ui_prefs(self._ui_prefs.moved(key, delta))

    def _handle_ui_prefs_reset(self, _: ft.ControlEvent) -> None:
        """"Повернути за замовчуванням": the original sizes and the original Home order (nothing else is reset)."""
        self._commit_ui_prefs(UiPrefs())

    def _section(self, title: str, controls: list[ft.Control]) -> ft.Container:
        """Build one labeled settings section card."""
        return ft.Container(
            padding=16,
            border_radius=theme.RADIUS_LG,
            bgcolor=theme.SURFACE_ELEVATED,
            border=ft.border.all(1, theme.BORDER),
            shadow=theme.elevation_shadow(),
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Text(title, size=14, weight=ft.FontWeight.W_600, color=theme.TEXT_SECONDARY),
                    *controls,
                ],
            ),
        )

    @staticmethod
    def _pref_row(icon: str, title: str, description: str, trailing: ft.Control) -> ft.Container:
        """Icon + title + description on the left, the control on the right (>= 48dp tall touch target)."""
        return ft.Container(
            padding=ft.padding.symmetric(vertical=4),
            content=ft.Row(
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Icon(icon, size=22, color=theme.ACCENT_BLUE),
                    ft.Column(
                        expand=True,
                        spacing=2,
                        controls=[
                            ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                            ft.Text(description, size=11, color=theme.TEXT_MUTED),
                        ],
                    ),
                    trailing,
                ],
            ),
        )

    def _apply_notification_dependency(self) -> None:
        """The two sub-options do nothing while the master switch is off, so show them disabled."""
        master_on = bool(self._notifications_switch.value)
        vibration_on = master_on and bool(self._vibration_switch.value)
        self._vibration_switch.disabled = not master_on
        self._risk_change_switch.disabled = not master_on
        self._sound_dropdown.disabled = not master_on                # all of these do nothing while notifications are off
        self._voice_switch.disabled = not master_on
        self._vibration_pattern_dropdown.disabled = not vibration_on  # a pattern is meaningless with vibration off
        self._vibration_preview_button.disabled = not vibration_on
        self._refresh(self._vibration_switch, self._risk_change_switch, self._sound_dropdown, self._voice_switch,
                      self._vibration_pattern_dropdown, self._vibration_preview_button)

    def _handle_notification_pref_change(self, _: ft.ControlEvent) -> None:
        """A notification switch was flipped: grey out dependents and hand the new values to main.py to persist."""
        self._apply_notification_dependency()
        if self._on_notification_prefs_changed is not None:
            self._on_notification_prefs_changed(
                bool(self._notifications_switch.value),
                bool(self._vibration_switch.value),
                bool(self._risk_change_switch.value),
            )

    def _handle_notification_option_change(self, _: ft.ControlEvent) -> None:
        if self._on_notification_options_changed is not None:
            self._on_notification_options_changed(
                valid_sound(self._sound_dropdown.value),
                valid_vibration(self._vibration_pattern_dropdown.value),
                bool(self._voice_switch.value),
            )

    def _notification_action(self, name: str) -> None:
        if self._on_notification_action is not None:
            self._on_notification_action(name)

    def _handle_system_action(self, _: ft.ControlEvent) -> None:
        if self._system_action:
            self._notification_action(self._system_action)

    @staticmethod
    def _refresh(*controls: ft.Control) -> None:
        for control in controls:
            if control.page is not None:
                control.update()

    def set_system_notification_status(self, text: str, ok: bool, action: Optional[str], action_label: str) -> None:
        """What Android really allows for this app's notifications; ``action`` is the button that helps."""
        self._system_status.value = text
        self._system_status.color = theme.ACCENT_BLUE if ok else theme.TEXT_SECONDARY
        self._system_action = action
        self._system_button.text = action_label
        self._system_button.visible = bool(action)
        self._refresh(self._system_status, self._system_button)

    def set_voice_status(self, text: str, ok: bool, show_install: bool) -> None:
        self._voice_status.value = text
        self._voice_status.color = theme.ACCENT_BLUE if ok else theme.TEXT_SECONDARY
        self._voice_install_button.visible = show_install
        self._refresh(self._voice_status, self._voice_install_button)

    def set_background_status(self, text: str, ok: bool, show_button: bool) -> None:
        self._background_status.value = text
        self._background_status.color = theme.ACCENT_BLUE if ok else theme.TEXT_SECONDARY
        self._background_button.visible = show_button
        self._refresh(self._background_status, self._background_button)

    def _handle_critical_change(self, _: ft.ControlEvent) -> None:
        if self._on_critical_alerts_changed is not None:
            self._on_critical_alerts_changed(bool(self._critical_switch.value))

    def _handle_critical_action(self, _: ft.ControlEvent) -> None:
        if self._on_critical_alerts_action is not None and self._critical_action:
            self._on_critical_alerts_action(self._critical_action)

    def set_critical_alerts_status(self, status_text: str, ok: bool, action: Optional[str], action_label: str) -> None:
        """Show what Android has really granted (computed by app.services.critical_alerts.describe)."""
        self._critical_status.value = status_text
        self._critical_status.color = theme.ACCENT_BLUE if ok else theme.TEXT_SECONDARY
        self._critical_action = action
        self._critical_button.text = action_label
        self._critical_button.visible = bool(action)
        for control in (self._critical_status, self._critical_button):
            if control.page is not None:
                control.update()

    @property
    def orange_prefs(self) -> OrangePrefs:
        """The Orange early-warning preferences currently shown."""
        return self._orange_card.prefs

    def _handle_orange_changed(self, prefs: OrangePrefs) -> None:
        self._areas.refresh()
        if self._on_orange_prefs_changed is not None:
            self._on_orange_prefs_changed(prefs)

    def set_settings(self, settings: AppSettings) -> None:
        """Populate the form fields from a loaded :class:`AppSettings`."""
        self._orange_card.set_prefs(settings.orange_prefs)
        self._areas.refresh()
        self._alerts_api_token = settings.alerts_api_token
        self._update_interval_seconds = settings.update_interval_seconds
        self._auto_start_monitoring = settings.auto_start_monitoring
        self._notifications_switch.value = settings.notifications_enabled
        self._vibration_switch.value = settings.vibration_enabled
        self._critical_switch.value = settings.critical_alerts_silent_mode
        self._risk_change_switch.value = settings.risk_change_alerts_enabled
        self._sound_dropdown.value = valid_sound(settings.notification_sound)
        self._vibration_pattern_dropdown.value = valid_vibration(settings.vibration_pattern)
        self._voice_switch.value = bool(settings.voice_announcements_enabled)
        self._apply_notification_dependency()
        self._apply_watched_regions(list(settings.watched_regions))
        self.set_selected_region(settings.selected_region)
        self._ui_prefs = settings.ui_prefs
        self._refresh_ui_pref_controls()
        if self.page is not None:
            self.update()

    def set_selected_region(self, value: str) -> None:
        """Reflect the saved primary oblast ("" = never chosen, shown as the Kyiv Oblast default)."""
        self._current_selected_region = value or ""
        self._refresh_primary_marks()

    @property
    def primary_region(self) -> str:
        """The primary oblast as stored ("" = never chosen)."""
        return self._current_selected_region

    def _refresh_primary_marks(self) -> None:
        shown = self._current_selected_region or DEFAULT_SELECTED_REGION.value
        suffix = "" if self._current_selected_region else " (типово)"
        self._primary_caption.value = f"Головна область: {shown}{suffix}"
        for region, checkbox in self._region_checkboxes.items():
            checkbox.label = f"{region.value} · головна" if region.value == shown else region.value
        if self.page is not None:
            self._primary_caption.update()
            for checkbox in self._region_checkboxes.values():
                checkbox.update()

    def _show_primary_hint(self, text: str) -> None:
        self._primary_hint.value = text
        self._primary_hint.visible = bool(text)
        if self._primary_hint.page is not None:
            self._primary_hint.update()

    def _handle_choose_primary(self, _: Optional[ft.ControlEvent] = None) -> None:
        """'Вибрати головну область': pick ONE primary from the currently selected oblasts."""
        candidates = sorted(self._current_watched_regions)
        if not candidates:
            self._show_primary_hint("Спершу оберіть хоча б одну область зі списку нижче.")
            return
        self._show_primary_hint("")
        self._open_dialog(
            build_primary_region_dialog(
                candidates, self._current_selected_region or DEFAULT_SELECTED_REGION.value, self.choose_primary
            )
        )

    def choose_primary(self, value: str) -> None:
        """Make ``value`` the primary oblast. It must be one of the selected oblasts."""
        if value not in self._current_watched_regions:
            self._show_primary_hint("Головна область має бути серед обраних.")
            return
        self._show_primary_hint("")
        self._current_selected_region = value
        self._refresh_primary_marks()
        if self._on_selected_region_changed is not None:
            self._on_selected_region_changed(value)

    def _open_dialog(self, dialog: ft.AlertDialog) -> None:
        self._open_dialog_ref = dialog                   # also reachable without a page (tests, headless)
        if self.page is not None:
            self.page.open(dialog)

    # --- changing the selection while keeping the primary valid ---------------------------------

    def request_selection(self, new_regions: list[str]) -> bool:
        """Apply a new selection, never dropping the primary silently.

        Returns True when it was applied at once. If the change would remove the primary, nothing changes
        yet: the user must pick another selected oblast as primary (:meth:`resolve_primary_choice`) or
        cancel (:meth:`cancel_primary_choice`); if it is the only selected oblast it simply stays.
        """
        new = set(new_regions)
        decision = decide_selection_change(
            set(self._current_watched_regions), self._current_selected_region, new
        )
        if decision.outcome is Outcome.ACCEPT:
            self._apply_watched_regions(sorted(new))
            self._notify_watched_regions_changed()
            return True
        previous = list(self._current_watched_regions)
        self._apply_watched_regions(previous)               # revert the checkbox that was just toggled
        if decision.outcome is Outcome.REJECT:
            self._show_primary_hint(
                "Це головна область і єдина обрана. Спершу оберіть іншу область, "
                "потім знімайте цю."
            )
            return False
        self._show_primary_hint("")
        self._pending_primary_choice = (decision.candidates, sorted(new), previous)
        self._open_dialog(
            build_primary_region_dialog(
                decision.candidates,
                "",
                self.resolve_primary_choice,
                self.cancel_primary_choice,
                title="Оберіть нову головну область",
                explanation="Ви зняли головну область. Оберіть іншу серед обраних: "
                "без головної області рівень ризику не можна показати.",
                modal=True,
            )
        )
        return False

    def resolve_primary_choice(self, value: str) -> None:
        """The user picked the replacement primary: apply the pending removal and the new primary together."""
        pending, self._pending_primary_choice = self._pending_primary_choice, None
        if pending is None or value not in pending[0]:
            return
        _, new_selection, _ = pending
        self._current_selected_region = value
        self._apply_watched_regions(new_selection)
        self._refresh_primary_marks()
        if self._on_selected_region_changed is not None:
            self._on_selected_region_changed(value)
        self._notify_watched_regions_changed()

    def cancel_primary_choice(self) -> None:
        """The user cancelled: the selection (including the primary) stays exactly as it was."""
        self._pending_primary_choice = None

    def set_watched_regions(self, watched_regions: list[str]) -> None:
        """Record an oblast selection made elsewhere (the Рух загроз chips).

        Keeps this form's own Save button, and the region checkboxes
        here, from showing/persisting a stale value from the last full
        :meth:`set_settings` call after the other screen changes it.
        """
        self._apply_watched_regions(list(watched_regions))

    def _apply_watched_regions(self, watched_regions: list[str]) -> None:
        """Shared by set_settings/set_watched_regions: store + reflect in checkboxes."""
        known = {region.value for region in Region}
        # Only real oblasts are ever kept: a stale/unknown name must not reach ``Region(value)`` later on.
        self._current_watched_regions = [value for value in dict.fromkeys(watched_regions) if value in known]
        selected = set(self._current_watched_regions)
        for region, checkbox in self._region_checkboxes.items():
            checkbox.value = region.value in selected
            if self.page is not None:
                checkbox.update()
        self._refresh_notify_scope()
        self._areas.refresh()

    def notification_scope_text(self) -> str:
        """The sentence shown in the Сповіщення section about which oblasts notifications are sent for."""
        names = list(self._current_watched_regions)
        if not names:
            return "Області не обрано: сповіщення про тривоги не надходитимуть. Оберіть області у розділі «Області та райони»."
        shown = ", ".join(names[:3])
        extra = f" та ще {len(names) - 3}" if len(names) > 3 else ""
        return f"Обрано областей: {len(names)} — {shown}{extra}."

    def _refresh_notify_scope(self) -> None:
        """Keep the Сповіщення section's oblast summary in step with the selection (and warn when it is empty)."""
        empty = not self._current_watched_regions
        self._notify_scope_text.value = self.notification_scope_text()
        self._notify_scope_text.color = theme.WARNING_COLOR if empty else theme.TEXT_SECONDARY
        self._notify_scope_button.text = "Обрати області" if empty else "Змінити області"
        self._refresh(self._notify_scope_text, self._notify_scope_button)

    def _make_checkbox_toggle_handler(self, region: Region) -> Callable[[ft.ControlEvent], None]:
        """Build a change handler that flips one region's checkbox and re-applies the selection."""

        def handler(_: ft.ControlEvent) -> None:
            self._toggle_oblast(region, bool(self._region_checkboxes[region].value))

        return handler

    def _toggle_oblast(self, region: Region, selected: bool) -> None:
        current = set(self._current_watched_regions)
        if selected:
            current.add(region.value)
        else:
            current.discard(region.value)
        self.request_selection(sorted(current))

    def _handle_select_all(self, _: ft.ControlEvent) -> None:
        """Check every region -- 'Обрати всі'."""
        self.request_selection([region.value for region in Region])

    def _handle_clear_all(self, _: ft.ControlEvent) -> None:
        """Uncheck every region except the primary -- 'Зняти всі' (the primary is never dropped silently)."""
        primary = self._current_selected_region
        keep = [primary] if primary and primary in self._current_watched_regions else []
        self.request_selection(keep)

    def _notify_watched_regions_changed(self) -> None:
        """Forward the current selection to main.py's shared persistence handler."""
        if self._on_watched_regions_changed is not None:
            self._on_watched_regions_changed(
                {Region(value) for value in self._current_watched_regions}
            )

    def _build_settings_from_form(self) -> AppSettings:
        """Read every field's current value into a fresh :class:`AppSettings`."""
        try:
            interval = int(self._update_interval_seconds or DEFAULTS.UPDATE_INTERVAL_SECONDS)
        except (TypeError, ValueError):
            interval = DEFAULTS.UPDATE_INTERVAL_SECONDS
        interval = max(
            DEFAULTS.MIN_UPDATE_INTERVAL_SECONDS,
            min(DEFAULTS.MAX_UPDATE_INTERVAL_SECONDS, interval),
        )
        return AppSettings(
            alerts_api_token=(self._alerts_api_token or "").strip(),
            update_interval_seconds=interval,
            auto_start_monitoring=bool(self._auto_start_monitoring),
            notifications_enabled=bool(self._notifications_switch.value),
            vibration_enabled=bool(self._vibration_switch.value),
            risk_change_alerts_enabled=bool(self._risk_change_switch.value),
            watched_regions=list(self._current_watched_regions),
            critical_alerts_silent_mode=bool(self._critical_switch.value),
            notification_sound=valid_sound(self._sound_dropdown.value),
            vibration_pattern=valid_vibration(self._vibration_pattern_dropdown.value),
            voice_announcements_enabled=bool(self._voice_switch.value),
            selected_region=self._current_selected_region,
            ui_prefs=self._ui_prefs,
            orange_prefs=self._orange_card.prefs,
        )

    def _handle_save(self, _: ft.ControlEvent) -> None:
        """Validate the form and forward a new :class:`AppSettings` to save."""
        self._on_save(self._build_settings_from_form())

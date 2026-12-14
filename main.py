"""
Application entry point.

Startup contract (see project requirements about avoiding a white screen):
  1. ``main()`` builds and adds the *entire* UI to the page synchronously,
     using safe default/empty values everywhere.
  2. Only afterwards does it kick off an async initialization task
     (``page.run_task``) that loads persisted data and starts background
     services. Any failure there is caught, logged, and surfaced as a
     banner — it never leaves the user looking at a blank page.

Layout contract: this is an Android-first, single-column app (no desktop
side-by-side split). A small header (сповіщення toggle + ⚙ settings
shortcut) sits above the main content area, which is two swipeable
screens -- Огляд (threat status + alert map + recent messages) and Рух
загроз (threat movement map) -- switched by a left/right drag or the dot
indicator, no top tab bar. Tapping ⚙ replaces that area with a single
full-screen Налаштування view (server connection, alert source token,
update interval, behavior switches, and watched regions, all in one
place) until tapped again.

Note on architecture: this app does NOT connect to Telegram directly and
has no Telethon dependency. All Telegram monitoring/parsing happens in
the separate server application; this app only consumes the server's
already-processed data via app.services.server_client.ServerClient
(plain HTTP polling, see that module for why it avoids WebSockets too).
"""

from __future__ import annotations


import asyncio
import dataclasses
import os
import traceback
from pathlib import Path
from datetime import datetime, timedelta
from typing import Optional

import flet as ft


from app.models.alert_models import Region, RegionState, RiskLevel, ThreatSnapshot
from app.services import critical_alerts, notification_status, voice_feedback
from app.services.android_notifier import AndroidNotifier, VoiceState
from app.services.notification_center import NotificationPolicy
from app.services.notification_dispatcher import Effects, NotificationDispatcher
from app.services.region_selection import Outcome, decide_selection_change
from app.ui.components.primary_region_dialog import build_primary_region_dialog
from app.models.channel_models import ChannelMessage
from app.models.compass_models import CompassSnapshot
from app.models.movement_models import MAX_POSITION_HISTORY, ThreatMovement, ThreatType
from app.models.settings_models import AppSettings
from app.services.alert_service import AlertService
from app.services.compass_builder import build_compass_snapshot
from app.services.compass_sensor import CompassSensorService
from app.services.feed_events import feed_entry_for_event
from app.services.logger_service import LoggerService
from app.services.risk_analyzer import RiskAnalyzer
from app.services.server_client import ServerClient
from app.storage.local_storage import LocalStorage
from app.provisioning import load_provisioning
from app.storage.device_store import DeviceCredentialStore, GatewayUrlStore, PairedServerStore


from app.ukraine_geo import project_lat_lon


from app.models.orange_prefs import OrangePrefs
from app.models.ui_prefs import UiPrefs
from app.services.orange_coordinator import OrangeCoordinator
from app.services.orange_warning import assess as assess_geo
from app.ui.components.icon_glyph import icon_glyph
from app.ui.components.icon_sizing import general_icon_px, list_icon_px
from app.ui.icon_assets import (
    ICON_SIREN_ACTIVE,
    ICON_SIREN_CLEAR,
    color_for_movement,
    icon_for_movement,
)
from app.ui.theme import colors as theme
from app.ui.theme.colors import build_page_theme
from app.ui.views import fullscreen_map_view
from app.ui.views.movement_view import MovementView
from app.ui.views.overview_view import OverviewView
from app.ui.views.settings_view import SettingsView
from app.ui.views.threat_compass_view import ThreatCompassView



class _MutableInterval:
    """Tiny box so the background tick loop can see interval updates live."""

    seconds: int = 30


#: How long a "Рух загроз" entry stays on the map/list after its message
#: arrived. These are transient, time-sensitive alerts (a drone/missile in
#: flight), not a permanent log -- 2 hours comfortably covers the typical
#: flight time of a Shahed-type drone across Ukraine while still clearing
#: out stale entries automatically. Also used as a safety-net expiry for
#: server-sourced movements, in case a "destroyed"/"expired" event from
#: the server is ever missed by a poll.
_MOVEMENT_TTL_SECONDS = 2 * 60 * 60


async def main(page: ft.Page) -> None:
    """Flet entry point: build the UI, then asynchronously bring it to life."""
    try:
        _configure_page(page)

        # --- Dependency graph (constructor injection, no globals) ----------
        storage = LocalStorage(page)
        logger = LoggerService(storage)
        risk_analyzer = RiskAnalyzer()
        alert_service = AlertService(logger, risk_analyzer)
        device_store = DeviceCredentialStore(page)
        paired_store = PairedServerStore(page)
        server_client = ServerClient(logger, device_store, paired_store, provisioning=load_provisioning(),
                                     gateway_cache=GatewayUrlStore(page))

        interval_box = _MutableInterval()
        movements: list[ThreatMovement] = []
        settings_holder: list[AppSettings] = [AppSettings.default()]

        # --- UI shell, built and shown immediately --------------------------

        def _general_icon_px() -> int:
            return general_icon_px(settings_holder[0].ui_prefs.general_icon_percent)

        def handle_region_tap(region: Region) -> None:
            _show_region_info_dialog(
                page, region, alert_service.region_states.get(region), icon_px=_general_icon_px()
            )

        def handle_district_tap(region: Region, district_name: str) -> None:
            _show_district_info_dialog(
                page, region, district_name, alert_service.region_states.get(region), icon_px=_general_icon_px()
            )

        overview_view = OverviewView(
            on_region_tap=handle_region_tap,
            on_district_tap=handle_district_tap,
        )

        def handle_movement_tap(movement: ThreatMovement) -> None:
            # With the optional Orange level on, say how well the threat is located (or that it is unconfirmed).
            geo_note = (assess_geo(movement, datetime.now()).label_uk
                        if settings_holder[0].orange_prefs.enabled else None)
            _show_movement_dialog(page, movement, icon_px=list_icon_px(settings_holder[0].ui_prefs.movement_icon_percent),
                                  geo_note=geo_note)

        def handle_selected_regions_changed(regions: set[Region]) -> None:
            page.run_task(_persist_selected_regions, regions)

        def handle_map_regions_changed(regions: set[Region]) -> None:
            """The "Рух загроз" chips edit the same selected-oblast list as Налаштування, so the same rule applies:
            the primary oblast is never dropped silently. (Налаштування enforces it itself, before it calls
            ``handle_selected_regions_changed``.)"""
            primary = settings_holder[0].selected_region
            current = {r for r in settings_holder[0].watched_regions}
            new = {r.value for r in regions}
            decision = decide_selection_change(current, primary, new)
            if decision.outcome is Outcome.ACCEPT:
                handle_selected_regions_changed(regions)
                return
            revert = _watched_regions_from_settings(settings_holder[0])
            movement_view.set_selected_regions(revert)
            if decision.outcome is Outcome.REJECT:
                _show_snackbar(page, "Це головна область і єдина обрана. Спершу оберіть іншу в Налаштуваннях.")
                return

            def choose(value: str) -> None:
                handle_selected_region_changed(value)
                handle_selected_regions_changed(regions)

            page.open(
                build_primary_region_dialog(
                    decision.candidates, "", choose, lambda: None,
                    title="Оберіть нову головну область",
                    explanation="Ви зняли головну область. Оберіть іншу серед обраних.",
                    modal=True,
                )
            )

        def handle_selected_region_changed(value: str) -> None:
            page.run_task(_persist_selected_region, value)

        def handle_notification_prefs_changed(notifications: bool, vibration: bool, risk_change: bool) -> None:
            page.run_task(_persist_notification_prefs, notifications, vibration, risk_change)

        movement_view = MovementView(
            on_movement_tap=handle_movement_tap,
            on_region_tap=handle_region_tap,  # same info dialog as the Огляд map, per spec
            on_district_tap=handle_district_tap,  # same district dialog as the Огляд map, per spec
            on_selected_regions_changed=handle_map_regions_changed,
            on_open_fullscreen=lambda: fullscreen_map_view.open_fullscreen_map(page, movement_view),
            on_choose_regions=lambda: _open_regions_settings(),
        )

        def handle_view_pop(_: ft.ViewPopEvent) -> None:
            """Android's back button (or the arrow on the page): leave the full-screen map, back to the app."""
            fullscreen_map_view.close_fullscreen_map(page, movement_view)

        page.on_view_pop = handle_view_pop

        compass_view = ThreatCompassView()
        compass_view.set_snapshot(CompassSnapshot.empty())

        # Real hardware compass (Android only -- see compass_sensor.py's
        # module docstring). Constructing CompassSensorService here is
        # safe and trivial (it only sets plain Python attributes, no
        # JNI/Android access at all -- see its __init__). The actual
        # sensor work (import pyjnius, touch SensorManager, ...) is
        # deliberately NOT started here: it's scheduled to run only
        # AFTER the main UI has actually been shown (see
        # _start_compass_sensor_deferred, scheduled right after
        # page.update() below) so a failure there can never prevent the
        # app from starting in the first place.
        compass_sensor_service = CompassSensorService(log=logger.debug)

        def handle_save_settings(settings: AppSettings) -> None:
            page.run_task(_save_settings, settings)

        def handle_reset_settings() -> None:
            page.run_task(_reset_settings)

        def handle_ui_prefs_changed(prefs: UiPrefs) -> None:
            page.run_task(_persist_ui_prefs, prefs)

        def handle_orange_prefs_changed(prefs: OrangePrefs) -> None:
            page.run_task(_persist_orange_prefs, prefs)

        # --- Critical alerts in silent mode (see app/services/critical_alerts.py) ---------------------------
        # Off by default. The status shown is what Android has REALLY granted; nothing is claimed beyond that.
        def _on_voice_state(state: VoiceState) -> None:
            # Called from the Android TTS init thread: marshal to the UI loop.
            try:
                page.run_thread(lambda: _refresh_voice_status(state))
            except Exception:  # noqa: BLE001
                pass

        storage_dir = os.getenv("FLET_APP_STORAGE_DATA") or ""
        notifier = AndroidNotifier(
            log=lambda message: logger.warning(message), on_voice_state=_on_voice_state,
            crash_marker=Path(storage_dir) / "voice_start.marker" if storage_dir else None)
        critical_bridge = notifier                       # AndroidNotifier IS the critical bridge plus everything else

        def _refresh_voice_status(state: Optional[VoiceState] = None) -> None:
            try:
                text, ok, install = notification_status.describe_voice(
                    state if state is not None else (
                        notifier.voice_state if notifier.available and (
                            notifier.voice_state is not VoiceState.STARTING or notifier.voice_requested) else None))
                settings_view.set_voice_status(text, ok, install)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося оновити стан голосу: {exc}")

        def refresh_notification_status() -> None:
            """Re-read what Android really allows and show it (start, toggles, and every return from system screens)."""
            try:
                line = notification_status.describe_system(notifier.available, notifier.notifications_allowed())
                settings_view.set_system_notification_status(line.text, line.ok, line.action, line.action_label)
                text, ok, show = notification_status.describe_background(notifier.is_ignoring_battery_optimizations())
                settings_view.set_background_status(text, ok, show)
                if notifier.available and notifier.voice_state is not VoiceState.STARTING:
                    _refresh_voice_status(notifier.voice_state)
            except Exception as exc:  # noqa: BLE001 - never let a status refresh break the screen
                logger.error(f"Не вдалося оновити стан сповіщень: {exc}")

        async def _persist_notification_options(sound: str, pattern: str, voice: bool) -> None:
            try:
                updated = dataclasses.replace(
                    settings_holder[0], notification_sound=sound, vibration_pattern=pattern,
                    voice_announcements_enabled=voice)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                logger.info(f"Сповіщення: звук «{sound}», вібрація «{pattern}», голос "
                            f"{'увімкнено' if voice else 'вимкнено'}")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти параметри сповіщень: {exc}")

        def handle_notification_options_changed(sound: str, pattern: str, voice: bool) -> None:
            page.run_task(_persist_notification_options, sound, pattern, voice)
            if voice and notifier.available:
                notifier.start_voice()                   # find out NOW whether a Ukrainian voice exists
                _refresh_voice_status()

        async def _report_preview(accepted: bool) -> None:
            result = await voice_feedback.await_playback(notifier, accepted)
            _refresh_voice_status(notifier.voice_state)
            _show_snackbar(page, voice_feedback.MESSAGES_UK[result])

        def handle_notification_action(name: str) -> None:
            """Buttons in Settings. Each only opens a system screen / asks Android / plays a preview."""
            ok = True
            if name == "preview_sound":
                ok = dispatcher.preview_sound(settings_holder[0].notification_sound)
                if not ok:
                    _show_snackbar(page, "Звук вимкнено або недоступний на цьому пристрої.")
            elif name == "preview_vibration":
                ok = dispatcher.preview_vibration(settings_holder[0].vibration_pattern)
                if not ok:
                    _show_snackbar(page, "Не вдалося увімкнути вібрацію.")
            elif name == "preview_voice":
                if not notifier.available:
                    _show_snackbar(page, "Голосові оголошення доступні лише на Android.")
                elif notifier.speaking():
                    _show_snackbar(page, "Голос уже відтворюється.")
                elif not settings_holder[0].voice_announcements_enabled:
                    _show_snackbar(page, "Спочатку увімкніть голосові оголошення.")
                else:
                    notifier.clear_voice_suspension()      # an explicit tap is a deliberate retry
                    accepted = dispatcher.preview_voice()
                    _refresh_voice_status()
                    if notifier.voice_muted():
                        _show_snackbar(page, "Гучність сповіщень 0 (або беззвучний режим): голос не буде чути.")
                    else:
                        _show_snackbar(page, "Перевіряю голос…")
                        page.run_task(_report_preview, accepted)
            elif name == "request_permission":
                if not notifier.request_notification_permission():
                    ok = notifier.open_notification_settings()    # already asked / older Android: system screen
            elif name == "open_notification_settings":
                ok = notifier.open_notification_settings()
            elif name == "install_voice":
                ok = notifier.open_voice_install()
            elif name == "battery":
                ok = notifier.open_battery_settings()
            if not ok and name not in ("preview_sound", "preview_vibration"):
                _show_snackbar(page, "Не вдалося відкрити налаштування Android.")

        def refresh_critical_alerts_status() -> None:
            try:
                availability = critical_alerts.evaluate(critical_bridge.probe())
                ui = critical_alerts.describe(settings_holder[0].critical_alerts_silent_mode, availability)
                settings_view.set_critical_alerts_status(ui.status_text, ui.ok, ui.action, ui.action_label)
            except Exception as exc:  # noqa: BLE001 - never let a status refresh break the screen
                logger.error(f"Не вдалося оновити стан критичних тривог: {exc}")

        async def _persist_critical_alerts(enabled: bool) -> None:
            try:
                updated = dataclasses.replace(settings_holder[0], critical_alerts_silent_mode=enabled)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                refresh_critical_alerts_status()
                logger.info(f"Критичні тривоги в беззвучному режимі: {'увімкнено' if enabled else 'вимкнено'}")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти налаштування критичних тривог: {exc}")

        def handle_critical_alerts_changed(enabled: bool) -> None:
            page.run_task(_persist_critical_alerts, enabled)

        def handle_critical_alerts_action(action: str) -> None:
            # The user grants access in the system screen; we never grant or bypass anything ourselves.
            if action == "notifications" and critical_bridge.request_notification_permission():
                return                                   # Android's own dialog was shown; status refreshes on return
            opened = (critical_bridge.open_dnd_access_settings() if action == "dnd"
                      else critical_bridge.open_notification_settings())
            if not opened:
                _show_snackbar(page, "Не вдалося відкрити налаштування Android.")

        app_in_foreground = [True]

        def _on_app_lifecycle(e: ft.ControlEvent) -> None:
            state = str(getattr(e, "data", "")).lower()
            app_in_foreground[0] = "pause" not in state and "hide" not in state and "detach" not in state
            # Coming back from the system screen / from the background: re-read what was granted, and reconnect NOW
            # instead of waiting out a backoff that was sized for a long outage (events missed meanwhile are then
            # picked up by the normal state diff and announced once, flagged as found after the gap).
            if "resume" in state:
                refresh_critical_alerts_status()
                refresh_notification_status()
                server_client.wake()

        try:
            page.on_app_lifecycle_state_change = _on_app_lifecycle
        except Exception:  # noqa: BLE001 - older/limited runtimes: the status still refreshes on start and toggle
            pass

        settings_view = SettingsView(
            on_critical_alerts_changed=handle_critical_alerts_changed,
            on_critical_alerts_action=handle_critical_alerts_action,
            on_ui_prefs_changed=handle_ui_prefs_changed,
            on_save=handle_save_settings,
            on_reset=handle_reset_settings,
            on_watched_regions_changed=handle_selected_regions_changed,
            on_selected_region_changed=handle_selected_region_changed,
            on_notification_prefs_changed=handle_notification_prefs_changed,
            on_orange_prefs_changed=handle_orange_prefs_changed,
            on_notification_options_changed=handle_notification_options_changed,
            on_notification_action=handle_notification_action,
            voice_available=notifier.available,
        )

        def handle_bell_tap(_: ft.ControlEvent) -> None:
            page.run_task(_toggle_notifications)

        bell_button = ft.IconButton(
            icon=ft.Icons.NOTIFICATIONS_ROUNDED,
            icon_color=theme.ACCENT_BLUE,
            tooltip="Сповіщення",
            on_click=handle_bell_tap,
        )
        gear_button = ft.IconButton(
            icon=ft.Icons.SETTINGS_ROUNDED,
            icon_color=theme.TEXT_SECONDARY,
            tooltip="Налаштування",
            on_click=lambda e: handle_gear_tap(),
        )
        header_title = ft.Text(
            "сповіщення",
            size=16,
            weight=ft.FontWeight.W_600,
            color=theme.TEXT_PRIMARY,
        )

        header = ft.Container(
            padding=ft.padding.symmetric(horizontal=4),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        controls=[bell_button, header_title],
                    ),
                    gear_button,
                ],
            ),
        )

        # --- Three swipeable screens (Огляд / Рух загроз / Компас загроз),
        # no top tab bar ----
        #
        # Flet 0.28.3 has no PageView-style swipeable-pager control, so this
        # is built from primitives already used elsewhere in the project:
        # an AnimatedSwitcher cross-fades between the screens, and a
        # GestureDetector on top turns a left/right drag into a switch
        # between them (a true sliding-page transition would need a custom
        # widget beyond what Flet 0.28.3 exposes -- the fade is the closest
        # available approximation of "swipe to switch screen").
        screens: list[ft.Control] = [overview_view, movement_view, compass_view]
        current_screen_index = [0]

        screen_switcher = ft.AnimatedSwitcher(
            content=screens[0],
            transition=ft.AnimatedSwitcherTransition.FADE,
            duration=220,
        )

        dot_overview = ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.ACCENT_BLUE)
        dot_movement = ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.BORDER)
        dot_compass = ft.Container(width=8, height=8, border_radius=4, bgcolor=theme.BORDER)

        def _update_dots() -> None:
            dot_overview.bgcolor = theme.ACCENT_BLUE if current_screen_index[0] == 0 else theme.BORDER
            dot_movement.bgcolor = theme.ACCENT_BLUE if current_screen_index[0] == 1 else theme.BORDER
            dot_compass.bgcolor = theme.ACCENT_BLUE if current_screen_index[0] == 2 else theme.BORDER
            if page is not None:
                dot_overview.update()
                dot_movement.update()
                dot_compass.update()

        def _set_screen(index: int) -> None:
            index = max(0, min(len(screens) - 1, index))
            if index == current_screen_index[0]:
                return
            current_screen_index[0] = index
            screen_switcher.content = screens[index]
            _update_dots()
            if page is not None:
                screen_switcher.update()

        dot_row = ft.Row(
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=8,
            controls=[
                ft.GestureDetector(content=dot_overview, on_tap_up=lambda e: _set_screen(0)),
                ft.GestureDetector(content=dot_movement, on_tap_up=lambda e: _set_screen(1)),
                ft.GestureDetector(content=dot_compass, on_tap_up=lambda e: _set_screen(2)),
            ],
        )

        _drag_dx = [0.0]
        _SWIPE_THRESHOLD_PX = 40.0

        def handle_horizontal_drag_start(_: ft.DragStartEvent) -> None:
            _drag_dx[0] = 0.0

        def handle_horizontal_drag_update(e: ft.DragUpdateEvent) -> None:
            if e.delta_x is not None:
                _drag_dx[0] += e.delta_x

        def handle_horizontal_drag_end(_: ft.DragEndEvent) -> None:
            if _drag_dx[0] <= -_SWIPE_THRESHOLD_PX:
                _set_screen(current_screen_index[0] + 1)  # swiped left -> next screen
            elif _drag_dx[0] >= _SWIPE_THRESHOLD_PX:
                _set_screen(current_screen_index[0] - 1)  # swiped right -> previous screen
            _drag_dx[0] = 0.0

        swipe_area = ft.GestureDetector(
            content=screen_switcher,
            expand=True,
            on_horizontal_drag_start=handle_horizontal_drag_start,
            on_horizontal_drag_update=handle_horizontal_drag_update,
            on_horizontal_drag_end=handle_horizontal_drag_end,
        )

        main_area = ft.Container(
            expand=True,
            padding=ft.padding.only(top=12),
            content=ft.Column(expand=True, spacing=8, controls=[swipe_area, dot_row]),
        )

        # --- ⚙ Settings screen toggle (replaces the old "Налаштування" tab) -
        settings_open = [False]
        body_container = ft.Container(expand=True, content=main_area)

        def _show_settings() -> None:
            settings_open[0] = True
            body_container.content = _pad(settings_view)
            gear_button.icon = ft.Icons.CLOSE_ROUNDED
            gear_button.tooltip = "Закрити налаштування"
            header_title.value = "Налаштування"
            if page is not None:
                body_container.update()
                gear_button.update()
                header_title.update()

        def _show_main() -> None:
            settings_open[0] = False
            body_container.content = main_area
            gear_button.icon = ft.Icons.SETTINGS_ROUNDED
            gear_button.tooltip = "Налаштування"
            header_title.value = "сповіщення"
            if page is not None:
                body_container.update()
                gear_button.update()
                header_title.update()

        def _open_regions_settings() -> None:
            """The "Вибрати області" button on Рух загроз: Налаштування, straight to Області та райони."""
            _show_settings()
            settings_view.open_regions()

        def handle_gear_tap() -> None:
            if settings_open[0]:
                _show_main()
            else:
                _show_settings()

        # A small branded lockup (app name + accent-colored spinner) rather
        # than a bare spinner -- gives the splash a "this is a real
        # product" identity instead of reading as a loading placeholder.
        # ``scale`` starts slightly below 1.0 and animates up on mount
        # (see below) for a soft, premium entrance instead of popping in
        # at full size the instant the frame renders.
        splash_content = ft.Column(
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=22,
            controls=[
                ft.Text(
                    "AIR ALERT ANALYZER",
                    size=15,
                    weight=ft.FontWeight.BOLD,
                    color=theme.TEXT_PRIMARY,
                    style=ft.TextStyle(letter_spacing=2.2),
                ),
                ft.ProgressRing(
                    width=52, height=52, stroke_width=3, color=theme.ACCENT_BLUE
                ),
                ft.Text(
                    "MADE BY DEVELOPER XADOMOY",
                    size=11,
                    weight=ft.FontWeight.W_600,
                    color=theme.TEXT_MUTED,
                    style=ft.TextStyle(letter_spacing=1.4),
                ),
            ],
        )

        splash_overlay = ft.Container(
            expand=True,
            bgcolor=theme.BACKGROUND,
            alignment=ft.alignment.center,
            opacity=1.0,
            scale=1.0,
            animate_opacity=theme.ANIM_SLOW,
            animate_scale=theme.ANIM_SLOW,
            content=splash_content,
        )

        async def _hide_splash() -> None:
            """Fade + gently scale the splash out, then remove it from hit-testing entirely."""
            splash_overlay.opacity = 0.0
            splash_overlay.scale = 1.03
            if page is not None:
                splash_overlay.update()
            # Matches theme.ANIM_SLOW's duration (380ms) plus a small
            # buffer so the splash is never yanked away mid-transition.
            await asyncio.sleep(0.45)
            splash_overlay.visible = False
            if page is not None:
                splash_overlay.update()

        # HapticFeedback for the region-alert notification -- NOT ft.Audio.
        # ft.Audio's Python wrapper ships in core `flet`, but the actual
        # player is a separate Flutter plugin (the `flet-audio` package)
        # that must be declared as a project dependency for `flet build`
        # to bundle it. This project only declares `flet==0.28.3` (see
        # pyproject.toml/requirements.txt) -- nothing bundles that plugin,
        # so the built app's Flutter shell has no renderer registered for
        # "Audio" at all, producing exactly the "Unknown control: Audio"
        # panel this replaces. HapticFeedback has no such gap: it wraps
        # Flutter's own built-in `services.dart` HapticFeedback class, not
        # a third-party plugin, so it's guaranteed present in every Flet
        # 0.28.3 build with zero extra packaging -- genuinely supported
        # out of the box, not a workaround.
        #
        # Note the real tradeoff: this vibrates (Android/iOS only; it's a
        # silent no-op on Windows/Linux/macOS, which have no vibration
        # motor) rather than playing an audible tone on every platform.
        # True cross-platform audible sound in Flet has no code-only
        # solution -- it requires adding `flet-audio` as a declared
        # dependency and rebuilding, which is a deliberate choice left to
        # the project owner rather than made silently here. The existing
        # snackbar + log line below (unaffected by any of this) remains
        # the guaranteed-visible notification on every platform.
        region_alert_haptic = ft.HapticFeedback()
        page.overlay.append(region_alert_haptic)

        page.add(
            ft.Stack(
                expand=True,
                controls=[
                    ft.Column(
                        expand=True,
                        spacing=12,
                        controls=[header, body_container],
                    ),
                    splash_overlay,
                ],
            )
        )
        page.update()

        # --- Diagnostic kill-switch (temporary, for isolating the
        # reported "crashes on any tap" bug) -----------------------------
        # False: probe() still runs (imports pyjnius, detects whether the
        # magnetometer/accelerometer/gyroscope exist, populates real
        # diagnostics) but start_listening() -- which creates the
        # PythonJavaClass SensorEventListener, registers it, and starts a
        # CONTINUOUS stream of callbacks on an Android-owned background
        # thread for as long as the app runs -- is skipped entirely. The
        # Compass page still opens normally and shows real
        # Magnetometer/Accelerometer/Gyroscope availability; only the
        # live heading stays "—" ("Компас: датчик недоступний"-style,
        # since compass_functional requires a heading to actually rotate
        # anything).
        #
        # If the crash stops happening with this False, that confirms the
        # continuous background-thread listener (not just importing
        # pyjnius or detecting sensors) as the cause. If it still
        # crashes, the cause is elsewhere. Flip to True only after that's
        # been confirmed safe on a real device.
        _COMPASS_LIVE_LISTENER_ENABLED = False

        async def _start_compass_sensor_deferred() -> None:
            """Run the real (Android-only) compass sensor init, well after
            the app has already started and rendered -- see the
            CompassSensorService construction above for why this is
            deliberately not done any earlier.

            Two separately-logged stages, per the project's staged
            rollout requirement: probe() (import pyjnius, detect
            sensors -- no listener yet) first, then, only if that
            reports both required sensors present AND the diagnostic
            kill-switch above is enabled, start_listening() (creates and
            registers the real-time listener). A short delay before even
            the first stage keeps this fully out of the way of the app's
            first paint and the rest of this function's own startup work
            below.

            CompassSensorService's own methods already catch every
            failure internally and always return a safe
            ``CompassDiagnostics`` (see compass_sensor.py) -- the
            try/except here is a deliberate second safety net, not a
            sign that the inner ones aren't trusted: this general area
            previously caused an unhandled startup crash, so belt and
            suspenders is intentional, not normal style for this project.
            """
            try:
                await asyncio.sleep(2.0)
                logger.debug("compass: starting deferred sensor probe")
                diagnostics = compass_sensor_service.probe()
                logger.debug(f"compass: probe result -- {diagnostics}")
                if diagnostics.compass_functional and _COMPASS_LIVE_LISTENER_ENABLED:
                    diagnostics = compass_sensor_service.start_listening()
                    compass_view.set_compass_diagnostics(diagnostics)
                elif diagnostics.compass_functional:
                    logger.debug(
                        "compass: sensors detected OK, but live listener is disabled (diagnostic build) -- "
                        "page stays on its default 'Компас: датчик недоступний' state"
                    )
                else:
                    compass_view.set_compass_diagnostics(diagnostics)
            except Exception as exc:  # noqa: BLE001 -- deliberate outer safety net, see docstring
                logger.error(f"Компас: не вдалося ініціалізувати датчик, компас вимкнено: {exc!r}")

        page.run_task(_start_compass_sensor_deferred)

        # Holds the in-flight debounce task (if any) so a new resize event
        # can cancel the previous one -- see _debounced_resize below.
        pending_resize_task: list[Optional["asyncio.Future"]] = [None]

        def _vertical_insets() -> float:
            _, top, _, bottom = fullscreen_map_view.screen_insets(page)
            return top + bottom

        async def _debounced_resize(width: float) -> None:
            # Rapid window-drag resizing (desktop) or a device rotation
            # animation (Android) can fire many resize events a fraction
            # of a second apart. Each one re-runs both maps' full layout
            # math AND, when an oblast is focused, the settlement label
            # anti-overlap algorithm -- real work, not free. Waiting a
            # short beat for events to stop arriving means only the
            # *final* size actually gets laid out, instead of every
            # intermediate size on the way there.
            await asyncio.sleep(0.09)
            if page.width:
                overview_view.ukraine_map.resize(float(page.width))
                overview_view.resize(float(page.width))
                movement_view.resize(float(page.width), page.height, _vertical_insets())
                fullscreen_map_view.refit_open_map(page, movement_view)
                compass_view.resize(float(page.width))

        def handle_page_resized(_: ft.ControlEvent) -> None:
            if not page.width:
                return
            previous = pending_resize_task[0]
            if previous is not None and not previous.done():
                previous.cancel()
            pending_resize_task[0] = page.run_task(_debounced_resize, float(page.width))

        page.on_resized = handle_page_resized
        if page.width:
            overview_view.ukraine_map.resize(float(page.width))
            overview_view.resize(float(page.width))
            movement_view.resize(float(page.width), page.height, _vertical_insets())
            compass_view.resize(float(page.width))

        # --- Background wiring (safe to define now that controls exist) ---

        #: Minimum time between "risk level changed" toasts. The listener
        #: below fires on every AlertService._notify() -- including the
        #: once-a-second decay tick -- so a burst of messages that pushes
        #: the level up and back down several times within a few seconds
        #: (a real scenario during a heavy barrage) would otherwise pop a
        #: snackbar for every single flap. The Overview card itself is
        #: NOT throttled -- it always reflects the true current level
        #: instantly; only the supplementary toast is rate-limited, and
        #: every change is still written to the log regardless.
        _RISK_NOTIFICATION_COOLDOWN = timedelta(seconds=4)
        last_risk_notification_at: list[Optional[datetime]] = [None]

        def on_snapshot_changed(snapshot: ThreatSnapshot, region_states: dict) -> None:
            previous_level = getattr(on_snapshot_changed, "_previous_level", None)
            previous_scope = getattr(on_snapshot_changed, "_previous_scope", None)
            overview_view.update_snapshot(snapshot)
            overview_view.update_region_states(region_states)
            if (
                settings_holder[0].notifications_enabled
                and settings_holder[0].risk_change_alerts_enabled
                and previous_level is not None
                and previous_level != snapshot.overall_risk
                # Choosing another primary oblast changes the number shown, but nothing happened: no toast.
                and previous_scope == (snapshot.risk_scope, snapshot.risk_region)
            ):
                logger.info(f"Рівень загрози змінено на: {snapshot.overall_risk.label_uk}")
                now = datetime.now()
                last_at = last_risk_notification_at[0]
                if last_at is None or (now - last_at) >= _RISK_NOTIFICATION_COOLDOWN:
                    _show_snackbar(page, f"Рівень загрози змінено: {snapshot.overall_risk.label_uk}")
                    last_risk_notification_at[0] = now
            on_snapshot_changed._previous_level = snapshot.overall_risk  # type: ignore[attr-defined]
            on_snapshot_changed._previous_scope = (snapshot.risk_scope, snapshot.risk_region)  # type: ignore[attr-defined]

        alert_service.set_listener(on_snapshot_changed)

        # --- Notification dispatch (policy + effects; see app/services/notification_center.py) ----------------------
        # ONE path for every announcement: the policy decides (selected oblasts only, dedup, cooldowns, one
        # notification per event), the dispatcher posts an Android system notification carrying the chosen sound and
        # vibration, speaks it in Ukrainian if enabled, and falls back to snackbar + haptic only if the system
        # notification could not be posted.
        dispatcher = NotificationDispatcher(
            policy=NotificationPolicy(),
            get_settings=lambda: settings_holder[0],
            effects=Effects(
                toast=lambda text: _show_snackbar(page, text),
                haptic=lambda: region_alert_haptic.vibrate(),
                system_notify=notifier.post_notification if notifier.available else None,
                speak=notifier.speak if notifier.available else None,
                preview_sound=notifier.preview_sound if notifier.available else None,
                preview_vibration=notifier.preview_vibration if notifier.available else None,
            ),
            critical_ready=lambda: critical_alerts.evaluate(critical_bridge.probe()) is critical_alerts.Availability.READY,
            log=logger.info,
        )

        def on_region_alert_triggered(regions: list[Region]) -> None:
            """A watched region just went No Alert -> Air Raid Alert.

            Called at most once per refresh by AlertService, already restricted to the watched set; the dispatcher
            adds dedup/cooldown so a flapping or re-announced alert is not announced again.
            """
            try:
                dispatcher.alert_started(regions)
            except Exception as exc:  # noqa: BLE001 - never let a notification hiccup break polling
                logger.error(f"Не вдалося показати сповіщення про тривогу: {exc}")

        alert_service.set_region_alert_listener(on_region_alert_triggered)

        def on_region_threat_triggered(raised: list[tuple[Region, RiskLevel]]) -> None:
            """The risk of one or more SELECTED oblasts just rose; each is reported on its own."""
            try:
                dispatcher.threat_raised(raised)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося показати сповіщення про загрозу: {exc}")

        alert_service.set_region_threat_listener(on_region_threat_triggered)

        # --- Small shared helpers --------------------------------------------

        def _refresh_bell_icon() -> None:
            enabled = settings_holder[0].notifications_enabled
            bell_button.icon = (
                ft.Icons.NOTIFICATIONS_ROUNDED if enabled else ft.Icons.NOTIFICATIONS_OFF_ROUNDED
            )
            bell_button.icon_color = theme.ACCENT_BLUE if enabled else theme.TEXT_MUTED
            if page is not None:
                bell_button.update()

        #: Destroyed entries are kept far longer than active ones -- the
        #: "never delete history" requirement, balanced against a
        #: practical memory bound (same tradeoff as LoggerService's
        #: MAX_HISTORY_ENTRIES cap: generous enough to be "permanent" for
        #: any realistic session, not literally unbounded).
        _DESTROYED_RETENTION_SECONDS = 24 * 3600.0

        def _prune_expired_movements() -> bool:
            """Drop STILL-ACTIVE entries older than ``_MOVEMENT_TTL_SECONDS``,
            and DESTROYED entries older than ``_DESTROYED_RETENTION_SECONDS``.

            A destroyed entry is already permanently recorded in the Log
            tab's history (see ``logger.history`` calls below) by the time
            it would ever be pruned here -- this only bounds how long the
            in-memory list itself holds onto it, not whether it's
            recorded at all. Returns True if anything was actually
            removed, so callers can decide whether the tab needs a redraw.
            """
            now = datetime.now()
            active_cutoff = now - timedelta(seconds=_MOVEMENT_TTL_SECONDS)
            destroyed_cutoff = now - timedelta(seconds=_DESTROYED_RETENTION_SECONDS)
            before = len(movements)
            movements[:] = [
                m for m in movements
                if (m.destroyed_at is None and m.received_at >= active_cutoff)
                or (m.destroyed_at is not None and m.destroyed_at >= destroyed_cutoff)
            ]
            return len(movements) != before

        def _refresh_movement_views() -> None:
            """Push the current ACTIVE movements to both the Рух загроз
            map AND the Компас загроз page -- the single place both are
            kept in sync from the same real data, so no call site can
            update one and forget the other.

            ``movements`` itself keeps every entry, active or destroyed
            (see ``_prune_expired_movements``'s much longer retention for
            destroyed ones) -- a destroyed entry is filtered out of what
            the live map/compass render here, without ever being deleted
            from the underlying list, per "remove from the map, keep in
            history".
            """
            active_movements = [m for m in movements if m.destroyed_at is None]
            movement_view.set_movements(active_movements)
            orange_coordinator.refresh()
            compass_view.set_snapshot(
                build_compass_snapshot(
                    active_movements,
                    is_online=server_client.is_connected,
                    threat_level_label=alert_service.snapshot().overall_risk.label_uk,
                )
            )

        # --- Optional Orange early warning (informational; never touches red alerts) ---------------------
        def _orange_play_sound() -> None:
            # Same cue the red alert uses (device vibration; no audio plugin is bundled -- see the note on
            # ``region_alert_haptic``). Failure here must never matter.
            try:
                region_alert_haptic.vibrate()
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"orange: vibration failed: {exc}")

        orange_coordinator = OrangeCoordinator(
            get_prefs=lambda: settings_holder[0].orange_prefs,
            get_primary_oblast=lambda: alert_service.selected_region,
            get_watched_oblasts=lambda: _watched_regions_from_settings(settings_holder[0]),
            get_movements=lambda: [m for m in movements if m.destroyed_at is None],
            is_muted=lambda: not settings_holder[0].notifications_enabled,
            show_push=lambda text: _show_snackbar(page, text),
            play_sound=_orange_play_sound,
            speak=dispatcher.speak if notifier.available else None,   # Ukrainian TTS (Android); Voice switch follows
            set_banner=lambda text: _set_orange_banner(text),
            set_district_states=lambda states: movement_view.set_orange_districts(states),
            log=logger.info,
        )

        def _observe_levels() -> None:
            """Compare the complete current state with the last one: full / partial cancellations come from here."""
            try:
                dispatcher.observe_service(
                    alert_service, bool(orange_coordinator.last_result.active),
                    _watched_regions_from_settings(settings_holder[0]))
            except Exception as exc:  # noqa: BLE001 - must never break polling
                logger.error(f"Не вдалося визначити відбій: {type(exc).__name__}: {exc}")

        def _reset_server_state() -> None:
            dispatcher.levels.reset()                  # another server: its state is a new baseline, not a "clear"
            alert_service.reset_server_threat_state()

        def _set_orange_banner(text: str) -> None:
            overview_view.threat_card.set_orange_notice(text)

        # --- Server (centralized backend) event handlers --------------------
        #
        # This is the ONLY source of live threat/movement data in this
        # app -- the mobile app no longer connects to Telegram directly
        # (see app/services/server_client.py's module docstring). These
        # handlers translate the server's already-processed JSON payload
        # into ThreatMovement objects and feed them into the `movements`
        # list / `_refresh_movement_views()` that drive the Рух загроз
        # map and Компас загроз page.

        def _server_movement_from_payload(payload: dict) -> Optional[ThreatMovement]:
            """Build a ThreatMovement from a server threat_new/threat_updated payload.

            Never touches Telegram credentials -- the payload contains
            only already-processed threat data (see server/services/
            threat_engine.py's _threat_to_payload), the same shape
            regardless of which server user or channel it came from.
            """
            try:
                threat_type = ThreatType(payload.get("type", "unknown"))
            except ValueError:
                threat_type = ThreatType.UNKNOWN

            origin_lat_lon = payload.get("origin_lat_lon")
            destination_lat_lon = payload.get("destination_lat_lon")
            origin_point = project_lat_lon(*origin_lat_lon) if origin_lat_lon else None
            destination_point = project_lat_lon(*destination_lat_lon) if destination_lat_lon else None

            origin_region_value = payload.get("origin_region")
            destination_region_value = payload.get("destination_region")
            try:
                origin_region = Region(origin_region_value) if origin_region_value else None
            except ValueError:
                origin_region = None
            try:
                destination_region = Region(destination_region_value) if destination_region_value else None
            except ValueError:
                destination_region = None

            try:
                first_seen_at = datetime.fromisoformat(payload["first_seen_at"])
                received_at = datetime.fromisoformat(payload["last_seen_at"])
            except (KeyError, ValueError):
                return None

            return ThreatMovement(
                id=payload["id"],
                threat_type=threat_type,
                channel_username=payload.get("channel", "сервер"),
                received_at=received_at,
                text=payload.get("text", ""),
                first_seen_at=first_seen_at,
                origin_name=payload.get("origin"),
                destination_name=payload.get("destination"),
                origin_point=origin_point,
                destination_point=destination_point,
                origin_region=origin_region,
                destination_region=destination_region,
                origin_settlement=payload.get("origin"),
                destination_settlement=payload.get("destination"),
                group_count=int(payload.get("group_count") or 1),
                status_label=payload.get("status_label"),
                # Target-recognition detail (absent when talking to an older server).
                target_status=payload.get("target_status") or "not_stated",
                target_text=payload.get("target_text"),
                target_candidates=list(payload.get("target_candidates") or []),
                waypoints=list(payload.get("waypoints") or []),
                missile_class=str(payload.get("missile_class") or ""),
            )

        def _add_feed_entry(event_type: str, payload: dict) -> None:
            """One row per server message in the Overview feed; a replayed message is never shown twice."""
            entry = feed_entry_for_event(event_type, payload)
            if entry is not None:
                overview_view.add_message(entry[1], key=entry[0])

        def _on_server_threat_event(event_type: str, payload: dict) -> None:
            """Called synchronously by ServerClient on a new WebSocket message."""
            try:
                movement_id = payload.get("id")
                if not movement_id:
                    return

                if event_type in ("threat_destroyed", "threat_expired"):
                    for existing in movements:
                        if existing.id == movement_id:
                            existing.destroyed_at = existing.received_at
                            if payload.get("status_label"):
                                existing.status_label = payload["status_label"]
                            break
                    _add_feed_entry(event_type, payload)
                    _refresh_movement_views()
                    return

                movement = _server_movement_from_payload(payload)
                if movement is None:
                    return

                existing_index = next(
                    (i for i, m in enumerate(movements) if m.id == movement.id), None
                )
                if existing_index is not None:
                    previous = movements[existing_index]
                    if previous.origin_point is not None:
                        movement.position_history = (
                            previous.position_history + [previous.origin_point]
                        )[-MAX_POSITION_HISTORY:]
                    movements[existing_index] = movement
                else:
                    movements.append(movement)

                _add_feed_entry(event_type, payload)
                _refresh_movement_views()
                logger.info(f"Сервер: {event_type} -- {movement.short_description}")
            except Exception as exc:  # noqa: BLE001 - must be visible, never hidden
                logger.error(f"Помилка обробки події сервера: {type(exc).__name__}: {exc}")

        def _on_server_stats(stats: dict) -> None:
            alert_service.set_server_message_count(stats.get("messages_processed"))

        def _on_server_regional_state(state: dict) -> None:
            """Official per-oblast alert states, routed by the server; displayed, never re-derived here."""
            try:
                if alert_service.apply_server_regional_state(state):
                    _observe_levels()
            except Exception as exc:  # noqa: BLE001 - must be visible, never hidden
                logger.error(f"Помилка обробки офіційного стану областей: {type(exc).__name__}: {exc}")

        def _on_server_threat_state(state: dict) -> None:
            """The server owns parsing and risk aggregation; the device only displays its result."""
            try:
                if alert_service.apply_server_threat_state(state):
                    _observe_levels()
            except Exception as exc:  # noqa: BLE001 - must be visible, never hidden
                logger.error(f"Помилка обробки стану загрози сервера: {type(exc).__name__}: {exc}")

        pairing_dialog_open: list[bool] = [False]
        pairing_dialog_ref: list = []

        def _show_pairing_dialog() -> None:
            """One-time prompt for the server's pairing code (shown only when LAN auto-pairing found nothing).

            Not an IP, port or URL: a short code displayed in the Windows server app. After this the phone finds
            its server automatically on any network, through the Internet gateway.
            """
            if pairing_dialog_open[0]:
                return
            pairing_dialog_open[0] = True
            code_field = ft.TextField(
                label="Код сервера", hint_text="XXXX-XXXX-XXXX", autofocus=True,
                capitalization=ft.TextCapitalization.CHARACTERS, max_length=14,
                color=theme.TEXT_PRIMARY, border_color=theme.ACCENT_BLUE,
            )
            error_text = ft.Text("", size=12, color="#EF4444")

            def _submit(_: ft.ControlEvent) -> None:
                if server_client.set_pairing_code(code_field.value or ""):
                    pairing_dialog_open[0] = False
                    page.close(dialog)
                else:
                    error_text.value = "Невірний код. Перевірте, що він скопійований з програми сервера."
                    page.update()

            dialog = ft.AlertDialog(
                modal=True,
                title=_dialog_title("Підключення до сервера"),
                content=ft.Column(
                    tight=True, spacing=8,
                    controls=[
                        ft.Text("Введіть код з програми сервера на вашому комп'ютері (розділ «Сервер»). "
                                "Це потрібно зробити лише один раз.", size=13, color=theme.TEXT_SECONDARY),
                        code_field, error_text,
                    ],
                ),
                actions=[ft.TextButton("Підключити", style=ft.ButtonStyle(color=theme.ACCENT_BLUE), on_click=_submit)],
                on_dismiss=lambda _: pairing_dialog_open.__setitem__(0, False),
                **_dialog_style(),
            )
            pairing_dialog_ref[:] = [dialog]
            page.open(dialog)

        def _on_server_status_changed(status_code: str, message: str) -> None:
            dispatcher.note_connection(status_code == "connected")    # so events after an outage say so
            if status_code == "pairing_required":
                _show_pairing_dialog()
            elif pairing_dialog_open[0] and pairing_dialog_ref:
                # The app found/paired the server by itself while the fallback dialog was open: no code is needed any more.
                pairing_dialog_open[0] = False
                try:
                    page.close(pairing_dialog_ref[0])
                except Exception:  # noqa: BLE001 - already closed by the user
                    pass

        server_client.set_threat_event_listener(_on_server_threat_event)
        server_client.set_stats_listener(_on_server_stats)
        server_client.set_threat_state_listener(_on_server_threat_state)
        server_client.set_regional_state_listener(_on_server_regional_state)

        def _on_server_test_alert(test: dict) -> tuple:
            regions = [Region(v) for v in test.get("regions", [])]
            outcome, voice, _ = dispatcher.test_alert(
                regions, str(test.get("scenario") or "red"), message=str(test.get("message") or ""),
                destination=str(test.get("destination") or ""), direction=str(test.get("direction") or ""))
            if voice == voice_feedback.PENDING:
                voice = voice_feedback.await_playback(notifier, True)
            return outcome, alert_service.is_watched(regions), voice

        server_client.set_test_alert_listener(_on_server_test_alert)
        server_client.set_server_changed_listener(_reset_server_state)
        server_client.set_status_listener(_on_server_status_changed)

        # --- Async task implementations -------------------------------------

        async def _toggle_notifications() -> None:
            try:
                current = settings_holder[0]
                updated = dataclasses.replace(current, notifications_enabled=not current.notifications_enabled)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                settings_view.set_settings(updated)
                _refresh_bell_icon()
                logger.info(
                    f"Сповіщення: {'увімкнено' if updated.notifications_enabled else 'вимкнено'}"
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося змінити сповіщення: {exc}")

        async def _persist_notification_prefs(notifications: bool, vibration: bool, risk_change: bool) -> None:
            """Save the three notification switches the moment they are flipped and apply them to the running app."""
            try:
                updated = dataclasses.replace(
                    settings_holder[0],
                    notifications_enabled=notifications,
                    vibration_enabled=vibration,
                    risk_change_alerts_enabled=risk_change,
                )
                settings_holder[0] = updated
                await storage.save_settings(updated)
                _refresh_bell_icon()
                logger.info(
                    f"Сповіщення: {'увімкнено' if notifications else 'вимкнено'}; "
                    f"вібрація: {'так' if vibration else 'ні'}; "
                    f"зміна рівня загрози: {'так' if risk_change else 'ні'}"
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти налаштування сповіщень: {exc}")

        async def _save_settings(new_settings: AppSettings, silent: bool = False) -> None:
            try:
                settings_holder[0] = new_settings
                interval_box.seconds = new_settings.update_interval_seconds
                await storage.save_settings(new_settings)
                _refresh_bell_icon()
                if new_settings.auto_start_monitoring and not monitoring_started[0]:
                    # The user switched "Автозапуск моніторингу" on (it was off at launch): start monitoring now.
                    logger.info("Моніторинг запущено за вашим налаштуванням.")
                    _start_monitoring()
                if not silent:
                    logger.info("Налаштування збережено.")
                    _show_snackbar(page, "Налаштування збережено.")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти налаштування: {exc}")

        async def _reset_settings() -> None:
            try:
                defaults = AppSettings.default()
                settings_holder[0] = defaults
                interval_box.seconds = defaults.update_interval_seconds
                settings_view.set_settings(defaults)
                _apply_ui_prefs(defaults.ui_prefs)
                orange_coordinator.refresh()
                await storage.save_settings(defaults)
                _refresh_bell_icon()
                movement_view.set_selected_regions(_watched_regions_from_settings(defaults))
                alert_service.set_watched_regions(_watched_regions_from_settings(defaults))
                alert_service.set_selected_region(defaults.selected_region)
                logger.info("Налаштування скинуто до типових.")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося скинути налаштування: {exc}")

        def _apply_ui_prefs(prefs: UiPrefs) -> None:
            """Push the interface preferences to the screens that use them."""
            overview_view.apply_ui_prefs(prefs)
            movement_view.apply_ui_prefs(prefs)

        async def _persist_ui_prefs(prefs: UiPrefs) -> None:
            """Save the interface preferences the moment they change, then apply them live."""
            try:
                updated = dataclasses.replace(settings_holder[0], ui_prefs=prefs)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                _apply_ui_prefs(prefs)
                logger.info("Налаштування інтерфейсу збережено.")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти налаштування інтерфейсу: {exc}")

        async def _persist_orange_prefs(prefs: OrangePrefs) -> None:
            """Save the Orange early-warning preferences the moment they change, then re-evaluate with them."""
            try:
                updated = dataclasses.replace(settings_holder[0], orange_prefs=prefs)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                orange_coordinator.refresh()
                logger.info("Налаштування помаранчевих попереджень збережено.")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти налаштування помаранчевих попереджень: {exc}")

        async def _persist_selected_region(value: str) -> None:
            """Save the oblast whose official alert state is shown; it survives an app restart."""
            try:
                updated = dataclasses.replace(settings_holder[0], selected_region=value)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                alert_service.set_selected_region(value)
                logger.info(f"Область для офіційного стану тривоги: {value or 'Київська область (типово)'}")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти обрану область: {exc}")

        async def _persist_selected_regions(regions: set[Region]) -> None:
            """Save the oblast selection -- shared by two entry points.

            Called with the new full selection whether it was changed on
            the Рух загроз screen's chips OR Налаштування's new region
            checkboxes -- both edit the same
            ``AppSettings.watched_regions`` field/storage key, through
            this one function, so there is exactly one save path no
            matter which UI the user used. Pushes the result back to
            *both* views (each is a no-op if that view already shows this
            exact selection, e.g. the one that originated the change) and
            to ``AlertService``, which needs the same set to know which
            regions should trigger a sound notification.
            """
            try:
                current = settings_holder[0]
                watched_values = sorted(region.value for region in regions)
                updated = dataclasses.replace(current, watched_regions=watched_values)
                settings_holder[0] = updated
                await storage.save_settings(updated)
                settings_view.set_watched_regions(watched_values)
                movement_view.set_selected_regions(regions)
                alert_service.set_watched_regions(regions)
                orange_coordinator.refresh()
                logger.info(f"Обрані області (карта руху загроз / сповіщення): {watched_values or '—'}")
            except Exception as exc:  # noqa: BLE001
                logger.error(f"Не вдалося зберегти обрані області: {exc}")

        async def _start_server_connection() -> None:
            """Launch the fully-automatic server connection lifecycle.

            No IP/Device ID/Token/"Connect" button involved: ServerClient
            connects to the server's fixed, known address over the
            Internet gateway or directly on the LAN (see
            app/services/server_client.py -- works on any network), registers this device if it
            doesn't have saved credentials yet, waits for administrator
            approval if needed, then authenticates and starts polling --
            entirely on its own (see server_client.py's module docstring
            for the full state machine). This call only returns once
            ``server_client.stop()`` is called (app shutdown) or the
            device was explicitly rejected by an administrator.
            """
            device_name = f"Android ({page.platform.value})" if page.platform else "Мобільний пристрій"
            logger.info("Сервер: запуск автоматичного підключення...")
            try:
                await server_client.start(device_name=device_name)
            except Exception as exc:  # noqa: BLE001 - must be visible, never hidden
                logger.error(f"Помилка автоматичного підключення до сервера: {type(exc).__name__}: {exc}")

        async def _tick_loop() -> None:
            """Background loop: periodic API refresh, risk decay, persistence."""
            last_flush = datetime.now()
            while True:
                try:
                    await asyncio.sleep(1)
                    elapsed = 1.0
                    overview_view.tick(datetime.now())
                    alert_service.decay_telegram_risk(elapsed)

                    # Real hardware compass heading, if a new reading
                    # arrived since the last tick (see compass_sensor.py
                    # -- the sensor callback runs on an Android-owned
                    # thread and hands off through a thread-safe queue;
                    # this is the single place that queue is drained).
                    if compass_sensor_service.drain_latest_heading() is not None:
                        compass_view.set_compass_diagnostics(compass_sensor_service.diagnostics)

                    orange_coordinator.refresh_if_due()   # positions go stale with time alone
                    _observe_levels()                     # state-based: says nothing unless a level really changed
                    seconds_since_flush = (datetime.now() - last_flush).total_seconds()
                    if seconds_since_flush >= interval_box.seconds:
                        await alert_service.refresh_from_api(settings_holder[0].alerts_api_token)
                        if _prune_expired_movements():
                            _refresh_movement_views()
                        await logger.flush()
                        last_flush = datetime.now()
                except Exception as exc:  # noqa: BLE001 - the tick loop must never die
                    logger.error(f"Помилка фонового оновлення: {exc}")

        #: True once the background polling loop and the automatic server connection have been scheduled. Guards
        #: against starting them twice (e.g. "Автозапуск моніторингу" switched on and saved after a launch with it off).
        monitoring_started = [False]

        def _start_monitoring() -> None:
            """Start the periodic alert polling and the automatic server connection (at most once per run)."""
            if monitoring_started[0]:
                return
            monitoring_started[0] = True
            page.run_task(_tick_loop)
            # Fully automatic -- no saved address to check. ServerClient itself handles "do we have credentials yet"
            # (see its module docstring).
            page.run_task(_start_server_connection)

        async def _initialize() -> None:
            """Load persisted state, then start background services."""
            try:
                await logger.load_persisted()
                logger.info("Застосунок запущено.")

                loaded_settings = await storage.load_settings()
                settings_holder[0] = loaded_settings
                interval_box.seconds = loaded_settings.update_interval_seconds
                settings_view.set_settings(loaded_settings)
                refresh_critical_alerts_status()
                refresh_notification_status()
                # Android 13+: system notifications need a runtime permission. Ask ONCE per run, only if the user has
                # notifications on and Android does not already allow them; Android itself limits repeated prompts, and
                # the Settings row ("Дозволити сповіщення") stays available if the dialog is not shown.
                if loaded_settings.notifications_enabled and notifier.available and not notifier.notifications_allowed():
                    notifier.request_notification_permission()
                if loaded_settings.voice_announcements_enabled and notifier.available:
                    notifier.start_voice()                       # learn early whether a Ukrainian voice exists
                _apply_ui_prefs(loaded_settings.ui_prefs)
                orange_coordinator.refresh()
                _refresh_bell_icon()
                movement_view.set_selected_regions(_watched_regions_from_settings(loaded_settings))
                alert_service.set_watched_regions(_watched_regions_from_settings(loaded_settings))
                alert_service.set_selected_region(loaded_settings.selected_region)

                if loaded_settings.auto_start_monitoring:       # OFF = no network polling at launch (see below)
                    logger.info("alerts.in.ua: самодіагностика при старті...")
                    diagnostic_steps = await alert_service.run_self_diagnostic(
                        loaded_settings.alerts_api_token
                    )
                    for passed, message in diagnostic_steps:
                        mark = "✓" if passed else "✗"
                        logger.info(f"alerts.in.ua: {mark} {message}")

                    if loaded_settings.alerts_api_token:
                        await alert_service.refresh_from_api(loaded_settings.alerts_api_token)

                overview_view.update_snapshot(alert_service.snapshot())
                overview_view.update_region_states(alert_service.region_states)

                # "Автозапуск моніторингу" (AppSettings.auto_start_monitoring, ON by default): when OFF, the polling
                # loop and the server connection are NOT started at launch. They start as soon as the user switches
                # it on and saves (see _save_settings), or on the next launch with it on.
                if loaded_settings.auto_start_monitoring:
                    _start_monitoring()
                else:
                    logger.info("Автозапуск моніторингу вимкнено: опитування джерел і підключення до сервера не запущено.")
            except Exception as exc:  # noqa: BLE001 - must be visible, never hidden
                full_traceback = traceback.format_exc()
                print("main.py: _initialize() RAISED -- full traceback follows:")
                print(full_traceback)
                logger.error(f"Помилка ініціалізації: {type(exc).__name__}: {exc}")
                _show_snackbar(page, f"Помилка ініціалізації: {type(exc).__name__}: {exc}")
            finally:
                # Whatever happened above, the splash must not stay on
                # screen forever -- that would look exactly like the
                # "frozen white screen" this splash exists to be
                # distinguishable from.
                await _hide_splash()

        page.run_task(_initialize)
    except Exception as exc:  # noqa: BLE001 - this is the last line of defense:
        # if ANYTHING above raises, the user must still see something instead
        # of a permanently black/blank screen. Print full details (visible via
        # `adb logcat` / the platform's own log capture) and render a minimal,
        # dependency-free fallback screen with the exact error, so a failure
        # anywhere in UI construction is always visible and diagnosable.
        _render_fatal_error_screen(page, exc)


def _render_fatal_error_screen(page: ft.Page, exc: BaseException) -> None:
    """Last line of defense: show the exact error instead of a blank screen.

    Deliberately uses no theme, no custom components, and no other
    project code -- only bare Flet primitives with hardcoded colors --
    so that whatever broke the real UI cannot also break this fallback.
    Prints the full traceback (visible in ``adb logcat`` / build logs)
    and also renders it on screen, selectable, so it can be copied or
    photographed directly from the device.
    """
    full_traceback = traceback.format_exc()
    print("=" * 70)
    print("main.py: FATAL ERROR DURING STARTUP -- full traceback follows:")
    print(full_traceback)
    print("=" * 70)

    try:
        page.clean()
    except Exception:  # noqa: BLE001 - page.clean() itself must never block this fallback
        pass

    page.bgcolor = "#1A0000"
    page.padding = 16
    page.scroll = ft.ScrollMode.ALWAYS
    page.add(
        ft.Column(
            spacing=12,
            controls=[
                ft.Text(
                    "Помилка запуску застосунку",
                    size=20,
                    weight=ft.FontWeight.BOLD,
                    color="#FF6B6B",
                ),
                ft.Text(
                    f"{type(exc).__name__}: {exc}",
                    size=14,
                    color="#FFFFFF",
                    selectable=True,
                ),
                ft.Divider(color="#553333"),
                ft.Text(
                    "Повний traceback (можна скопіювати):",
                    size=12,
                    color="#CCCCCC",
                ),
                ft.Text(
                    full_traceback,
                    size=11,
                    color="#FFCCCC",
                    selectable=True,
                ),
            ],
        )
    )
    try:
        page.update()
    except Exception:  # noqa: BLE001 - nothing more we can safely do if even this fails
        print("main.py: page.update() for the fallback error screen ALSO raised. See traceback above.")


def _configure_page(page: ft.Page) -> None:
    """Apply page-level settings that are safe on every platform."""
    page.title = "Air Alert Analyzer"
    page.theme_mode = ft.ThemeMode.DARK
    page.theme = build_page_theme()
    page.bgcolor = theme.BACKGROUND
    page.padding = theme.PAGE_PADDING
    page.scroll = None

    # Desktop-only window sizing. Never touch page.window on Android/iOS —
    # this was one of the crash causes in the previous project. This app
    # is Android-first; the desktop branch below only makes local dev
    # convenient and is skipped entirely on Android/iOS.
    is_desktop = page.platform in (
        ft.PagePlatform.WINDOWS,
        ft.PagePlatform.MACOS,
        ft.PagePlatform.LINUX,
    )
    if is_desktop:
        page.window.width = 420
        page.window.height = 860
        page.window.min_width = 360
        page.window.min_height = 640


def _pad(control: ft.Control) -> ft.Container:
    """Wrap a tab's content with consistent padding."""
    return ft.Container(content=control, padding=ft.padding.only(top=12), expand=True)


def _watched_regions_from_settings(settings: AppSettings) -> set[Region]:
    """Parse the persisted ``watched_regions`` string list back into a set of Region.

    Silently skips any value that no longer matches a known Region (e.g.
    after a future rename) instead of raising -- the movement filter
    degrading to "no regions selected" is harmless, unlike a startup crash.
    """
    result: set[Region] = set()
    for raw_value in settings.watched_regions:
        try:
            result.add(Region(raw_value))
        except ValueError:
            continue
    return result


#: Shared dialog chrome (background/shape/title style) so every dialog in
#: the app -- region info, movement detail, the Telegram login prompts --
#: looks like one consistent product surface instead of Flet's unstyled
#: default white-ish AlertDialog. Passed as **kwargs to every AlertDialog
#: built below rather than duplicated per call site.
def _dialog_style() -> dict:
    return {
        "bgcolor": theme.SURFACE_ELEVATED,
        "shape": ft.RoundedRectangleBorder(radius=theme.RADIUS_LG),
        "title_padding": ft.padding.only(left=20, top=20, right=20, bottom=8),
        "content_padding": ft.padding.only(left=20, top=8, right=20, bottom=8),
        "actions_padding": ft.padding.only(left=12, right=12, bottom=12, top=4),
    }


def _dialog_title(text: str) -> ft.Text:
    """A consistently-styled dialog title (matches the card section headers)."""
    return ft.Text(text, size=16, weight=ft.FontWeight.W_700, color=theme.TEXT_PRIMARY)


def _dialog_close_button(page: ft.Page, dialog: ft.AlertDialog) -> ft.TextButton:
    """A consistently-styled 'Закрити' action, used by every read-only dialog."""
    return ft.TextButton(
        "Закрити",
        style=ft.ButtonStyle(color=theme.ACCENT_BLUE),
        on_click=lambda e: page.close(dialog),
    )


def _show_snackbar(page: ft.Page, message: str) -> None:
    """Show a short, auto-dismissing snackbar message, styled to match the app's theme."""
    page.open(
        ft.SnackBar(
            content=ft.Text(message, color=theme.TEXT_PRIMARY),
            bgcolor=theme.SURFACE_ELEVATED,
            behavior=ft.SnackBarBehavior.FLOATING,
            shape=ft.RoundedRectangleBorder(radius=theme.RADIUS_MD),
            margin=ft.margin.all(12),
            open=True,
        )
    )


def _show_region_info_dialog(
    page: ft.Page, region: Region, state: Optional[RegionState], icon_px: int = 20
) -> None:
    """Show a dialog with the current alert info for a tapped region."""
    is_active = bool(state and state.is_active)
    status_color = theme.THREAT_STATUS_ACTIVE_COLOR if is_active else theme.THREAT_STATUS_CLEAR_COLOR
    status_icon_asset = ICON_SIREN_ACTIVE if is_active else ICON_SIREN_CLEAR
    status_text = "Активна повітряна тривога" if is_active else "Тривоги немає"
    changed_text = (
        f"Змінено: {state.last_changed:%H:%M:%S}" if state is not None else ""
    )

    dialog = ft.AlertDialog(
        modal=True,
        title=_dialog_title(region.value),
        content=ft.Column(
            tight=True,
            spacing=8,
            controls=[
                ft.Row(
                    spacing=8,
                    controls=[
                        icon_glyph(status_icon_asset, status_color, size=icon_px),
                        ft.Text(status_text, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                    ],
                ),
                ft.Text(changed_text, size=12, color=theme.TEXT_SECONDARY),
            ],
        ),
        **_dialog_style(),
    )
    dialog.actions = [_dialog_close_button(page, dialog)]
    page.open(dialog)


def _show_district_info_dialog(
    page: ft.Page, region: Region, district_name: str, state: Optional[RegionState], icon_px: int = 20
) -> None:
    """Show a dialog with info for a tapped district ("raion").

    Ukraine's actual air-raid alert system operates at oblast granularity,
    not raion granularity -- there is no separate per-district alert
    signal anywhere in this app's data (``AlertService`` only ever tracks
    ``RegionState`` per oblast). So a district's alert status/risk
    level/start time shown here are its PARENT OBLAST's -- accurate to
    how alerts actually work (a district doesn't have its own siren),
    not a fabricated separate per-district value.
    """
    is_active = bool(state and state.is_active)
    status_color = theme.THREAT_STATUS_ACTIVE_COLOR if is_active else theme.THREAT_STATUS_CLEAR_COLOR
    status_icon_asset = ICON_SIREN_ACTIVE if is_active else ICON_SIREN_CLEAR
    status_text = "Повітряна тривога активна" if is_active else "Тривоги немає"

    info_rows: list[ft.Control] = [
        ft.Row(
            spacing=8,
            controls=[
                icon_glyph(status_icon_asset, status_color, size=icon_px),
                ft.Text(status_text, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
            ],
        ),
    ]
    if state is not None and state.risk_level != RiskLevel.NONE:
        info_rows.append(
            ft.Text(f"Рівень ризику: {state.risk_level.label_uk}", size=12, color=theme.TEXT_SECONDARY)
        )
    if state is not None and is_active:
        info_rows.append(
            ft.Text(f"Тривога з: {state.last_changed:%H:%M:%S}", size=12, color=theme.TEXT_SECONDARY)
        )

    dialog = ft.AlertDialog(
        modal=True,
        title=_dialog_title(district_name),
        content=ft.Column(
            tight=True,
            spacing=8,
            controls=[
                ft.Text(region.value, size=12, weight=ft.FontWeight.W_600, color=theme.ACCENT_BLUE),
                *info_rows,
            ],
        ),
        **_dialog_style(),
    )
    dialog.actions = [_dialog_close_button(page, dialog)]
    page.open(dialog)


def _show_movement_dialog(page: ft.Page, movement: ThreatMovement, icon_px: int = 24,
                          geo_note: Optional[str] = None) -> None:
    """Show a dialog with full details for one movement entry.

    Every row is built as (label, value) and only added when ``value``
    is truthy -- "never display empty fields", per spec. A settlement
    name gracefully falls back to its oblast name when the settlement
    itself didn't resolve (see ``origin``/``destination`` below), rather
    than the row just disappearing whenever only the oblast is known.
    """
    origin = movement.origin_settlement or (movement.origin_region.value if movement.origin_region else None)
    destination = movement.destination_settlement or (
        movement.destination_region.value if movement.destination_region else None
    )
    origin_oblast = movement.origin_region.value if movement.origin_region else None
    destination_oblast = movement.destination_region.value if movement.destination_region else None
    direction = (
        movement.short_description
        if (movement.origin_name or movement.destination_name or movement.target_status != "not_stated")
        else None
    )
    status = (
        f"Оновлено {len(movement.position_history)} раз(и) з моменту першого повідомлення"
        if movement.position_history
        else "Перше повідомлення про ціль"
    )

    fields: list[tuple[str, Optional[str]]] = [
        ("Походження (населений пункт)", origin),
        ("Напрямок (населений пункт)", destination),
        ("Область походження", origin_oblast),
        ("Область напрямку", destination_oblast),
        ("Напрямок", direction),
        ("Виявлено", f"{movement.received_at:%H:%M:%S %d.%m.%Y}"),
        ("Кількість цілей", f"×{movement.group_count}" if movement.group_count > 1 else None),
        ("Статус", status),
        ("Канал", movement.channel_username),
        ("Геопривʼязка (помаранчевий рівень)", geo_note),
    ]

    info_rows: list[ft.Control] = [
        ft.Row(
            spacing=8,
            controls=[
                icon_glyph(icon_for_movement(movement), color_for_movement(movement), size=icon_px),
                ft.Text(movement.threat_type.label_uk, size=15, weight=ft.FontWeight.W_700, color=theme.ACCENT_BLUE),
            ],
        ),
        ft.Divider(color=theme.BORDER),
    ]
    for label, value in fields:
        if not value:
            continue
        info_rows.append(
            ft.Column(
                spacing=0,
                tight=True,
                controls=[
                    ft.Text(label, size=11, color=theme.TEXT_MUTED),
                    ft.Text(value, size=13, weight=ft.FontWeight.W_600, color=theme.TEXT_PRIMARY),
                ],
            )
        )

    if movement.has_direction:
        info_rows.append(
            ft.Text(
                "Пунктирна лінія за ціллю на мапі -- орієнтовне продовження "
                "напрямку, а не підтверджений прогноз.",
                size=11,
                italic=True,
                color=theme.TEXT_MUTED,
            )
        )
    info_rows.extend(
        [
            ft.Divider(color=theme.BORDER),
            ft.Text("Повний текст повідомлення:", size=12, color=theme.TEXT_MUTED),
            ft.Text(movement.text, size=13, color=theme.TEXT_PRIMARY, selectable=True),
        ]
    )

    dialog = ft.AlertDialog(
        modal=True,
        title=_dialog_title(movement.threat_type.label_uk),
        content=ft.Column(
            tight=True,
            spacing=8,
            scroll=ft.ScrollMode.AUTO,
            controls=info_rows,
        ),
        **_dialog_style(),
    )
    dialog.actions = [_dialog_close_button(page, dialog)]
    page.open(dialog)


if __name__ == "__main__":
    ft.app(target=main, assets_dir="assets")

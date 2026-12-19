"""Critical air-alert notifications that may sound while the phone is silent / in Do Not Disturb.

Two clearly separated layers:

1. PURE LOGIC (unit-tested here): what the feature's state is, what the UI may truthfully say, and whether a
   notification may be posted. Nothing is claimed that Android has not granted.
2. ANDROID BRIDGE (``AndroidCriticalAlerts``, pyjnius): reads the real permission state, opens the system screens
   where the USER grants access, and posts the notification. **This layer has NOT been verified on a device**
   (no Android hardware was available); it is written defensively so that any failure degrades to "unavailable"
   rather than to a false "ready".

What Android actually allows (and what this does NOT do):
* A notification channel can only be allowed to interrupt Do Not Disturb if the user has granted the app
  "Do Not Disturb access" (``NotificationManager.isNotificationPolicyAccessGranted``). The app cannot grant it to
  itself; it can only open the system screen (``ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS``) and explain why.
* ``setBypassDnd`` is silently ignored without that access, and a channel's settings are fixed once created. So the
  critical channel is created only AFTER access is granted, under a versioned id.
* The channel uses the alarm audio usage with high importance, which is what lets it sound in silent mode when
  Android honours the DND exceptions the user configured. We do not claim it overrides a muted alarm volume or a
  user's own DND rules beyond what the granted access permits.
* Notifications are only posted while the app process is alive (the app has no background push service). This is
  a limitation, not something this module can fix.
* Ordinary notifications are NOT routed through this channel: they stay in-app (snackbar + vibration).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.models.notification_options import VIBRATION_PATTERNS, vibration_pattern

#: Versioned: a channel's DND-bypass flag cannot be changed after creation, so a fix means a new id.
CRITICAL_CHANNEL_ID = "critical_air_alerts_v1"
CRITICAL_CHANNEL_NAME = "Критичні повітряні тривоги"

# android.app.NotificationManager / AudioAttributes constants (long-stable public SDK values)
_IMPORTANCE_HIGH = 4
_USAGE_ALARM = 4
_CONTENT_TYPE_SONIFICATION = 4
_ACTION_POLICY_ACCESS = "android.settings.NOTIFICATION_POLICY_ACCESS_SETTINGS"
_ACTION_APP_NOTIFICATION = "android.settings.APP_NOTIFICATION_SETTINGS"
_EXTRA_APP_PACKAGE = "android.provider.extra.APP_PACKAGE"


class Availability(str, enum.Enum):
    UNSUPPORTED = "unsupported"                    # not Android / bridge unavailable
    NOTIFICATIONS_BLOCKED = "notifications_blocked"  # the app's notifications are switched off in system settings
    NEEDS_DND_ACCESS = "needs_dnd_access"          # notifications OK, Do Not Disturb access not granted
    READY = "ready"


@dataclass(frozen=True, slots=True)
class DeviceState:
    on_android: bool
    notifications_allowed: bool
    dnd_access_granted: bool


def evaluate(device: DeviceState) -> Availability:
    if not device.on_android:
        return Availability.UNSUPPORTED
    if not device.notifications_allowed:
        return Availability.NOTIFICATIONS_BLOCKED
    if not device.dnd_access_granted:
        return Availability.NEEDS_DND_ACCESS
    return Availability.READY


@dataclass(frozen=True, slots=True)
class UiState:
    """What the Settings row may show. ``action`` is the button that helps the user fix it (``None`` = no button)."""

    status_text: str
    ok: bool
    action: Optional[str]                          # "dnd" | "notifications" | None
    action_label: str = ""


def describe(enabled: bool, availability: Availability) -> UiState:
    """Truthful status text for the Settings row. Never claims more than Android has granted."""
    if availability is Availability.UNSUPPORTED:
        return UiState("Недоступно на цьому пристрої: працює лише на Android.", False, None)
    if availability is Availability.NOTIFICATIONS_BLOCKED:
        return UiState("Сповіщення для застосунку вимкнені в налаштуваннях Android. Увімкніть їх.", False,
                       "notifications", "Відкрити налаштування сповіщень")
    if availability is Availability.NEEDS_DND_ACCESS:
        prefix = "Частково налаштовано. " if enabled else ""
        return UiState(prefix + "Потрібен доступ до режиму «Не турбувати», щоб критичні тривоги могли звучати "
                       "в беззвучному режимі. Android дозволяє надати його лише вам, у системних налаштуваннях.",
                       False, "dnd", "Надати доступ")
    if enabled:
        return UiState("Готово: критичні тривоги можуть звучати в беззвучному режимі згідно з налаштуваннями "
                       "Android (канал «Критичні повітряні тривоги»).", True, None)
    return UiState("Доступ надано. Вимкнено вами.", True, None)


def may_post(enabled: bool, availability: Availability) -> bool:
    """A critical system notification is posted only when the user turned it on AND Android has granted access."""
    return bool(enabled) and availability is Availability.READY


class AndroidCriticalAlerts:
    """pyjnius bridge. UNVERIFIED ON DEVICE. Every public method is exception-safe."""

    def __init__(self, jnius_module: Any = None, log: Callable[[str], None] = lambda _m: None) -> None:
        self._log = log
        self._jnius = jnius_module
        self._channels_ready: set[str] = set()
        if self._jnius is None:
            try:
                import jnius  # type: ignore[import-not-found]
                self._jnius = jnius
            except Exception:  # noqa: BLE001 - not Android / no pyjnius
                self._jnius = None

    # -- helpers --------------------------------------------------------------------------------------------

    def _context(self) -> Any:
        autoclass = self._jnius.autoclass
        for getter in (
            lambda: autoclass("com.flet.serious_python_android.PythonActivity").mActivity,
            lambda: autoclass("android.app.ActivityThread").currentApplication(),
            lambda: autoclass("org.kivy.android.PythonActivity").mActivity,
        ):
            try:
                context = getter()
                if context is not None:
                    return context
            except Exception:  # noqa: BLE001
                continue
        return None

    def _manager(self, context: Any) -> Any:
        Context = self._jnius.autoclass("android.content.Context")
        return context.getSystemService(Context.NOTIFICATION_SERVICE)

    # -- public ---------------------------------------------------------------------------------------------

    def probe(self) -> DeviceState:
        if self._jnius is None:
            return DeviceState(False, False, False)
        try:
            context = self._context()
            if context is None:
                return DeviceState(False, False, False)
            manager = self._manager(context)
            allowed = bool(manager.areNotificationsEnabled())
            granted = bool(manager.isNotificationPolicyAccessGranted())
            return DeviceState(True, allowed, granted)
        except Exception as exc:  # noqa: BLE001
            self._log(f"Критичні тривоги: не вдалося перевірити дозволи: {type(exc).__name__}")
            return DeviceState(False, False, False)

    def _open(self, action: str, with_package: bool = False) -> bool:
        if self._jnius is None:
            return False
        try:
            autoclass = self._jnius.autoclass
            context = self._context()
            Intent = autoclass("android.content.Intent")
            intent = Intent(action)
            if with_package:
                intent.putExtra(_EXTRA_APP_PACKAGE, context.getPackageName())
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Критичні тривоги: не вдалося відкрити системні налаштування: {type(exc).__name__}")
            return False

    def open_dnd_access_settings(self) -> bool:
        return self._open(_ACTION_POLICY_ACCESS)

    def open_notification_settings(self) -> bool:
        return self._open(_ACTION_APP_NOTIFICATION, with_package=True)

    @staticmethod
    def channel_id(vibration: Optional[str] = None) -> str:
        """``None`` = the original channel (kept so nothing created by an earlier build is orphaned). A chosen vibration
        gets its own versioned channel, because a channel's vibration cannot be changed after it is created."""
        if vibration is None:
            return CRITICAL_CHANNEL_ID
        return f"critical_air_alerts_v2_{vibration if vibration in VIBRATION_PATTERNS else 'off'}"

    def _ensure_channel(self, context: Any, manager: Any, vibration: Optional[str] = None) -> bool:
        """Create the critical channel (API 26+). Only called once DND access is granted (see module docstring)."""
        channel_id = self.channel_id(vibration)
        if channel_id in self._channels_ready:
            return True
        autoclass = self._jnius.autoclass
        Build = autoclass("android.os.Build$VERSION")
        if Build.SDK_INT < 26:
            self._channels_ready.add(channel_id)        # no channels before Oreo; the notification itself is used
            return True
        Channel = autoclass("android.app.NotificationChannel")
        channel = Channel(channel_id, CRITICAL_CHANNEL_NAME, _IMPORTANCE_HIGH)
        channel.setDescription("Повітряні тривоги в обраних областях. Можуть звучати в режимі «Не турбувати».")
        channel.setBypassDnd(True)                     # honoured only because access was granted
        if vibration is None or vibration in VIBRATION_PATTERNS:
            channel.enableVibration(True)
            if vibration is not None:
                channel.setVibrationPattern([int(x) for x in vibration_pattern(vibration)])
        else:
            channel.enableVibration(False)
        attrs = autoclass("android.media.AudioAttributes$Builder")()
        attrs.setUsage(_USAGE_ALARM).setContentType(_CONTENT_TYPE_SONIFICATION)
        RingtoneManager = autoclass("android.media.RingtoneManager")
        channel.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM), attrs.build())
        manager.createNotificationChannel(channel)
        self._channels_ready.add(channel_id)
        return True

    def _content_intent(self, context: Any) -> Any:
        """Tapping the notification opens the app. Best effort: a notification without it is still delivered."""
        try:
            autoclass = self._jnius.autoclass
            intent = context.getPackageManager().getLaunchIntentForPackage(context.getPackageName())
            if intent is None:
                return None
            PendingIntent = autoclass("android.app.PendingIntent")
            flags = PendingIntent.FLAG_UPDATE_CURRENT | getattr(PendingIntent, "FLAG_IMMUTABLE", 0)
            return PendingIntent.getActivity(context, 0, intent, flags)
        except Exception:  # noqa: BLE001
            return None

    def post(self, title: str, text: str, notification_id: int = 7001, vibration: Optional[str] = None) -> bool:
        """Post the critical notification. Returns False (never raises) if anything is not in place.

        ``vibration`` is a key of ``notification_options.VIBRATION_PATTERNS`` or ``"off"``; ``None`` keeps the original
        channel (default vibration)."""
        if self._jnius is None:
            return False
        try:
            context = self._context()
            manager = self._manager(context)
            if not (manager.areNotificationsEnabled() and manager.isNotificationPolicyAccessGranted()):
                return False                            # re-checked at post time: access can be revoked any time
            self._ensure_channel(context, manager, vibration)
            autoclass = self._jnius.autoclass
            Build = autoclass("android.os.Build$VERSION")
            Builder = autoclass("android.app.Notification$Builder")
            builder = Builder(context, self.channel_id(vibration)) if Build.SDK_INT >= 26 else Builder(context)
            builder.setSmallIcon(context.getApplicationInfo().icon)
            builder.setContentTitle(title)
            builder.setContentText(text)
            builder.setCategory("alarm")
            builder.setAutoCancel(True)
            intent = self._content_intent(context)
            if intent is not None:
                builder.setContentIntent(intent)
            manager.notify(int(notification_id), builder.build())
            return True
        except Exception as exc:  # noqa: BLE001
            self._log(f"Критичні тривоги: не вдалося показати сповіщення: {type(exc).__name__}")
            return False

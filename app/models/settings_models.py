"""Data model describing persisted user/app settings.

Note: this model no longer carries any Telegram credentials (API ID,
API HASH, session string, phone) -- that integration lives entirely in
the separate server application. It also no longer carries any manual
server-connection fields (address, Device ID, token, an "enabled"
flag): the server connection is now fully automatic (LAN discovery +
self-registration, see app/services/server_client.py) and this
device's credentials, once obtained, are stored separately in
app/storage/device_store.py -- deliberately NOT here, since nothing in
the UI ever displays or edits them anymore.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.config import DEFAULTS
from app.models.notification_options import DEFAULT_SOUND, DEFAULT_VIBRATION, valid_sound, valid_vibration
from app.models.orange_prefs import OrangePrefs
from app.models.ui_prefs import UiPrefs


@dataclass(slots=True)
class AppSettings:
    """All user-configurable settings, persisted locally."""

    alerts_api_token: str = ""
    update_interval_seconds: int = DEFAULTS.UPDATE_INTERVAL_SECONDS
    auto_start_monitoring: bool = DEFAULTS.AUTO_START_MONITORING
    notifications_enabled: bool = DEFAULTS.NOTIFICATIONS_ENABLED
    #: Vibrate when a watched oblast enters air-raid alert. Only has an effect while ``notifications_enabled`` is on.
    vibration_enabled: bool = DEFAULTS.VIBRATION_ENABLED
    #: Show the "threat level changed" toast. Only has an effect while ``notifications_enabled`` is on.
    risk_change_alerts_enabled: bool = DEFAULTS.RISK_CHANGE_ALERTS_ENABLED
    #: Region.value strings the user has selected as their "regions of
    #: interest" -- editable both as chips on the "Рух загроз" map (which
    #: filters/zooms to just this selection) and as checkboxes in
    #: Налаштування's "Сповіщення за областями" section. The same list
    #: also tells AlertService which regions should trigger a sound
    #: notification when they enter alert (see
    #: AlertService.set_watched_regions / main.py's
    #: handle_region_alert_triggered). Empty means no map filter and no
    #: region-triggered notifications.
    watched_regions: list[str] = field(default_factory=list)
    #: Let CRITICAL air-alert notifications sound in silent / Do Not Disturb mode. OFF by default and only effective
    #: when Android has granted the access (see app/services/critical_alerts.py). Never turned on implicitly.
    critical_alerts_silent_mode: bool = False
    #: Sound of alert notifications (key from ``notification_options.SOUNDS``). Applies to the system notification's
    #: channel, so it is also what plays when the app is in the background.
    notification_sound: str = DEFAULT_SOUND
    #: Vibration pattern (key from ``notification_options.VIBRATION_PATTERNS``); used only while ``vibration_enabled``.
    vibration_pattern: str = DEFAULT_VIBRATION
    #: Speak alerts aloud in Ukrainian (Android text-to-speech). OFF by default: nothing starts talking after an
    #: update, and it needs a Ukrainian voice installed on the phone (Settings explains and offers to install it).
    voice_announcements_enabled: bool = False
    #: The oblast whose OFFICIAL alert state ("Тривога" / "Відбій") the main screen shows. ``""`` = the user
    #: has not chosen one: Kyiv Oblast (or the server's stated default) is then displayed. Deliberately
    #: separate from ``watched_regions`` (map focus / notifications) and from the server's channel->oblast
    #: assignments (which are an admin concern on the server).
    selected_region: str = ""
    #: Interface customisation (icon/text sizes, Home section order). Validated field by field on load, so a
    #: damaged value falls back to its default and never breaks the rest of the settings.
    ui_prefs: UiPrefs = field(default_factory=UiPrefs)
    #: The optional ORANGE early-warning level (district / oblast "threat approaching"). Independent of every
    #: official-alert setting above: it can only add informational warnings, never remove a red alert.
    orange_prefs: OrangePrefs = field(default_factory=OrangePrefs)

    def to_dict(self) -> dict:
        """Serialize to a plain dict for JSON storage."""
        return {
            "alerts_api_token": self.alerts_api_token,
            "update_interval_seconds": self.update_interval_seconds,
            "auto_start_monitoring": self.auto_start_monitoring,
            "notifications_enabled": self.notifications_enabled,
            "vibration_enabled": self.vibration_enabled,
            "risk_change_alerts_enabled": self.risk_change_alerts_enabled,
            "watched_regions": list(self.watched_regions),
            "critical_alerts_silent_mode": self.critical_alerts_silent_mode,
            "notification_sound": self.notification_sound,
            "vibration_pattern": self.vibration_pattern,
            "voice_announcements_enabled": self.voice_announcements_enabled,
            "selected_region": self.selected_region,
            "ui_prefs": self.ui_prefs.to_dict(),
            "orange_prefs": self.orange_prefs.to_dict(),
        }

    @staticmethod
    def from_dict(data: object) -> "AppSettings":
        """Deserialize from a plain dict loaded from JSON storage -- never raises.

        Every field is validated on its own: a wrong type, an out-of-range number or an unknown region name
        replaces just that field with its default (or drops just that list item) and leaves the rest of the saved
        settings intact. This matters at start-up: an exception here used to abort ``_initialize`` in main.py
        before the background polling and the server connection were started.

        Silently ignores now-obsolete keys (``api_id``/``api_hash`` from the old direct-Telegram build,
        ``server_url``/``server_device_id``/``server_token``/``server_enabled`` from the old manual-connection
        build) that may still be present in a settings blob persisted by an older app version -- so upgrading
        never crashes on a leftover field, it's just ignored.
        """
        if not isinstance(data, dict):
            return AppSettings()
        return AppSettings(
            alerts_api_token=_valid_text(data.get("alerts_api_token")),
            update_interval_seconds=_valid_interval(data.get("update_interval_seconds")),
            auto_start_monitoring=_valid_flag(data.get("auto_start_monitoring"), DEFAULTS.AUTO_START_MONITORING),
            notifications_enabled=_valid_flag(data.get("notifications_enabled"), DEFAULTS.NOTIFICATIONS_ENABLED),
            # Settings saved by an older build lack these keys -> the defaults (True) keep the old behaviour.
            vibration_enabled=_valid_flag(data.get("vibration_enabled"), DEFAULTS.VIBRATION_ENABLED),
            risk_change_alerts_enabled=_valid_flag(
                data.get("risk_change_alerts_enabled"), DEFAULTS.RISK_CHANGE_ALERTS_ENABLED
            ),
            watched_regions=_valid_region_list(data.get("watched_regions")),
            critical_alerts_silent_mode=data.get("critical_alerts_silent_mode", False) is True,
            # Absent (older build) or not one of the offered choices: the defaults. Never raises.
            notification_sound=valid_sound(data.get("notification_sound", DEFAULT_SOUND)),
            vibration_pattern=valid_vibration(data.get("vibration_pattern", DEFAULT_VIBRATION)),
            voice_announcements_enabled=data.get("voice_announcements_enabled", False) is True,
            # Settings saved before this field existed simply lack it ("" = not chosen -> Kyiv Oblast);
            # an unknown/corrupt value is treated the same way rather than breaking the load.
            selected_region=_valid_region_value(data.get("selected_region", "")),
            # Absent in settings saved by an older build, or damaged: UiPrefs.from_dict gives the defaults.
            ui_prefs=UiPrefs.from_dict(data.get("ui_prefs")),
            # Absent in settings saved by an older build (Orange off, no district), or damaged: the defaults.
            orange_prefs=OrangePrefs.from_dict(data.get("orange_prefs")),
        )

    @staticmethod
    def default() -> "AppSettings":
        """Return a fresh settings instance with default values."""
        return AppSettings()


def _valid_region_value(value: object) -> str:
    """``value`` if it is exactly an oblast's name, else ``""`` (not chosen)."""
    from app.models.alert_models import Region

    return value if isinstance(value, str) and value in {r.value for r in Region} else ""


def _valid_text(value: object) -> str:
    """``value`` if it is a string, else ``""`` (a stored ``None`` must not become the text ``"None"``)."""
    return value if isinstance(value, str) else ""


def _valid_flag(value: object, default: bool) -> bool:
    """``value`` if it is a real bool, else ``default`` (a stored ``"false"`` string is damage, not a choice)."""
    return value if isinstance(value, bool) else default


def _valid_interval(value: object) -> int:
    """A refresh interval in seconds, clamped to the allowed range; anything unreadable -> the default."""
    low, high = DEFAULTS.MIN_UPDATE_INTERVAL_SECONDS, DEFAULTS.MAX_UPDATE_INTERVAL_SECONDS
    if isinstance(value, bool):
        return DEFAULTS.UPDATE_INTERVAL_SECONDS
    try:
        number = int(value)  # type: ignore[arg-type]  # int/float/numeric string; anything else raises
    except (TypeError, ValueError, OverflowError):
        return DEFAULTS.UPDATE_INTERVAL_SECONDS
    return max(low, min(high, number))


def _valid_region_list(value: object) -> list[str]:
    """The known oblast names in ``value``, in stored order, without duplicates (anything else is dropped)."""
    from app.models.alert_models import Region

    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    known = {r.value for r in Region}
    result: list[str] = []
    for item in value:
        if isinstance(item, str) and item in known and item not in result:
            result.append(item)
    return result

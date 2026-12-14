"""The choices offered for notification sound and vibration (shared by Settings, storage and the Android bridge).

Deliberately a closed set of keys: a stored value that is not in the set (damaged / written by a newer build) falls
back to the default instead of breaking the load or reaching the Android bridge.

Sounds are Android's own system sounds (Notification / Alarm / Ringtone defaults). No audio file is bundled with the
app, so none is claimed. Vibration patterns are ``[pause, buzz, pause, buzz, ...]`` in milliseconds, the format of
``android.os.Vibrator`` and ``NotificationChannel.setVibrationPattern``.
"""
from __future__ import annotations

SOUND_DEFAULT = "default"
SOUND_ALARM = "alarm"
SOUND_RINGTONE = "ringtone"
SOUND_NONE = "none"

#: (key, Ukrainian label)
SOUNDS: tuple[tuple[str, str], ...] = (
    (SOUND_DEFAULT, "Стандартний сигнал сповіщення"),
    (SOUND_ALARM, "Сигнал будильника"),
    (SOUND_RINGTONE, "Мелодія дзвінка"),
    (SOUND_NONE, "Без звуку"),
)

VIBRATION_SHORT = "short"
VIBRATION_STANDARD = "standard"
VIBRATION_LONG = "long"

#: key -> (Ukrainian label, pattern in ms). The vibration SWITCH is separate: off means no vibration at all.
VIBRATION_PATTERNS: dict[str, tuple[str, tuple[int, ...]]] = {
    VIBRATION_SHORT: ("Короткий", (0, 250)),
    VIBRATION_STANDARD: ("Стандартний", (0, 500, 250, 500)),
    VIBRATION_LONG: ("Тривалий", (0, 900, 300, 900, 300, 900)),
}

DEFAULT_SOUND = SOUND_DEFAULT
DEFAULT_VIBRATION = VIBRATION_STANDARD


def valid_sound(value: object) -> str:
    return value if isinstance(value, str) and value in dict(SOUNDS) else DEFAULT_SOUND


def valid_vibration(value: object) -> str:
    return value if isinstance(value, str) and value in VIBRATION_PATTERNS else DEFAULT_VIBRATION


def sound_label(key: str) -> str:
    return dict(SOUNDS)[valid_sound(key)]


def vibration_label(key: str) -> str:
    return VIBRATION_PATTERNS[valid_vibration(key)][0]


def vibration_pattern(key: str) -> tuple[int, ...]:
    return VIBRATION_PATTERNS[valid_vibration(key)][1]

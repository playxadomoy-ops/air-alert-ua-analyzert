"""Truthful status lines for the notification permissions shown in Settings. Pure functions, unit-tested.

Rule: say only what was actually observed. "Allowed" means Android reports notifications enabled for the app; it does
NOT promise delivery while the OS has frozen or killed the app (stated in the text), and a missing Ukrainian voice is
reported as missing, never as ready.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.services.android_notifier import VoiceState

NO_BACKGROUND_SERVICE_NOTE = (
    "Застосунок не має фонової служби: якщо його закрити свайпом або Android його зупинить, сповіщень не буде, "
    "доки ви його не відкриєте."
)


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    ok: bool
    action: Optional[str] = None           # name passed to the Settings action callback
    action_label: str = ""


def describe_system(on_android: bool, allowed: bool, has_selection: bool = True) -> Line:
    if on_android and allowed and not has_selection:
        return Line("Жодну область не обрано, тому тривоги НЕ надсилатимуться. Позначте потрібні у вкладці "
                    "«Області та райони» (головна область сама по собі не вмикає сповіщення).", False)
    if not on_android:
        return Line("Системні сповіщення доступні лише на Android. Тут тривоги показуються всередині застосунку.", False)
    if allowed:
        return Line("Android дозволяє застосунку показувати сповіщення. Це не гарантує їх доставку, коли застосунок "
                    "згорнуто або зупинено системою (див. нижче).", True)
    return Line("Системні сповіщення заблоковано. Без них тривоги видно лише у відкритому застосунку. "
                "Дозвіл можете дати лише ви.", False, "request_permission", "Дозволити сповіщення")


def describe_voice(state: Optional[VoiceState]) -> tuple[str, bool, bool]:
    """(text, ok, show the "install a voice" button)."""
    if state is None:
        return ("Український голос ще не перевірявся. Натисніть «Прослухати голос».", False, False)
    if state is VoiceState.UNSUPPORTED:
        return ("Голосові оголошення недоступні: потрібен Android із синтезатором мовлення.", False, False)
    if state is VoiceState.SUSPENDED:
        return ("Під час попереднього запуску голосу застосунок закрився, тому автоматичне озвучення призупинено. "
                "Натисніть «Прослухати голос», щоб спробувати знову.", False, False)
    if state is VoiceState.STARTING:
        return ("Перевіряю український голос…", False, False)
    if state is VoiceState.READY:
        return ("Український голос доступний.", True, False)
    if state is VoiceState.NEEDS_VOICE_DATA:
        return ("На телефоні немає українського голосу: оголошення не звучатимуть, доки ви його не встановите.",
                False, True)
    return ("Не вдалося запустити синтезатор мовлення.", False, False)


def describe_background(ignoring_battery_optimizations: Optional[bool]) -> tuple[str, bool, bool]:
    """(text, ok, show the button). ``None`` = unknown / not Android."""
    if ignoring_battery_optimizations is None:
        return (NO_BACKGROUND_SERVICE_NOTE, False, False)
    if ignoring_battery_optimizations:
        return ("Економію батареї для застосунку вимкнено, тож Android рідше його зупиняє. На Samsung також "
                "перевірте «Батарея → Обмеження у фоні»: застосунок не має бути серед «сплячих». "
                + NO_BACKGROUND_SERVICE_NOTE, True, False)
    return ("Android може зупиняти застосунок у фоні, і тоді сповіщень не буде. Дозвольте роботу без обмежень "
            "у налаштуваннях батареї. " + NO_BACKGROUND_SERVICE_NOTE, False, True)

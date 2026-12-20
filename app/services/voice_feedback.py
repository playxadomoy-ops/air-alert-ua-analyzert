"""What actually happened to a spoken sentence, as far as Android can say.

``playing`` means the synthesizer reported ``isSpeaking()``. It is NOT proof that anybody could hear it (volume,
silent mode, routing), and a build without a Java callback cannot learn more.
"""
from __future__ import annotations

import asyncio

from app.services.android_notifier import VoiceState

PENDING, PLAYING, UNCONFIRMED = "pending", "playing", "unconfirmed"
DISABLED, UNSUPPORTED, NO_VOICE = "disabled", "unsupported", "no_voice"
INIT_FAILED, SUSPENDED, FAILED, REAL_ALERT = "init_failed", "suspended", "failed", "real_alert"

MESSAGES_UK = {
    PLAYING: "Android повідомив, що синтезатор озвучує. Якщо не чути, перевірте гучність сповіщень.",
    UNCONFIRMED: "Текст передано синтезатору, але відтворення не підтверджено.",
    UNSUPPORTED: "Голосові оголошення доступні лише на Android.",
    NO_VOICE: "На телефоні немає українського голосу.",
    INIT_FAILED: "Не вдалося запустити синтезатор мовлення.",
    SUSPENDED: "Голос призупинено після збою. Натисніть «Прослухати голос».",
    FAILED: "Синтезатор не зміг озвучити текст.",
}
_POLL_SECONDS = 0.25
#: Longer than the engine's own 10 s start-up timeout.
_TIMEOUT_SECONDS = 14.0


async def await_playback(notifier, accepted: bool, sleep=asyncio.sleep) -> str:
    """Follow a sentence just handed to ``notifier.speak`` (``accepted`` is what it returned)."""
    for _ in range(int(_TIMEOUT_SECONDS / _POLL_SECONDS)):
        state = notifier.voice_state
        if state is VoiceState.NEEDS_VOICE_DATA:
            return NO_VOICE
        if state is VoiceState.ERROR:
            return INIT_FAILED
        if state is VoiceState.SUSPENDED:
            return SUSPENDED
        if state is VoiceState.UNSUPPORTED:
            return UNSUPPORTED
        if state is VoiceState.READY:
            if not accepted or notifier.speech_failed:
                return FAILED
            if notifier.speaking():
                return PLAYING
        await sleep(_POLL_SECONDS)
    return UNCONFIRMED

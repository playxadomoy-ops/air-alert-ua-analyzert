"""Runs AndroidNotifier through REAL pyjnius on a JVM holding stubs with Android's method signatures.
It checks argument conversion (what a fake ``jnius`` cannot), not Android behaviour."""
import json
import sys

import jnius_config

jnius_config.set_classpath(sys.argv[1])
import jnius  # noqa: E402

from app.services.android_notifier import AndroidNotifier  # noqa: E402

logs: list[str] = []
notifier = AndroidNotifier(jnius, log=logs.append, spawn=lambda fn: None)
notifier._detach_thread = lambda: None
normal = notifier.post_notification("Тривога", "Київська область", sound="alarm", vibration="off")
manager = jnius.autoclass("android.content.Context").manager
title, text = manager.lastTitle, manager.lastText
critical = notifier.post_notification("Критична", "текст", sound="alarm", vibration="off", critical=True)
notifier.start_voice()
notifier._sleep = lambda _s: None
notifier._await_tts()
spoke = notifier.speak("Увага! Перевірка")
print(json.dumps({"normal": normal, "critical": critical, "posted": manager.posted, "title": title, "text": text,
                  "spoke": spoke, "spoken": jnius.autoclass("android.speech.tts.TextToSpeech").lastSpoken,
                  "voice": notifier.voice_state.value, "logs": logs}, ensure_ascii=False))

"""The Android bridge through REAL pyjnius and a REAL JVM (stubs with Android's signatures, see ``java_stubs``).

The fake ``jnius`` used elsewhere accepts any argument, so it cannot catch a Python value Java would refuse.
Skipped without a JDK and pyjnius (``pip install pyjnius``). This is NOT a device test.
"""
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent


@pytest.mark.skipif(not shutil.which("javac") or importlib.util.find_spec("jnius") is None,
                    reason="needs a JDK and pyjnius")
def test_notification_and_speech_calls_are_accepted_by_java(tmp_path):
    sources = [str(p) for p in (TESTS / "java_stubs").rglob("*.java")]
    subprocess.run(["javac", "-encoding", "utf-8", "-d", str(tmp_path), *sources], check=True)
    run = subprocess.run([sys.executable, str(TESTS / "jvm_probe.py"), str(tmp_path)], cwd=TESTS.parent,
                         env={**__import__("os").environ, "PYTHONPATH": str(TESTS.parent)},
                         capture_output=True, text=True, timeout=120, check=True)
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result["normal"] and result["critical"] and result["posted"] == 2, result
    assert (result["title"], result["text"]) == ("Тривога", "Київська область")
    assert result["voice"] == "ready" and result["spoke"] and result["spoken"] == "Увага! Перевірка", result

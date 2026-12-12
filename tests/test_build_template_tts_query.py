"""Android 11+ cannot bind a text-to-speech engine unless the manifest has the TTS_SERVICE <queries> entry.

Flet 0.28.3's stock template lacks it, so the build must use the patched template. These tests guard the patch logic
and the wiring in pyproject / CI; whether a given APK really contains the entry must be checked on the built APK.
"""
import re
import tomllib
from pathlib import Path

import pytest

from tools.prepare_build_template import MARKER, patch_manifest_text

ROOT = Path(__file__).resolve().parent.parent
STOCK = """<manifest xmlns:android="http://schemas.android.com/apk/res/android">
    <uses-permission android:name="android.permission.INTERNET" />
    <application
        android:label="x">
    </application>
</manifest>
"""


def test_the_patch_adds_the_query_before_application_and_is_idempotent():
    patched = patch_manifest_text(STOCK)
    assert MARKER in patched and patched.index("<queries>") < patched.index("<application")
    assert patch_manifest_text(patched) == patched
    assert patched.count("<queries>") == 1


@pytest.mark.parametrize("manifest", ["<manifest></manifest>", STOCK + "<application/>",
                                      STOCK.replace("<application", "<queries></queries><application")])
def test_an_unexpected_manifest_is_refused_not_guessed_at(manifest):
    with pytest.raises(RuntimeError):
        patch_manifest_text(manifest)


def test_pyproject_uses_the_patched_template_and_ci_prepares_it_before_building():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert cfg["tool"]["flet"]["template"]["url"] == "build/android_template"
    ci = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert ci.index("prepare_build_template.py") < ci.index("flet build apk")

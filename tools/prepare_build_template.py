"""Prepare the Flet Android build template with the <queries> entry that Android text-to-speech needs.

Why: since Android 11 an app can only bind to a text-to-speech engine if its manifest declares
``<queries><intent><action android:name="android.intent.action.TTS_SERVICE"/></intent></queries>``. Flet 0.28.3's
stock Android template has no <queries> block and ``flet build`` has no option to add one, so ``TextToSpeech`` never
connects, and every spoken announcement and the "Прослухати голос" button silently do nothing.

``pyproject.toml`` points ``tool.flet.template.url`` at the directory made here, so run this ONCE before
``flet build`` (the CI workflow does). Without it ``flet build`` stops with "template not found" -- deliberately,
rather than quietly producing an APK that cannot speak.

    python tools/prepare_build_template.py            # clones flet-build-template 0.28.3 into build/android_template
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

FLET_VERSION = "0.28.3"
TEMPLATE_REPO = "https://github.com/flet-dev/flet-build-template"
TARGET = Path(__file__).resolve().parent.parent / "build" / "android_template"
MANIFEST = Path("{{cookiecutter.out_dir}}/android/app/src/main/AndroidManifest.xml")
MARKER = "android.intent.action.TTS_SERVICE"
QUERIES = """    <queries>
        <intent>
            <action android:name="android.intent.action.TTS_SERVICE" />
        </intent>
    </queries>
"""


def patch_manifest_text(text: str) -> str:
    """Insert the TTS query before ``<application``; idempotent; refuses a manifest it does not understand."""
    if MARKER in text:
        return text
    if text.count("<application") != 1:
        raise RuntimeError("Unexpected AndroidManifest.xml in the Flet template: no single <application> element.")
    if "<queries>" in text:
        raise RuntimeError("The template already has a <queries> block: add the TTS_SERVICE intent to it by hand.")
    head, tail = text.split("<application", 1)
    return head.rstrip(" ") + QUERIES + "    <application" + tail


def main(target: Path = TARGET) -> int:
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "--depth", "1", "--branch", FLET_VERSION, TEMPLATE_REPO, str(target)],
                       check=True)
    manifest = target / MANIFEST
    original = manifest.read_text(encoding="utf-8")
    patched = patch_manifest_text(original)
    if patched != original:
        manifest.write_text(patched, encoding="utf-8")
    print(f"{manifest}: TTS_SERVICE query {'added' if patched != original else 'already present'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

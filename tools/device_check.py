"""Collect evidence about the WebView map from a real Android phone over adb. It measures; it does not judge.

    python tools/device_check.py snapshot <label>    # memory, CPU, crash/WebView log, screenshot
    python tools/device_check.py trace <label>       # 20 s Perfetto trace: drag and pinch while it records
    add --serial XXXX when two phones are connected

Results go to device_results/<model>/. WebView renderer processes are listed for the whole phone, because their names
do not say which app owns them: close other apps first and compare with the "app_closed" snapshot.
"""
from __future__ import annotations

import argparse
import csv
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def adb(serial: str | None, *args: str, binary: bool = False):
    cmd = ["adb", *(["-s", serial] if serial else []), *args]
    done = subprocess.run(cmd, capture_output=True, timeout=90)
    if done.returncode:
        sys.exit(f"{' '.join(cmd)}\n{done.stderr.decode(errors='replace')}")
    return done.stdout if binary else done.stdout.decode(errors="replace")


def total_pss_kb(meminfo: str) -> int | None:
    match = re.search(r"TOTAL PSS:\s+(\d+)", meminfo) or re.search(r"^\s*TOTAL\s+(\d+)", meminfo, re.M)
    return int(match.group(1)) if match else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("snapshot", "trace"))
    parser.add_argument("label")
    parser.add_argument("--serial")
    a = parser.parse_args()

    model = re.sub(r"\W+", "_", adb(a.serial, "shell", "getprop", "ro.product.model").strip()) or "device"
    out = Path("device_results") / model
    out.mkdir(parents=True, exist_ok=True)

    if a.action == "trace":
        remote = f"/data/misc/perfetto-traces/{a.label}.pftrace"
        print("Recording 20 s: drag and pinch now...")
        adb(a.serial, "shell", "perfetto", "-o", remote, "-t", "20s",
            "sched", "freq", "gfx", "view", "webview", "input")
        adb(a.serial, "pull", remote, str(out / f"{a.label}.pftrace"))
        print(f"Saved. Open {out / (a.label + '.pftrace')} at https://ui.perfetto.dev")
        return

    package = next((line.split(":", 1)[1].strip() for line in adb(a.serial, "shell", "pm", "list", "packages").splitlines()
                    if "airalert" in line), None)
    if package is None:
        sys.exit("The app is not installed (no package containing 'airalert').")

    processes = []
    for line in adb(a.serial, "shell", "ps", "-A", "-o", "PID,NAME").splitlines()[1:]:
        pid, _, name = line.strip().partition(" ")
        name = name.strip()
        if name.startswith(package):
            processes.append(("app", pid, name))
        elif "sandboxed_process" in name and "webview" in name.lower():
            processes.append(("webview_renderer", pid, name))

    report, rows = [], []
    for kind, pid, name in processes:
        meminfo = adb(a.serial, "shell", "dumpsys", "meminfo", pid)
        rows.append((datetime.now().isoformat(timespec="seconds"), a.label, kind, pid, name, total_pss_kb(meminfo)))
        report.append(f"===== {kind} {name} (pid {pid})\n{meminfo}")
    top = adb(a.serial, "shell", "top", "-b", "-n", "1")
    report.append("===== CPU (one sample)\n" + "\n".join(
        line for line in top.splitlines() if "%" in line[:400] and ("airalert" in line or "sandbox" in line or "PID" in line)))
    log = adb(a.serial, "logcat", "-d", "-t", "1500")
    wanted = re.compile(r"chromium|WebView|AndroidRuntime|lowmemorykiller|lmkd|\bGL\b|flutter|airalert", re.I)
    report.append("===== logcat\n" + "\n".join(line for line in log.splitlines() if wanted.search(line)))

    (out / f"{a.label}.txt").write_text("\n".join(report), encoding="utf-8")
    (out / f"{a.label}.png").write_bytes(adb(a.serial, "exec-out", "screencap", "-p", binary=True))
    summary = out / "memory.csv"
    new = not summary.exists()
    with summary.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new:
            writer.writerow(("time", "label", "kind", "pid", "process", "total_pss_kb"))
        writer.writerows(rows)
    if not processes:
        print("No app or WebView process is running.")
    for row in rows:
        print(f"{row[2]:17} {row[5]} KB  {row[4]}")
    print(f"Saved to {out}")


if __name__ == "__main__":
    main()

"""Optional macOS launchd registration for the daily research run (US business days, default 19:00 Eastern).

Scheduling is optional: `fixed-income-lab daily` can be run by hand, from cron or from any other scheduler. The launchd
label comes from `[schedule] label`.

launchd fires on the machine's local clock, so installation checks that the system timezone matches
the configured one. A missed slot (machine asleep) runs once on wake. Holidays still run: the
refresh simply finds no new observation, and the report states the latest observation date.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
from pathlib import Path

from fixed_income_lab.config import Settings


def plist_path(label: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def system_timezone() -> str | None:
    try:
        target = os.readlink("/etc/localtime")
    except OSError:
        return None
    return target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else None


def build_plist(settings: Settings) -> dict:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    logs = settings.root / "data" / "logs"
    return {
        "Label": settings.schedule_label,
        "ProgramArguments": [uv, "run", "--project", str(settings.root), "fixed-income-lab", "daily"],
        "WorkingDirectory": str(settings.root),
        "StartCalendarInterval": [
            {"Weekday": wd, "Hour": settings.schedule_hour, "Minute": settings.schedule_minute} for wd in range(1, 6)
        ],
        "EnvironmentVariables": {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:"
                                         + str(Path.home() / ".local" / "bin")},
        "StandardOutPath": str(logs / "daily.out.log"),
        "StandardErrorPath": str(logs / "daily.err.log"),
        "LowPriorityIO": True,
        "Nice": 10,
    }


def install(settings: Settings, force: bool = False) -> Path:
    tz = system_timezone()
    if tz != settings.schedule_timezone and not force:
        raise RuntimeError(f"system timezone {tz!r} differs from configured {settings.schedule_timezone!r}; "
                           "launchd uses local time. Adjust [schedule] hour or pass --force.")
    (settings.root / "data" / "logs").mkdir(parents=True, exist_ok=True)
    label = settings.schedule_label
    path = plist_path(label)
    path.parent.mkdir(parents=True, exist_ok=True)
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{label}"], capture_output=True)
    with path.open("wb") as fh:
        plistlib.dump(build_plist(settings), fh)
    subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(path)], check=True, capture_output=True)
    return path


def uninstall(label: str) -> None:
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
    plist_path(label).unlink(missing_ok=True)


def status(label: str) -> str:
    res = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, text=True)
    if res.returncode != 0:
        return "not installed"
    keep = [ln.strip() for ln in res.stdout.splitlines()
            if any(k in ln for k in ("state =", "last exit code", "runs =", "path ="))]
    return "installed\n" + "\n".join(keep)

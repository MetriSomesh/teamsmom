"""Lightweight macOS Microsoft Teams call detector and native notification helper."""

from __future__ import annotations

import platform
import subprocess
import threading
from typing import Callable

_IDLE_TITLES = {
    "microsoft teams",
    "chat | microsoft teams",
    "calendar | microsoft teams",
    "activity | microsoft teams",
    "teams | microsoft teams",
    "calls | microsoft teams",
    "files | microsoft teams",
}


def detect_teams_meeting_title() -> str | None:
    """Return active Microsoft Teams meeting window title on macOS via AppleScript, else None."""
    if platform.system() != "Darwin":
        return None
    script = (
        'tell application "System Events"\n'
        '  if exists (processes where name is "Microsoft Teams") then\n'
        '    tell process "Microsoft Teams"\n'
        '      get name of every window\n'
        '    end tell\n'
        '  end if\n'
        'end tell'
    )
    try:
        proc = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        for raw in proc.stdout.strip().split(","):
            title = raw.strip()
            low = title.lower()
            if not title or low in _IDLE_TITLES or low == "missing value":
                continue
            if "meeting" in low or "call with" in low or "|" in title:
                cleaned = title.replace("| Microsoft Teams", "").replace("Microsoft Teams", "").strip(" |-")
                if cleaned and cleaned.lower() not in {"chat", "calendar", "activity", "teams", "calls", "files", "search"}:
                    return cleaned
    except Exception:
        return None
    return None


def show_macos_notification(title: str, message: str) -> None:
    """Display a native macOS Notification Center banner via osascript."""
    if platform.system() != "Darwin":
        return
    esc_title = title.replace("\\", "\\\\").replace('"', '\\"')
    esc_msg = message.replace("\\", "\\\\").replace('"', '\\"')
    try:
        subprocess.Popen(
            ["osascript", "-e", f'display notification "{esc_msg}" with title "{esc_title}"'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


class TeamsCallWatcher:
    """Polls Microsoft Teams window titles gently on macOS and notifies once per call."""

    def __init__(
        self,
        on_meeting_detected: Callable[[str], None],
        *,
        interval_seconds: float = 6.0,
        should_notify: Callable[[], bool] | None = None,
    ) -> None:
        self.on_meeting_detected = on_meeting_detected
        self.interval_seconds = interval_seconds
        self.should_notify = should_notify
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_title: str | None = None

    def start(self) -> None:
        if platform.system() != "Darwin":
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="teams-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            title = detect_teams_meeting_title()
            if title and title != self._last_title:
                self._last_title = title
                if self.should_notify is None or self.should_notify():
                    self.on_meeting_detected(title)
            elif not title:
                self._last_title = None
            self._stop.wait(self.interval_seconds)

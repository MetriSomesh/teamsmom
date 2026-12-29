"""Lightweight Windows Microsoft Teams call detector and subtle notification helper."""

from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from typing import Callable

# Heuristic: visible window titles used by Microsoft Teams active call / meeting windows.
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
    """Return active Microsoft Teams meeting window title if one is open, else None."""
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return None

    found: list[str] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        low = title.lower()
        if "microsoft teams" not in low:
            return True
        if low in _IDLE_TITLES:
            return True
        # Active meetings on Teams usually have a dedicated window containing " | Microsoft Teams"
        # with the meeting name, or "(Meeting)" / "Call with".
        if "meeting" in low or "call with" in low or "|" in title:
            cleaned = title.replace("| Microsoft Teams", "").replace("Microsoft Teams", "").strip(" |-")
            if cleaned and cleaned.lower() not in {"chat", "calendar", "activity", "teams", "calls", "files", "search"}:
                found.append(cleaned)
                return False
        return True

    try:
        user32.EnumWindows(_enum_cb, 0)
    except Exception:
        return None
    return found[0] if found else None


def show_windows_toast(title: str, message: str) -> None:
    """Fire a subtle native Windows toast notification via PowerShell (zero extra packages)."""
    safe_title = title.replace("'", "''")
    safe_msg = message.replace("'", "''")
    script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
        "$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$nodes = $template.GetElementsByTagName('text');"
        f"$nodes.Item(0).AppendChild($template.CreateTextNode('{safe_title}')) > $null;"
        f"$nodes.Item(1).AppendChild($template.CreateTextNode('{safe_msg}')) > $null;"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template);"
        "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('TeamsMoM');"
        "$notifier.Show($toast);"
    )
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


class TeamsCallWatcher:
    """Polls visible window titles gently (~every 6 s, <0.05% CPU) and notifies once per call."""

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

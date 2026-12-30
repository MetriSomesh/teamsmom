"""Interactive Textual studio CLI for live Teams meeting listening and Antigravity bridging."""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from rich.markup import escape
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, Label, RichLog, Select, Static

from .audio import (
    AudioChunk,
    DualAudioCapture,
    SessionAudioRecorder,
    find_unfinished_sessions,
    list_audio_devices,
    test_audio_devices,
)
from .bridge import AntigravityBridge
from .config import AppConfig, save_config
from .html_renderer import delete_meeting, list_meetings, render_meeting_html, update_archive_index
from .transcriber import LiveTranscriber, TranscriptEntry, format_ts
from .watcher import TeamsCallWatcher, show_macos_notification


def _meter_bar(level: float, width: int = 14) -> str:
    clamped = max(0.0, min(1.0, level))
    filled = int(round(clamped * width))
    return "█" * filled + "░" * (width - filled)


class SettingsModal(ModalScreen[bool]):
    """Modal for configuring identity, output folder, Whisper, and Antigravity settings."""

    CSS = """
    SettingsModal {
        align: center middle;
        background: rgba(10, 10, 9, 0.72);
    }
    #settings-card {
        width: 92;
        height: auto;
        max-height: 94%;
        background: #1a1a17;
        border: solid #e06d4f;
        padding: 1 2;
        overflow-y: auto;
    }
    #settings-card Label {
        margin-top: 0;
        color: #a29f95;
    }
    #settings-card Input, #settings-card Select {
        width: 100%;
    }
    .settings-row {
        height: auto;
        margin-top: 0;
    }
    .settings-col {
        width: 1fr;
        height: auto;
        margin-right: 1;
    }
    .settings-col-last {
        width: 1fr;
        height: auto;
    }
    .field-block {
        height: auto;
        margin-top: 0;
    }
    .modal-title {
        color: #eceae2;
        text-style: bold;
        margin-bottom: 1;
    }
    .modal-buttons {
        height: auto;
        margin-top: 1;
        align: right middle;
    }
    .modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, cfg: AppConfig, models: list[tuple[str, str]]) -> None:
        super().__init__()
        self.cfg = cfg
        self.models = models

    def compose(self) -> ComposeResult:
        model_options = [("Latest available (auto)", "latest")]
        for mid, label in self.models:
            model_options.append((f"{label} [{mid}]", mid))
        if self.cfg.model_preference != "latest" and all(v != self.cfg.model_preference for _, v in model_options):
            model_options.append((self.cfg.model_preference, self.cfg.model_preference))

        with Vertical(id="settings-card"):
            yield Static("SETTINGS", classes="modal-title")
            with Horizontal(classes="settings-row"):
                with Vertical(classes="settings-col"):
                    yield Label("Your name (for Assigned to You)")
                    yield Input(value=self.cfg.user_name, placeholder="e.g. Somesh", id="set-name")
                with Vertical(classes="settings-col-last"):
                    yield Label("Aliases (comma separated)")
                    yield Input(value=", ".join(self.cfg.user_aliases), placeholder="e.g. Sam, S. Kulkarni", id="set-aliases")
            with Vertical(classes="field-block"):
                yield Label("Team glossary (names, acronyms, project codes, comma separated)")
                yield Input(
                    value=", ".join(self.cfg.glossary),
                    placeholder="e.g. Priya, Rohan, Phoenix API, OKR",
                    id="set-glossary",
                )
            with Horizontal(classes="settings-row"):
                with Vertical(classes="settings-col"):
                    yield Label("Output folder for HTML MoM pages")
                    yield Input(value=self.cfg.output_dir, id="set-outdir")
                with Vertical(classes="settings-col-last"):
                    yield Label("Antigravity model")
                    yield Select(options=model_options, value=self.cfg.model_preference, id="set-model")
            with Horizontal(classes="settings-row"):
                with Vertical(classes="settings-col"):
                    yield Label("Keep audio MP3 for replay")
                    yield Select(
                        options=[("Yes (32 kbps MP3 beside HTML)", "yes"), ("No (HTML only)", "no")],
                        value="yes" if self.cfg.keep_audio_mp3 else "no",
                        id="set-keep-mp3",
                    )
                with Vertical(classes="settings-col-last"):
                    yield Label("Teams call reminder")
                    yield Select(
                        options=[("On (gentle toast)", "on"), ("Off", "off")],
                        value="on" if self.cfg.teams_watch else "off",
                        id="set-watch",
                    )
            with Horizontal(classes="settings-row"):
                with Vertical(classes="settings-col"):
                    yield Label("Transcription engine")
                    yield Select(
                        options=[
                            ("Antigravity Audio (Low CPU)", "antigravity"),
                            ("Local Whisper (Offline live)", "whisper"),
                        ],
                        value=self.cfg.transcription_mode if self.cfg.transcription_mode in {"antigravity", "whisper"} else "antigravity",
                        id="set-engine",
                    )
                with Vertical(classes="settings-col-last"):
                    yield Label("Whisper model (if Local)")
                    yield Select(
                        options=[
                            ("small (fast EN/HI/MR)", "small"),
                            ("medium (stronger HI/MR)", "medium"),
                            ("large-v3-turbo (best mixed)", "large-v3-turbo"),
                        ],
                        value=self.cfg.whisper_model if self.cfg.whisper_model in {"small", "medium", "large-v3-turbo"} else "small",
                        id="set-whisper",
                    )
            with Horizontal(classes="settings-row"):
                with Vertical(classes="settings-col"):
                    yield Label("Language mode")
                    yield Select(
                        options=[
                            ("Auto: EN/HI/MR mixed", "auto"),
                            ("English only", "en"),
                            ("Hindi", "hi"),
                            ("Marathi", "mr"),
                        ],
                        value=self.cfg.language_mode if self.cfg.language_mode in {"auto", "en", "hi", "mr"} else "auto",
                        id="set-lang",
                    )
                with Vertical(classes="settings-col-last"):
                    yield Label("Reasoning effort")
                    yield Select(
                        options=[("medium", "medium"), ("low", "low"), ("high", "high")],
                        value=self.cfg.effort if self.cfg.effort in {"low", "medium", "high"} else "medium",
                        id="set-effort",
                    )
            with Horizontal(classes="modal-buttons"):
                yield Button("Cancel", id="set-cancel")
                yield Button("Save", variant="primary", id="set-save")

    @on(Button.Pressed, "#set-cancel")
    def on_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#set-save")
    def on_save(self) -> None:
        self.cfg.user_name = self.query_one("#set-name", Input).value.strip()
        aliases_raw = self.query_one("#set-aliases", Input).value
        self.cfg.user_aliases = [a.strip() for a in aliases_raw.split(",") if a.strip()]
        glossary_raw = self.query_one("#set-glossary", Input).value
        self.cfg.glossary = [g.strip() for g in glossary_raw.split(",") if g.strip()]
        outdir = self.query_one("#set-outdir", Input).value.strip()
        if outdir:
            self.cfg.output_dir = str(Path(outdir).expanduser().resolve())
        keep_mp3 = self.query_one("#set-keep-mp3", Select).value
        if isinstance(keep_mp3, str):
            self.cfg.keep_audio_mp3 = keep_mp3 == "yes"
        watch_val = self.query_one("#set-watch", Select).value
        if isinstance(watch_val, str):
            self.cfg.teams_watch = watch_val == "on"
        engine_val = self.query_one("#set-engine", Select).value
        if isinstance(engine_val, str):
            self.cfg.transcription_mode = engine_val
        whisper_val = self.query_one("#set-whisper", Select).value
        if isinstance(whisper_val, str):
            self.cfg.whisper_model = whisper_val
        lang_val = self.query_one("#set-lang", Select).value
        if isinstance(lang_val, str):
            self.cfg.language_mode = lang_val
        model_val = self.query_one("#set-model", Select).value
        if isinstance(model_val, str):
            self.cfg.model_preference = model_val
        effort_val = self.query_one("#set-effort", Select).value
        if isinstance(effort_val, str):
            self.cfg.effort = effort_val
        save_config(self.cfg)
        self.dismiss(True)


class DevicesModal(ModalScreen[bool]):
    """Modal for selecting Microphone and WASAPI Loopback output devices."""

    CSS = """
    DevicesModal {
        align: center middle;
        background: rgba(10, 10, 9, 0.72);
    }
    #dev-card {
        width: 76;
        height: auto;
        background: #1a1a17;
        border: solid #7faf8e;
        padding: 1 2;
    }
    #dev-card Label {
        margin-top: 1;
        color: #a29f95;
    }
    #dev-card Select {
        width: 100%;
    }
    .modal-title {
        color: #eceae2;
        text-style: bold;
        margin-bottom: 1;
    }
    #dev-test-result {
        margin-top: 1;
        color: #a29f95;
        height: auto;
    }
    .modal-buttons {
        height: auto;
        margin-top: 2;
        align: right middle;
    }
    .modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, cfg: AppConfig) -> None:
        super().__init__()
        self.cfg = cfg

    def compose(self) -> ComposeResult:
        try:
            mics, loops = list_audio_devices()
        except Exception as exc:
            mics, loops = [], []
            err = str(exc)
        else:
            err = ""

        mic_opts: list[tuple[str, int]] = [("Auto default microphone", -1)]
        for d in mics:
            tag = " [default]" if d.is_default else ""
            mic_opts.append((f"{d.name}{tag} ({d.sample_rate}Hz)", d.index))

        loop_opts: list[tuple[str, int]] = [("Auto BlackHole / virtual loopback", -1)]
        for d in loops:
            tag = " [default]" if d.is_default else ""
            loop_opts.append((f"{d.name}{tag} ({d.sample_rate}Hz)", d.index))

        mic_val = self.cfg.mic_device_index if self.cfg.mic_device_index is not None else -1
        loop_val = self.cfg.loopback_device_index if self.cfg.loopback_device_index is not None else -1
        if all(v != mic_val for _, v in mic_opts):
            mic_val = -1
        if all(v != loop_val for _, v in loop_opts):
            loop_val = -1

        with Vertical(id="dev-card"):
            yield Static("AUDIO DEVICES", classes="modal-title")
            if err:
                yield Static(f"[red]Device enumeration error: {escape(err)}[/red]")
            yield Label("Microphone (tagged YOU)")
            yield Select(options=mic_opts, value=mic_val, id="dev-mic")
            yield Label("System Loopback for Teams audio (BlackHole 2ch, tagged TEAMS)")
            yield Select(options=loop_opts, value=loop_val, id="dev-loop")
            yield Static("Press Test Devices to verify both channels before a call.", id="dev-test-result")
            with Horizontal(classes="modal-buttons"):
                yield Button("Test Devices", id="dev-test")
                yield Button("Cancel", id="dev-cancel")
                yield Button("Apply", variant="primary", id="dev-save")

    @on(Button.Pressed, "#dev-test")
    def on_test(self) -> None:
        mic_val = self.query_one("#dev-mic", Select).value
        loop_val = self.query_one("#dev-loop", Select).value
        mic_idx = None if mic_val == -1 or not isinstance(mic_val, int) else mic_val
        loop_idx = None if loop_val == -1 or not isinstance(loop_val, int) else loop_val
        self.query_one("#dev-test-result", Static).update("Testing mic & loopback (1.4s)...")
        self._run_device_test_bg(mic_idx, loop_idx)

    @work(thread=True)
    def _run_device_test_bg(self, mic_idx: int | None, loop_idx: int | None) -> None:
        res = test_audio_devices(mic_idx, loop_idx, duration_seconds=1.4)
        lines: list[str] = []
        for sp, label in (("YOU", "Mic"), ("TEAMS", "Loopback")):
            info = res.get(sp, {})
            if info.get("ok"):
                bar = _meter_bar(float(info.get("peak", 0.0)), width=10)
                lines.append(f"[#7faf8e]OK[/] {label}: {escape(str(info.get('name', '')))}  {bar}")
            else:
                lines.append(f"[#e06d4f]ERR[/] {label}: {escape(str(info.get('error', 'Failed')))}")
        text = "\n".join(lines)
        try:
            self.app.call_from_thread(self._set_test_result, text)
        except Exception:
            pass

    def _set_test_result(self, markup: str) -> None:
        try:
            self.query_one("#dev-test-result", Static).update(markup)
        except Exception:
            pass

    @on(Button.Pressed, "#dev-cancel")
    def on_cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#dev-save")
    def on_save(self) -> None:
        mic_val = self.query_one("#dev-mic", Select).value
        loop_val = self.query_one("#dev-loop", Select).value
        self.cfg.mic_device_index = None if mic_val == -1 or not isinstance(mic_val, int) else mic_val
        self.cfg.loopback_device_index = None if loop_val == -1 or not isinstance(loop_val, int) else loop_val
        save_config(self.cfg)
        self.dismiss(True)


class ArchiveModal(ModalScreen[str]):
    """Modal for opening or deleting saved meetings from the archive."""

    CSS = """
    ArchiveModal {
        align: center middle;
        background: rgba(10, 10, 9, 0.72);
    }
    #arch-card {
        width: 82;
        height: auto;
        max-height: 85%;
        background: #1a1a17;
        border: solid #e06d4f;
        padding: 1 2;
    }
    .arch-title {
        color: #eceae2;
        text-style: bold;
        margin-bottom: 1;
    }
    #arch-select {
        width: 100%;
    }
    #arch-status {
        margin-top: 1;
        color: #a29f95;
    }
    .modal-buttons {
        height: auto;
        margin-top: 1;
        align: right middle;
    }
    .modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, output_dir: Path) -> None:
        super().__init__()
        self.output_dir = output_dir
        self.records = list_meetings(output_dir)

    def compose(self) -> ComposeResult:
        with Vertical(id="arch-card"):
            yield Static("MANAGE ARCHIVE", classes="arch-title")
            if not self.records:
                yield Static("No saved meetings found in this output folder.", id="arch-status")
                with Horizontal(classes="modal-buttons"):
                    yield Button("Close", id="arch-close")
            else:
                opts = [
                    (f"{r.get('date', '')} {r.get('time', '')}  {r.get('title', 'Untitled')}", str(r["slug"]))
                    for r in self.records
                ]
                yield Select(options=opts, value=opts[0][1], id="arch-select")
                yield Static("Delete removes the HTML, JSON sidecar, and replay MP3.", id="arch-status")
                with Horizontal(classes="modal-buttons"):
                    yield Button("Open HTML", id="arch-open")
                    yield Button("Delete", variant="error", id="arch-delete")
                    yield Button("Close", id="arch-close")

    @on(Button.Pressed, "#arch-close")
    def on_close(self) -> None:
        self.dismiss("close")

    @on(Button.Pressed, "#arch-open")
    def on_open(self) -> None:
        sel = self.query_one("#arch-select", Select).value
        if isinstance(sel, str):
            target = self.output_dir / f"{sel}.html"
            if target.exists():
                webbrowser.open(target.as_uri())
        self.dismiss("open")

    @on(Button.Pressed, "#arch-delete")
    def on_delete(self) -> None:
        sel = self.query_one("#arch-select", Select).value
        if isinstance(sel, str):
            if delete_meeting(self.output_dir, sel):
                self.dismiss(f"deleted:{sel}")
                return
        self.dismiss("close")


class RecoveryModal(ModalScreen[str]):
    """Prompts the user when an unfinished recording is found after a crash or sleep."""

    CSS = """
    RecoveryModal {
        align: center middle;
        background: rgba(10, 10, 9, 0.72);
    }
    #rec-card {
        width: 70;
        height: auto;
        background: #1a1a17;
        border: solid #e0b05e;
        padding: 1 2;
    }
    .rec-title {
        color: #e0b05e;
        text-style: bold;
        margin-bottom: 1;
    }
    .rec-body {
        color: #eceae2;
        margin-bottom: 1;
    }
    .modal-buttons {
        height: auto;
        margin-top: 1;
        align: right middle;
    }
    .modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, session_dir: Path, est_seconds: float) -> None:
        super().__init__()
        self.session_dir = session_dir
        self.est_seconds = est_seconds

    def compose(self) -> ComposeResult:
        with Vertical(id="rec-card"):
            yield Static("UNFINISHED RECORDING FOUND", classes="rec-title")
            yield Static(
                f"Session [bold]{self.session_dir.name}[/] (~{format_ts(self.est_seconds)} of audio) "
                "was not finalized. Generate its MoM now?",
                classes="rec-body",
            )
            with Horizontal(classes="modal-buttons"):
                yield Button("Discard", id="rec-discard")
                yield Button("Later", id="rec-later")
                yield Button("Recover MoM", variant="primary", id="rec-recover")

    @on(Button.Pressed, "#rec-discard")
    def on_discard(self) -> None:
        self.dismiss("discard")

    @on(Button.Pressed, "#rec-later")
    def on_later(self) -> None:
        self.dismiss("later")

    @on(Button.Pressed, "#rec-recover")
    def on_recover(self) -> None:
        self.dismiss("recover")


class ResultModal(ModalScreen[str]):
    """Displays the generated MoM summary and quick open actions."""

    CSS = """
    ResultModal {
        align: center middle;
        background: rgba(10, 10, 9, 0.72);
    }
    #res-card {
        width: 72;
        height: auto;
        background: #1a1a17;
        border: solid #7faf8e;
        padding: 1 2;
    }
    .res-title {
        color: #7faf8e;
        text-style: bold;
        margin-bottom: 1;
    }
    .res-stats {
        margin: 1 0;
        color: #eceae2;
    }
    .res-path {
        color: #a29f95;
        margin-bottom: 1;
    }
    .modal-buttons {
        height: auto;
        margin-top: 1;
        align: right middle;
    }
    .modal-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, html_path: Path, assigned_n: int, actions_n: int, decisions_n: int) -> None:
        super().__init__()
        self.html_path = html_path
        self.assigned_n = assigned_n
        self.actions_n = actions_n
        self.decisions_n = decisions_n

    def compose(self) -> ComposeResult:
        with Vertical(id="res-card"):
            yield Static("MOM GENERATED", classes="res-title")
            yield Static(
                f"Assigned to you: [bold #e06d4f]{self.assigned_n}[/]   "
                f"Action items: [bold]{self.actions_n}[/]   "
                f"Decisions: [bold]{self.decisions_n}[/]",
                classes="res-stats",
            )
            yield Static(str(self.html_path), classes="res-path")
            with Horizontal(classes="modal-buttons"):
                yield Button("Open folder", id="res-folder")
                yield Button("Open HTML", variant="primary", id="res-open")
                yield Button("Done", id="res-done")

    @on(Button.Pressed, "#res-open")
    def on_open(self) -> None:
        webbrowser.open(self.html_path.as_uri())
        self.dismiss("open")

    @on(Button.Pressed, "#res-folder")
    def on_folder(self) -> None:
        try:
            subprocess.Popen(["open", str(self.html_path.parent)])
        except Exception:
            pass
        self.dismiss("folder")

    @on(Button.Pressed, "#res-done")
    def on_done(self) -> None:
        self.dismiss("done")


class TeamsMoMApp(App[None]):
    """Full-screen editorial studio TUI for live Teams meetings bridged to Antigravity."""

    TITLE = "TeamsMoM"
    CSS = """
    Screen {
        background: #121210;
        color: #eceae2;
    }

    #masthead {
        height: 3;
        background: #1a1a17;
        border-bottom: solid #35342e;
        padding: 0 2;
        align: left middle;
    }
    #brand {
        color: #e06d4f;
        text-style: bold;
        width: auto;
        margin-right: 2;
    }
    #meeting-title-input {
        width: 1fr;
        background: #121210;
        border: tall #35342e;
        color: #eceae2;
        margin-right: 2;
    }
    #rec-badge {
        width: 12;
        text-align: center;
        text-style: bold;
        padding: 0 1;
        margin-right: 1;
        background: #2b2a26;
        color: #a29f95;
    }
    #rec-badge.is-live {
        background: #4e1f16;
        color: #ff9c82;
    }
    #rec-badge.is-paused {
        background: #3c3118;
        color: #e8bd67;
    }
    #timer {
        width: 9;
        text-align: right;
        color: #eceae2;
        text-style: bold;
    }

    #telemetry {
        height: 2;
        background: #161613;
        border-bottom: solid #2c2b26;
        padding: 0 2;
        align: left middle;
        color: #a29f95;
    }
    .meter-label {
        width: auto;
        margin-right: 1;
    }
    #mic-meter {
        width: 16;
        color: #7faf8e;
        margin-right: 2;
    }
    #teams-meter {
        width: 16;
        color: #e06d4f;
        margin-right: 2;
    }
    #model-badge {
        width: 1fr;
        text-align: right;
        color: #b9b5a8;
    }

    #workspace {
        height: 1fr;
        padding: 1 1 0 1;
    }
    #transcript-pane {
        width: 60%;
        height: 100%;
        border: solid #35342e;
        background: #171714;
        margin-right: 1;
    }
    #bridge-pane {
        width: 40%;
        height: 100%;
        border: solid #35342e;
        background: #171714;
    }
    .pane-header {
        height: 1;
        padding: 0 1;
        background: #1f1f1b;
        border-bottom: solid #2e2d28;
        color: #a29f95;
        text-style: bold;
    }
    #transcript-log {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        background: #171714;
        overflow-x: hidden;
        scrollbar-size: 1 0;
        scrollbar-color: #4a4840 #171714;
        scrollbar-color-hover: #e06d4f #171714;
        scrollbar-background: #171714;
    }
    #bridge-log {
        width: 1fr;
        height: 1fr;
        padding: 0 1;
        background: #171714;
        overflow-x: hidden;
        scrollbar-size: 1 0;
        scrollbar-color: #4a4840 #171714;
        scrollbar-color-hover: #e06d4f #171714;
        scrollbar-background: #171714;
    }
    #ask-bar {
        height: 3;
        border-top: solid #2e2d28;
        padding: 0 1;
        align: left middle;
    }
    #ask-input {
        width: 1fr;
        background: #121210;
        border: tall #35342e;
        margin-right: 1;
    }
    #ask-btn {
        width: 8;
        min-width: 8;
        background: #b63a1f;
        color: #fdfcf9;
        border: none;
    }

    #status-line {
        height: 1;
        padding: 0 2;
        background: #161613;
        color: #9e9b90;
    }
    Footer {
        background: #1a1a17;
        color: #a29f95;
    }
    """

    BINDINGS = [
        Binding("r", "toggle_record", "Start/Pause"),
        Binding("m", "end_and_mom", "End & MoM"),
        Binding("a", "focus_ask", "Ask Bridge"),
        Binding("l", "cycle_lang", "Lang"),
        Binding("t", "focus_title", "Title"),
        Binding("d", "open_devices", "Devices"),
        Binding("s", "open_settings", "Settings"),
        Binding("o", "open_archive", "Archive"),
        Binding("x", "manage_archive", "Manage"),
        Binding("escape", "unfocus_inputs", "Commands", show=False),
        Binding("q", "quit_app", "Quit"),
    ]

    def __init__(self, cfg: AppConfig, initial_title: str = "") -> None:
        super().__init__()
        self.cfg = cfg
        self.initial_title = initial_title or f"Teams Meeting {datetime.now().strftime('%d %b')}"
        self.bridge = AntigravityBridge(cfg)
        self.model_id = f"gemini-helium-{cfg.effort}"
        self.model_label = f"Resolving {cfg.effort}..."
        self.discovered_models: list[tuple[str, str]] = []

        self.chunk_queue: queue.Queue[AudioChunk] = queue.Queue()
        self.capture: DualAudioCapture | None = None
        self.recorder: SessionAudioRecorder | None = None
        self.transcriber: LiveTranscriber | None = None
        self.session_dir: Path | None = None
        self.session_started_at: datetime | None = None
        self.session_t0: float = 0.0
        self.state: str = "idle"  # idle, live, paused, finalizing
        self._last_activity_log: dict[str, float] = {}
        self.watcher = TeamsCallWatcher(
            on_meeting_detected=self._on_teams_meeting_detected,
            should_notify=lambda: self.cfg.teams_watch and self.state == "idle",
        )

        self._mic_level = 0.0
        self._teams_level = 0.0
        self._level_lock = threading.Lock()
        self._entries: list[TranscriptEntry] = []
        self._main_thread_id = threading.get_ident()

    def compose(self) -> ComposeResult:
        with Horizontal(id="masthead"):
            yield Static("TEAMSMOM", id="brand")
            yield Input(value=self.initial_title, placeholder="Meeting title...", id="meeting-title-input")
            yield Static("IDLE", id="rec-badge")
            yield Static("00:00", id="timer")
        with Horizontal(id="telemetry"):
            yield Static("YOU", classes="meter-label")
            yield Static(_meter_bar(0.0), id="mic-meter")
            yield Static("TEAMS", classes="meter-label")
            yield Static(_meter_bar(0.0), id="teams-meter")
            yield Static("Bridge: checking agy...", id="model-badge")
        with Horizontal(id="workspace"):
            with Vertical(id="transcript-pane"):
                yield Static("LIVE TRANSCRIPT  [YOU · TEAMS · AUTO EN/HI/MR]", classes="pane-header")
                yield RichLog(id="transcript-log", wrap=True, highlight=False, markup=True)
            with Vertical(id="bridge-pane"):
                yield Static("ANTIGRAVITY BRIDGE  [LIVE Q&A]", classes="pane-header")
                yield RichLog(id="bridge-log", wrap=True, highlight=False, markup=True)
                with Horizontal(id="ask-bar"):
                    yield Input(placeholder="Ask what you missed...", id="ask-input")
                    yield Button("Ask", id="ask-btn")
        yield Static("Press R to start live listening. Press S to set your name and output folder.", id="status-line")
        yield Footer()

    def on_mount(self) -> None:
        self.set_interval(0.15, self._tick_ui)
        self._init_bridge_welcome()
        self._discover_models_bg()
        # Keep focus on the log so single-key shortcuts work immediately.
        self.query_one("#transcript-log", RichLog).focus()
        if self.cfg.teams_watch:
            self.watcher.start()
        self.call_after_refresh(self._check_unfinished_sessions)

    def _on_teams_meeting_detected(self, meeting_title: str) -> None:
        self._post_status(f"Teams call detected: {meeting_title}. Press R to start recording.")
        self._post_ui(self._prefill_detected_title, meeting_title)
        show_macos_notification("TeamsMoM", f"Call detected: {meeting_title}. Press R in TeamsMoM to record.")

    def _prefill_detected_title(self, meeting_title: str) -> None:
        if self.state != "idle":
            return
        try:
            inp = self.query_one("#meeting-title-input", Input)
            if inp.value.startswith("Teams Meeting "):
                inp.value = meeting_title
                self.initial_title = meeting_title
        except Exception:
            pass

    def _check_unfinished_sessions(self) -> None:
        try:
            found = find_unfinished_sessions(self.cfg.ensure_output_dir())
        except Exception:
            return
        if not found:
            return
        session_dir, est_sec = found[0]

        def _after_choice(choice: str | None) -> None:
            if choice == "discard":
                shutil.rmtree(session_dir, ignore_errors=True)
                self._set_status(f"Discarded unfinished recording {session_dir.name}.")
            elif choice == "recover":
                self._recover_session(session_dir, est_sec)

        self.push_screen(RecoveryModal(session_dir, est_sec), _after_choice)

    def _recover_session(self, session_dir: Path, est_sec: float) -> None:
        self.recorder = SessionAudioRecorder.from_existing(session_dir)
        self.session_dir = session_dir
        self.state = "finalizing"
        self._update_badge_state()
        self._set_status(f"Recovering {session_dir.name}...")
        title = f"Recovered Meeting {session_dir.name}"
        try:
            started = datetime.strptime(session_dir.name, "%Y%m%d_%H%M%S")
        except ValueError:
            started = datetime.now()
        self._finalize_mom_bg(title, started, est_sec)

    def action_focus_title(self) -> None:
        self.query_one("#meeting-title-input", Input).focus()

    def action_unfocus_inputs(self) -> None:
        self.query_one("#transcript-log", RichLog).focus()

    @on(Input.Submitted, "#meeting-title-input")
    def _on_title_submit(self) -> None:
        self.query_one("#transcript-log", RichLog).focus()
        self._set_status("Meeting title updated.")

    def _engine_badge(self) -> str:
        if self.cfg.transcription_mode == "antigravity":
            return f"{self.model_label}  ·  AGY Audio (Low CPU)  ·  {self.cfg.language_mode.upper()}"
        return f"{self.model_label}  ·  whisper {self.cfg.whisper_model}  ·  {self.cfg.language_mode.upper()}"

    def _init_bridge_welcome(self) -> None:
        tlog = self.query_one("#transcript-log", RichLog)
        if self.cfg.transcription_mode == "antigravity":
            tlog.write(Text("Mode: Antigravity Audio (Low CPU). Zero Whisper load on your CPU.", style="#7faf8e"))
            tlog.write(Text("Press R to record Mic (YOU) + Teams audio (TEAMS).", style="#9e9b90"))
            tlog.write(Text("Press M when done to transcribe and build MoM in one call.", style="#7f7c72"))
        else:
            tlog.write(Text("Mode: Local Whisper (Offline live transcript).", style="#7faf8e"))
            tlog.write(Text("Press R to capture Mic (YOU) + Teams audio (TEAMS).", style="#9e9b90"))
            tlog.write(Text("Mixed English, Hindi, and Marathi speech is supported locally.", style="#7f7c72"))
        blog = self.query_one("#bridge-log", RichLog)
        blog.write(Text("Connected to your signed in Antigravity CLI.", style="#7faf8e"))
        blog.write(Text("Ask anytime during the meeting, for example:", style="#9e9b90"))
        blog.write(Text("  What was assigned to me so far?", style="#d5d2c7"))
        blog.write(Text("  Summarize the last 2 minutes.", style="#d5d2c7"))
        blog.write(Text("  Translate the Marathi point just mentioned.", style="#d5d2c7"))

    @work(thread=True)
    def _discover_models_bg(self) -> None:
        models = self.bridge.discover_models(refresh=True)
        self.discovered_models = models
        mid, label = self.bridge.resolve_model(refresh=False)
        self.model_id = mid
        self.model_label = label
        self._post_ui(self._update_model_badge, self._engine_badge())

    def _post_ui(self, fn, *args) -> None:
        if not self.is_running:
            return
        if threading.get_ident() == self._main_thread_id:
            fn(*args)
        else:
            try:
                self.call_from_thread(fn, *args)
            except Exception:
                pass

    def _update_model_badge(self, text: str) -> None:
        try:
            self.query_one("#model-badge", Static).update(text)
        except Exception:
            pass

    def _set_status(self, message: str) -> None:
        try:
            self.query_one("#status-line", Static).update(message)
        except Exception:
            pass

    def _post_status(self, message: str) -> None:
        if threading.get_ident() == self._main_thread_id:
            self._set_status(message)
        else:
            try:
                self.call_from_thread(self._set_status, message)
            except Exception:
                pass

    def _on_audio_level(self, speaker: str, level: float) -> None:
        with self._level_lock:
            if speaker == "YOU":
                self._mic_level = max(level, self._mic_level * 0.65)
            else:
                self._teams_level = max(level, self._teams_level * 0.65)
        if self.cfg.transcription_mode == "antigravity" and self.state == "live" and level >= 0.22:
            now = time.monotonic()
            last = self._last_activity_log.get(speaker, 0.0)
            if now - last >= 10.0:
                self._last_activity_log[speaker] = now
                ts = format_ts(now - self.session_t0) if self.session_t0 > 0 else "00:00"
                self._post_ui(self._append_activity_dot, ts, speaker)

    def _append_activity_dot(self, ts: str, speaker: str) -> None:
        try:
            tlog = self.query_one("#transcript-log", RichLog)
            line = Text()
            line.append(f"[{ts}] ", style="#7f7c72")
            sp_style = "bold #7faf8e" if speaker == "YOU" else "bold #e06d4f"
            line.append(f"{speaker:<5} ", style=sp_style)
            line.append("audio captured (ready for Antigravity)", style="#9e9b90")
            tlog.write(line)
        except Exception:
            pass

    def _tick_ui(self) -> None:
        with self._level_lock:
            mic_l = self._mic_level
            teams_l = self._teams_level
            self._mic_level *= 0.78
            self._teams_level *= 0.78

        self.query_one("#mic-meter", Static).update(_meter_bar(mic_l))
        self.query_one("#teams-meter", Static).update(_meter_bar(teams_l))

        if self.state in {"live", "paused"} and self.session_t0 > 0:
            elapsed = time.monotonic() - self.session_t0
            self.query_one("#timer", Static).update(format_ts(elapsed))
            if self.cfg.transcription_mode == "antigravity":
                if self.state == "live":
                    rec_s = self.recorder.duration_seconds() if self.recorder else 0.0
                    self._set_status(
                        f"Low CPU recording ({format_ts(rec_s)} saved). Press A to ask or M to finish."
                    )
            else:
                pending = self.chunk_queue.qsize()
                if pending > 0:
                    self._set_status(f"Transcribing live... ({pending} chunk(s) queued)")
                elif self.state == "live":
                    self._set_status("Listening live (Mic + BlackHole loopback). Press M anytime to finish.")
        elif self.state == "finalizing":
            if self.cfg.transcription_mode != "antigravity":
                pending = self.chunk_queue.qsize()
                if pending > 0:
                    self._set_status(f"Flushing final audio chunks... ({pending} remaining)")

    def _update_badge_state(self) -> None:
        badge = self.query_one("#rec-badge", Static)
        badge.remove_class("is-live", "is-paused")
        if self.state == "live":
            badge.update("● REC")
            badge.add_class("is-live")
        elif self.state == "paused":
            badge.update("❚❚ PAUSE")
            badge.add_class("is-paused")
        elif self.state == "finalizing":
            badge.update("WORKING")
            badge.add_class("is-paused")
        else:
            badge.update("IDLE")

    def _append_transcript(self, entry: TranscriptEntry) -> None:
        self._entries.append(entry)
        tlog = self.query_one("#transcript-log", RichLog)
        line = Text()
        line.append(f"[{entry.timestamp}] ", style="#7f7c72")
        sp_style = "bold #7faf8e" if entry.speaker == "YOU" else "bold #e06d4f"
        line.append(f"{entry.speaker:<5} ", style=sp_style)
        if entry.language and entry.language != "auto":
            line.append(f"[{entry.language}] ", style="#7f7c72")
        line.append(entry.text, style="#eceae2")
        tlog.write(line)

    def action_toggle_record(self) -> None:
        if self.state == "finalizing":
            return
        if self.state == "idle":
            self._start_session()
        elif self.state == "live":
            if self.capture:
                self.capture.set_paused(True)
            self.state = "paused"
            self._update_badge_state()
            self._set_status("Paused listening. Press R to resume or M to end and generate MoM.")
        elif self.state == "paused":
            if self.capture:
                self.capture.set_paused(False)
            self.state = "live"
            self._update_badge_state()
            self._set_status("Resumed live capture (Mic + Teams loopback).")

    def action_cycle_lang(self) -> None:
        order = ["auto", "en", "hi", "mr"]
        cur = self.cfg.language_mode if self.cfg.language_mode in order else "auto"
        nxt = order[(order.index(cur) + 1) % len(order)]
        self.cfg.language_mode = nxt
        save_config(self.cfg)
        label_map = {
            "auto": "AUTO (EN/HI/MR)",
            "en": "EN only",
            "hi": "Hindi",
            "mr": "Marathi",
        }
        self._update_model_badge(self._engine_badge())
        self._set_status(f"Language mode switched to {label_map[nxt]}.")

    def _start_session(self) -> None:
        out_root = self.cfg.ensure_output_dir()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.session_dir = out_root / "_sessions" / stamp
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.session_started_at = datetime.now()
        self.session_t0 = time.monotonic()
        self._entries = []
        self._last_activity_log = {}
        # Drain any stale audio chunks left over from a previous session.
        while not self.chunk_queue.empty():
            try:
                self.chunk_queue.get_nowait()
            except queue.Empty:
                break

        use_agy_audio = self.cfg.transcription_mode == "antigravity"
        self.recorder = SessionAudioRecorder(self.session_dir) if use_agy_audio else None
        self.transcriber = (
            None
            if use_agy_audio
            else LiveTranscriber(
                cfg=self.cfg,
                chunk_queue=self.chunk_queue,
                session_dir=self.session_dir,
                on_entry=lambda e: self._post_ui(self._append_transcript, e),
                on_status=self._post_status,
            )
        )
        self.capture = DualAudioCapture(
            chunk_queue=self.chunk_queue,
            mic_index=self.cfg.mic_device_index,
            loopback_index=self.cfg.loopback_device_index,
            chunk_seconds=self.cfg.chunk_seconds,
            silence_rms=self.cfg.silence_rms_threshold,
            recorder=self.recorder,
            on_level=self._on_audio_level,
            on_status=self._post_status,
        )

        try:
            if self.transcriber is not None:
                self.transcriber.start()
            self.capture.start(session_t0=self.session_t0)
            self.state = "live"
            self._update_badge_state()
            mode_note = "Low CPU audio recording" if use_agy_audio else "Live Whisper + audio capture"
            self.query_one("#transcript-log", RichLog).write(
                Text(f"Session started at {self.session_started_at.strftime('%H:%M:%S')} ({mode_note}).", style="#7faf8e")
            )
        except Exception as exc:
            if self.capture:
                self.capture.stop()
            if self.transcriber:
                self.transcriber.stop(drain_timeout=1.0)
            self.state = "idle"
            self._update_badge_state()
            self._set_status(f"Could not start audio: {exc}")

    def action_focus_ask(self) -> None:
        self.query_one("#ask-input", Input).focus()

    @on(Button.Pressed, "#ask-btn")
    def _on_ask_click(self) -> None:
        self._submit_question()

    @on(Input.Submitted, "#ask-input")
    def _on_ask_submit(self) -> None:
        self._submit_question()

    def _submit_question(self) -> None:
        inp = self.query_one("#ask-input", Input)
        question = inp.value.strip()
        if not question:
            return
        inp.value = ""
        blog = self.query_one("#bridge-log", RichLog)
        qline = Text()
        qline.append("\nYOU  ", style="bold #7faf8e")
        qline.append(question, style="#eceae2")
        blog.write(qline)
        self._set_status(f"Asking {self.model_label}...")
        self._ask_bridge_bg(question, list(self._entries))

    @work(thread=True)
    def _ask_bridge_bg(self, question: str, snapshot: list[TranscriptEntry]) -> None:
        try:
            if self.cfg.transcription_mode == "antigravity" and self.recorder is not None:
                with tempfile.TemporaryDirectory(prefix="teamsmom_q_") as tmpdir:
                    work_dir = Path(tmpdir)
                    clips = self.recorder.export_audio_segments(work_dir, max_seconds_tail=150.0)
                    answer = self.bridge.ask_live_audio(question, clips, work_dir)
            else:
                answer = self.bridge.ask_live(question, snapshot)
            self._post_ui(self._append_bridge_answer, answer, False)
        except Exception as exc:
            self._post_ui(self._append_bridge_answer, f"Bridge error: {exc}", True)

    def _append_bridge_answer(self, text: str, is_error: bool) -> None:
        blog = self.query_one("#bridge-log", RichLog)
        aline = Text()
        aline.append("AGY  ", style="bold #e06d4f" if not is_error else "bold red")
        aline.append(text, style="#eceae2" if not is_error else "red")
        blog.write(aline)
        self._set_status("Bridge reply ready.")

    def action_end_and_mom(self) -> None:
        if self.state == "finalizing":
            return
        has_audio = self.recorder is not None and self.recorder.duration_seconds() >= 0.5
        if not self._entries and not has_audio and self.state == "idle":
            self._set_status("Nothing recorded yet. Press R to start listening first.")
            return
        self.state = "finalizing"
        self._update_badge_state()
        self._set_status("Finalizing audio and building MoM via Antigravity...")
        title = self.query_one("#meeting-title-input", Input).value.strip() or self.initial_title
        duration = max(0.0, time.monotonic() - self.session_t0) if self.session_t0 > 0 else 0.0
        started = self.session_started_at or datetime.now()
        self._finalize_mom_bg(title, started, duration)

    @work(thread=True)
    def _finalize_mom_bg(self, title: str, started: datetime, duration: float) -> None:
        try:
            if self.capture:
                self.capture.stop()

            if self.cfg.transcription_mode == "antigravity" and self.recorder is not None:
                if self.recorder.duration_seconds() < 0.5:
                    self._post_ui(self._finalize_done, None, 0, 0, 0, "No audio was captured.")
                    return
                self._post_status("Compressing meeting audio for Antigravity...")
                with tempfile.TemporaryDirectory(prefix="teamsmom_mom_") as tmpdir:
                    work_dir = Path(tmpdir)
                    clips = self.recorder.export_audio_segments(work_dir, max_seconds_tail=None, segment_seconds=1200)
                    if not clips:
                        self._post_ui(self._finalize_done, None, 0, 0, 0, "Could not export audio clips.")
                        return
                    self._post_status(f"Transcribing & building MoM with {self.model_label} (1 call)...")
                    mom, entries = self.bridge.generate_mom_from_audio(
                        meeting_title=title,
                        audio_clips=clips,
                        work_dir=work_dir,
                        started_at=started,
                        duration_seconds=duration,
                    )
            else:
                if self.transcriber:
                    self._post_status(
                        f"Finishing last transcript chunks ({self.chunk_queue.qsize()} queued)..."
                    )
                    self.transcriber.stop(drain_timeout=180.0)
                    entries = self.transcriber.get_entries()
                else:
                    entries = list(self._entries)

                if not entries:
                    self._post_ui(self._finalize_done, None, 0, 0, 0, "No speech was captured.")
                    return

                self._post_status(f"Generating MoM with {self.model_label}...")
                mom = self.bridge.generate_mom(
                    meeting_title=title,
                    entries=entries,
                    started_at=started,
                    duration_seconds=duration,
                )

            out_dir = self.cfg.ensure_output_dir()
            # Optionally save a compact mixed 32 kbps MP3 beside the HTML page for click-to-replay.
            replay_mp3_name: str | None = None
            if self.cfg.keep_audio_mp3 and self.recorder is not None:
                from .html_renderer import _slugify
                date_part = str(mom.get("meta", {}).get("date") or started.strftime("%Y-%m-%d"))
                time_part = str(mom.get("meta", {}).get("time") or started.strftime("%H:%M")).replace(":", "")
                slug = f"{date_part}_{time_part}_{_slugify(mom.get('title', title))}"
                mp3_dest = out_dir / f"{slug}.mp3"
                exported = self.recorder.export_mixed_replay_mp3(mp3_dest)
                if exported is not None:
                    replay_mp3_name = exported.name

            html_path = render_meeting_html(
                mom=mom,
                entries=entries,
                output_dir=out_dir,
                cfg=self.cfg,
                audio_file=replay_mp3_name,
            )
            update_archive_index(out_dir)

            # Mark completed and clean up large raw WAV files to keep disk lean.
            if self.recorder is not None:
                self.recorder.mark_completed()
                if self.cfg.cleanup_raw_wav:
                    self.recorder.cleanup_raw_wavs()

            self._post_ui(
                self._finalize_done,
                html_path,
                len(mom.get("assigned_to_me", [])),
                len(mom.get("action_items", [])),
                len(mom.get("decisions", [])),
                f"Saved MoM to {html_path.name}",
            )
        except Exception as exc:
            self._post_ui(self._finalize_done, None, 0, 0, 0, f"MoM error: {exc}")

    def _reset_session_ui(self) -> None:
        """Clear previous meeting transcript, bridge chat, timer, and queue for the next call."""
        self._entries = []
        self.recorder = None
        self.session_t0 = 0.0
        self.session_started_at = None
        self.session_dir = None
        self._last_activity_log = {}
        while not self.chunk_queue.empty():
            try:
                self.chunk_queue.get_nowait()
            except queue.Empty:
                break
        try:
            self.query_one("#timer", Static).update("00:00")
            fresh_title = f"Teams Meeting {datetime.now().strftime('%d %b')}"
            self.initial_title = fresh_title
            self.query_one("#meeting-title-input", Input).value = fresh_title
            tlog = self.query_one("#transcript-log", RichLog)
            blog = self.query_one("#bridge-log", RichLog)
            tlog.clear()
            blog.clear()
            self._init_bridge_welcome()
            tlog.focus()
            self._set_status("Session cleared. Ready for the next meeting (press R to start).")
        except Exception:
            pass

    def _finalize_done(
        self,
        html_path: Path | None,
        assigned_n: int,
        actions_n: int,
        decisions_n: int,
        status: str,
    ) -> None:
        self.state = "idle"
        self.capture = None
        self.transcriber = None
        self._update_badge_state()
        self._set_status(status)
        if html_path is not None:
            self.push_screen(
                ResultModal(html_path, assigned_n, actions_n, decisions_n),
                lambda _action: self._reset_session_ui(),
            )

    def action_open_settings(self) -> None:
        def _after(saved: bool | None) -> None:
            if saved:
                self._update_model_badge(self._engine_badge())
                if self.cfg.teams_watch:
                    self.watcher.start()
                else:
                    self.watcher.stop()
                if self.state == "idle" and not self._entries:
                    self._reset_session_ui()
                self._set_status("Settings saved.")
                self._discover_models_bg()

        self.push_screen(SettingsModal(self.cfg, self.discovered_models), _after)

    def action_open_devices(self) -> None:
        def _after(saved: bool | None) -> None:
            if saved:
                self._set_status("Audio devices updated (applies on next recording).")

        self.push_screen(DevicesModal(self.cfg), _after)

    def action_open_archive(self) -> None:
        out_dir = self.cfg.ensure_output_dir()
        idx = update_archive_index(out_dir)
        webbrowser.open(idx.as_uri())
        self._set_status(f"Opened archive index at {idx}")

    def action_manage_archive(self) -> None:
        out_dir = self.cfg.ensure_output_dir()

        def _after(res: str | None) -> None:
            if res and res.startswith("deleted:"):
                slug = res.split(":", 1)[1]
                self._set_status(f"Deleted meeting {slug} and rebuilt index.html.")

        self.push_screen(ArchiveModal(out_dir), _after)

    def action_quit_app(self) -> None:
        self.watcher.stop()
        if self.capture:
            self.capture.stop()
        if self.transcriber:
            self.transcriber.request_stop()
        self.exit()

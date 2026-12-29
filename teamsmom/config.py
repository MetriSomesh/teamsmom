"""Persistent user configuration for TeamsMoM."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"


def default_output_dir() -> str:
    return str((PROJECT_ROOT / "meetings").resolve())


def discover_agy_path() -> str:
    """Locate the signed-in Antigravity CLI binary on Windows or PATH."""
    on_path = shutil.which("agy") or shutil.which("agy.exe")
    if on_path:
        return on_path
    home = Path.home()
    candidates = [
        home / ".gemini" / "bin" / "agy.exe",
        home / ".gemini" / "bin" / "agy",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "antigravity" / "agy.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return "agy"


@dataclass
class AppConfig:
    """Settings persisted to config.json."""

    user_name: str = ""
    user_aliases: list[str] = field(default_factory=list)
    glossary: list[str] = field(default_factory=list)  # Team names, acronyms, project codenames
    output_dir: str = field(default_factory=default_output_dir)
    agy_path: str = field(default_factory=discover_agy_path)
    model_preference: str = "latest"  # "latest" auto-picks newest medium model from `agy models`
    effort: str = "medium"
    transcription_mode: str = "antigravity"  # "antigravity" (low CPU, cloud) or "whisper" (local offline)
    whisper_model: str = "small"  # small, medium, large-v3-turbo
    whisper_device: str = "cpu"  # cpu (int8, safest) or cuda
    whisper_compute_type: str = "int8"
    language_mode: str = "auto"  # auto (EN/HI/MR mixed), en, hi, mr
    chunk_seconds: float = 5.0
    silence_rms_threshold: float = 0.008
    mic_device_index: int | None = None
    loopback_device_index: int | None = None
    auto_open_html: bool = True
    keep_audio_mp3: bool = True  # Save compact 32 kbps MP3 beside HTML for click-to-replay
    cleanup_raw_wav: bool = True  # Auto-delete raw uncompressed WAV files after MoM generation
    teams_watch: bool = True  # Gentle reminder when a Microsoft Teams call window is active

    def identity_terms(self) -> list[str]:
        terms: list[str] = []
        if self.user_name.strip():
            terms.append(self.user_name.strip())
        for alias in self.user_aliases:
            cleaned = alias.strip()
            if cleaned and cleaned.lower() not in {t.lower() for t in terms}:
                terms.append(cleaned)
        return terms

    def glossary_terms(self) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for term in self.glossary:
            cleaned = term.strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                out.append(cleaned)
        return out

    def ensure_output_dir(self) -> Path:
        path = Path(self.output_dir).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    """Load config.json if present, merging cleanly with defaults."""
    cfg = AppConfig()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        valid_fields = set(AppConfig.__dataclass_fields__.keys())
        for key, value in raw.items():
            if key in valid_fields:
                setattr(cfg, key, value)
    if not cfg.agy_path or not Path(cfg.agy_path).exists():
        cfg.agy_path = discover_agy_path()
    if not path.exists():
        save_config(cfg, path)
    return cfg


def save_config(cfg: AppConfig, path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Write configuration to disk as formatted JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")

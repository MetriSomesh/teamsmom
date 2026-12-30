"""Local multilingual transcription engine (English, Hindi, Marathi, and mixed)."""

from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .audio import AudioChunk
from .config import AppConfig

# Common Whisper hallucinations on low-energy segments.
_HALLUCINATIONS = {
    "thank you.",
    "thank you",
    "thanks for watching.",
    "thanks for watching!",
    "subtitles by the amara.org community",
    "you",
    "bye.",
    ".",
    "...",
}

_ALLOWED_AUTO_LANGS = ("en", "hi", "mr")

# Reject pure punctuation / symbol hallucinations like "। । ।".
_HAS_WORD_CHARS_RE = re.compile(r"[A-Za-z0-9\u0900-\u097F]{2,}")


def format_ts(seconds: float) -> str:
    """Format seconds into HH:MM:SS or MM:SS."""
    total = max(0, int(round(seconds)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


@dataclass
class TranscriptEntry:
    start: float
    end: float
    speaker: str  # "YOU", "TEAMS", or parsed VTT speaker
    text: str
    language: str = "auto"
    created_at: str = ""

    @property
    def timestamp(self) -> str:
        return format_ts(self.start)

    def to_line(self) -> str:
        lang = f" ({self.language})" if self.language and self.language != "auto" else ""
        return f"[{self.timestamp}] {self.speaker}{lang}: {self.text}"


def _clean_text(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if not cleaned:
        return ""
    if cleaned.lower() in _HALLUCINATIONS:
        return ""
    if not _HAS_WORD_CHARS_RE.search(cleaned):
        return ""
    return cleaned


def _normalize_audio(samples):
    """Bring quiet loopback/mic speech into a clean range without boosting dead noise."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float32)
    if arr.size == 0:
        return arr
    peak = float(np.max(np.abs(arr)))
    if peak < 0.015:
        return arr
    if peak < 0.55:
        gain = min(6.0, 0.7 / peak)
        arr = np.clip(arr * gain, -1.0, 1.0)
    return np.ascontiguousarray(arr, dtype=np.float32)


class LiveTranscriber:
    """Consumes AudioChunks on a background thread using local faster-whisper."""

    def __init__(
        self,
        cfg: AppConfig,
        chunk_queue: queue.Queue[AudioChunk],
        session_dir: Path,
        *,
        on_entry: Callable[[TranscriptEntry], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.chunk_queue = chunk_queue
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_path = session_dir / "transcript.jsonl"
        self.txt_path = session_dir / "transcript.txt"

        self.on_entry = on_entry
        self.on_status = on_status

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._model = None
        self._lock = threading.Lock()
        self.entries: list[TranscriptEntry] = []

    def _pick_allowed_language(self, samples) -> str:
        """Detect language restricted to English, Hindi, or Marathi (never random Urdu/CJK)."""
        try:
            lang, prob, all_probs = self._model.detect_language(samples)
        except Exception:
            return "en"

        if lang in _ALLOWED_AUTO_LANGS and prob >= 0.45:
            return lang

        prob_map = {code: float(score) for code, score in (all_probs or [])}
        # Whisper sometimes classifies Indian-accented English or Hinglish as Urdu (`ur`).
        # Restrict candidates strictly to {en, hi, mr}; lean toward `en` when confidence is weak.
        best_lang = "en"
        best_score = prob_map.get("en", 0.0)
        for code in ("hi", "mr"):
            score = prob_map.get(code, 0.0)
            if score > best_score * 1.15 and score >= 0.25:
                best_lang = code
                best_score = score
        if best_score < 0.20:
            return "en"
        return best_lang

    def start(self) -> None:
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="whisper-worker", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        """Signal the transcriber thread to stop without blocking the UI thread."""
        self._stop_event.set()

    def stop(self, drain_timeout: float = 15.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=drain_timeout)
            self._thread = None

    def get_entries(self) -> list[TranscriptEntry]:
        with self._lock:
            return list(self.entries)

    def _emit_status(self, message: str) -> None:
        if self.on_status:
            self.on_status(message)

    def _load_model(self):
        from faster_whisper import WhisperModel

        model_name = self.cfg.whisper_model
        device = self.cfg.whisper_device
        compute = self.cfg.whisper_compute_type
        # On Apple Silicon M2 (4P + 4E cores), cap CPU threads at 4 so Teams stays responsive.
        cpu_threads = max(2, min(4, (os.cpu_count() or 4) // 2))
        self._emit_status(f"Loading Whisper '{model_name}' ({device}/{compute}, {cpu_threads} threads)...")
        try:
            model = WhisperModel(model_name, device=device, compute_type=compute, cpu_threads=cpu_threads)
        except Exception as exc:
            if device != "cpu":
                self._emit_status(f"GPU load failed ({exc}), falling back to CPU int8...")
                model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=cpu_threads)
            else:
                raise
        self._emit_status(f"Whisper '{model_name}' ready (auto EN/HI/MR).")
        return model

    def _append_disk(self, entry: TranscriptEntry) -> None:
        with self.jsonl_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
        with self.txt_path.open("a", encoding="utf-8") as f:
            f.write(entry.to_line() + "\n")

    def _run(self) -> None:
        try:
            self._model = self._load_model()
        except Exception as exc:
            self._emit_status(f"Whisper failed to load: {exc}")
            return

        while not self._stop_event.is_set() or not self.chunk_queue.empty():
            try:
                chunk = self.chunk_queue.get(timeout=0.3)
            except queue.Empty:
                continue

            try:
                samples = _normalize_audio(chunk.samples)
                # Read language_mode dynamically so pressing L in the CLI switches immediately.
                mode = self.cfg.language_mode
                chosen_lang = mode if mode in _ALLOWED_AUTO_LANGS else self._pick_allowed_language(samples)

                segments, info = self._model.transcribe(
                    samples,
                    language=chosen_lang,
                    task="transcribe",
                    beam_size=1,
                    temperature=0.0,
                    compression_ratio_threshold=2.2,
                    log_prob_threshold=-0.9,
                    no_speech_threshold=0.6,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 400},
                    initial_prompt=None,
                    condition_on_previous_text=False,
                )
                detected_lang = chosen_lang or getattr(info, "language", "en") or "en"
                parts: list[str] = []
                for seg in segments:
                    if getattr(seg, "no_speech_prob", 0.0) > 0.65:
                        continue
                    if getattr(seg, "avg_logprob", 0.0) < -1.0:
                        continue
                    text = _clean_text(seg.text)
                    if text:
                        parts.append(text)
                merged = " ".join(parts).strip()
                if not merged:
                    continue

                entry = TranscriptEntry(
                    start=chunk.start,
                    end=chunk.end,
                    speaker=chunk.speaker,
                    text=merged,
                    language=detected_lang,
                    created_at=datetime.now().isoformat(timespec="seconds"),
                )
                with self._lock:
                    self.entries.append(entry)
                self._append_disk(entry)
                if self.on_entry:
                    self.on_entry(entry)
            except Exception as exc:
                self._emit_status(f"Transcription warning: {exc}")
                time.sleep(0.1)


def _parse_vtt_time(raw: str) -> float:
    parts = raw.strip().replace(",", ".").split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return 0.0


def load_transcript_file(path: Path) -> list[TranscriptEntry]:
    """Load transcript entries from .jsonl, .vtt, or plain .txt files."""
    suffix = path.suffix.lower()
    raw = path.read_text(encoding="utf-8", errors="replace")
    entries: list[TranscriptEntry] = []

    if suffix == ".jsonl":
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            entries.append(
                TranscriptEntry(
                    start=float(obj.get("start", 0.0)),
                    end=float(obj.get("end", 0.0)),
                    speaker=str(obj.get("speaker", "TEAMS")),
                    text=str(obj.get("text", "")).strip(),
                    language=str(obj.get("language", "auto")),
                    created_at=str(obj.get("created_at", "")),
                )
            )
        return [e for e in entries if e.text]

    if suffix == ".vtt":
        blocks = re.split(r"\r?\n\r?\n+", raw)
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines or lines[0].upper().startswith("WEBVTT"):
                continue
            time_line = next((ln for ln in lines if "-->" in ln), None)
            if not time_line:
                continue
            t_start, t_end = [p.strip().split(" ")[0] for p in time_line.split("-->", 1)]
            text_lines = lines[lines.index(time_line) + 1 :]
            joined = " ".join(text_lines)
            speaker = "TEAMS"
            m = re.match(r"<v\s+([^>]+)>(.*?)</v>", joined, flags=re.IGNORECASE)
            if m:
                speaker = m.group(1).strip()
                joined = m.group(2).strip()
            else:
                joined = re.sub(r"<[^>]+>", "", joined).strip()
            if joined:
                entries.append(
                    TranscriptEntry(
                        start=_parse_vtt_time(t_start),
                        end=_parse_vtt_time(t_end),
                        speaker=speaker,
                        text=joined,
                    )
                )
        return entries

    # Plain .txt fallback: supports `[00:12] SPEAKER: text` or raw lines.
    pat = re.compile(r"^\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s+([^:(]+?)(?:\s*\(([^)]+)\))?:\s*(.+)$")
    cursor = 0.0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        m = pat.match(line)
        if m:
            t_sec = _parse_vtt_time(m.group(1))
            entries.append(
                TranscriptEntry(
                    start=t_sec,
                    end=t_sec + 5.0,
                    speaker=m.group(2).strip(),
                    language=(m.group(3) or "auto").strip(),
                    text=m.group(4).strip(),
                )
            )
            cursor = t_sec + 5.0
        else:
            entries.append(TranscriptEntry(start=cursor, end=cursor + 5.0, speaker="TEAMS", text=line))
            cursor += 5.0
    return entries

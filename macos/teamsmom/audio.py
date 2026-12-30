"""Dual channel macOS CoreAudio capture via sounddevice (microphone + BlackHole loopback).

Designed for Apple Silicon (MacBook Air M2, 16 GB). Uses non blocking callbacks,
auto detects BlackHole 2ch (or Soundflower / Loopback virtual audio devices), and
resamples cleanly to 16 kHz mono float32 via FFmpeg libswresample (PyAV).
"""

from __future__ import annotations

import queue
import shutil
import subprocess
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

TARGET_SAMPLE_RATE = 16000

_VIRTUAL_LOOPBACK_HINTS = (
    "blackhole",
    "soundflower",
    "loopback",
    "vb-cable",
    "existential",
    "multi-output",
)


@dataclass(frozen=True)
class AudioDevice:
    index: int
    name: str
    is_loopback: bool
    is_default: bool
    channels: int
    sample_rate: int


@dataclass
class AudioChunk:
    speaker: str  # "YOU" or "TEAMS"
    samples: np.ndarray  # float32 mono at 16 kHz
    start: float
    end: float


def _is_virtual_loopback(name: str) -> bool:
    low = (name or "").lower()
    return any(hint in low for hint in _VIRTUAL_LOOPBACK_HINTS)


def _to_mono_16k(data: np.ndarray, src_rate: int) -> np.ndarray:
    """Convert float32 ndarray (frames, channels) or (frames,) to anti aliased mono float32 16 kHz."""
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    arr = np.ascontiguousarray(arr, dtype=np.float32)
    if arr.size == 0 or src_rate == TARGET_SAMPLE_RATE:
        return arr

    try:
        import av

        frame = av.AudioFrame.from_ndarray(arr.reshape(1, -1), format="fltp", layout="mono")
        frame.sample_rate = int(src_rate)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=TARGET_SAMPLE_RATE)
        out_frames = resampler.resample(frame) + resampler.resample(None)
        if out_frames:
            merged = np.concatenate([f.to_ndarray().reshape(-1) for f in out_frames]).astype(np.float32)
            return np.ascontiguousarray(merged, dtype=np.float32)
    except Exception:
        pass

    ratio = src_rate / TARGET_SAMPLE_RATE
    if ratio > 1.5:
        win = max(2, int(round(ratio)))
        kernel = np.ones(win, dtype=np.float32) / win
        arr = np.convolve(arr, kernel, mode="same")
    out_len = max(1, int(round(arr.size * TARGET_SAMPLE_RATE / src_rate)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False)
    return np.ascontiguousarray(np.interp(x_new, x_old, arr), dtype=np.float32)


def list_audio_devices() -> tuple[list[AudioDevice], list[AudioDevice]]:
    """Return (microphones, loopback_devices) available on macOS CoreAudio."""
    import sounddevice as sd

    mics: list[AudioDevice] = []
    loopbacks: list[AudioDevice] = []
    try:
        default_in = sd.default.device[0] if isinstance(sd.default.device, (list, tuple)) else None
    except Exception:
        default_in = None

    devices = sd.query_devices()
    for idx, info in enumerate(devices):
        max_in = int(info.get("max_input_channels", 0))
        if max_in <= 0:
            continue
        name = str(info.get("name", f"Device {idx}"))
        rate = int(round(float(info.get("default_samplerate", 48000))))
        if _is_virtual_loopback(name):
            loopbacks.append(
                AudioDevice(
                    index=idx,
                    name=name,
                    is_loopback=True,
                    is_default=("blackhole 2ch" in name.lower()),
                    channels=min(max_in, 2),
                    sample_rate=rate,
                )
            )
        else:
            mics.append(
                AudioDevice(
                    index=idx,
                    name=name,
                    is_loopback=False,
                    is_default=(idx == default_in),
                    channels=min(max_in, 2),
                    sample_rate=rate,
                )
            )
    if loopbacks and not any(d.is_default for d in loopbacks):
        first = loopbacks[0]
        loopbacks[0] = AudioDevice(
            index=first.index,
            name=first.name,
            is_loopback=True,
            is_default=True,
            channels=first.channels,
            sample_rate=first.sample_rate,
        )
    return mics, loopbacks


def _pick_device(devices: list[AudioDevice], index: int | None) -> AudioDevice | None:
    if not devices:
        return None
    if index is not None:
        for d in devices:
            if d.index == index:
                return d
    for d in devices:
        if d.is_default:
            return d
    return devices[0]


def test_audio_devices(
    mic_index: int | None,
    loopback_index: int | None,
    duration_seconds: float = 1.4,
) -> dict[str, dict[str, Any]]:
    """Open selected macOS microphone and BlackHole loopback briefly and report peak levels."""
    import sounddevice as sd

    mics, loops = list_audio_devices()
    mic_dev = _pick_device(mics, mic_index)
    loop_dev = _pick_device(loops, loopback_index)

    results: dict[str, dict[str, Any]] = {}
    peaks: dict[str, float] = {"YOU": 0.0, "TEAMS": 0.0}
    streams: list[Any] = []

    def make_cb(speaker: str):
        def _cb(indata: np.ndarray, _frames: int, _ti: Any, _st: Any) -> None:
            if indata is not None and indata.size:
                rms = float(np.sqrt(np.mean(np.square(indata, dtype=np.float32))))
                peaks[speaker] = max(peaks[speaker], min(1.0, rms * 10.0))

        return _cb

    for dev, speaker in ((mic_dev, "YOU"), (loop_dev, "TEAMS")):
        if dev is None:
            msg = (
                "BlackHole 2ch not found (run: brew install blackhole-2ch)"
                if speaker == "TEAMS"
                else "No microphone available"
            )
            results[speaker] = {"ok": False, "name": "None", "peak": 0.0, "error": msg}
            continue
        try:
            st = sd.InputStream(
                device=dev.index,
                samplerate=dev.sample_rate,
                channels=dev.channels,
                dtype="float32",
                callback=make_cb(speaker),
            )
            st.start()
            streams.append(st)
            results[speaker] = {"ok": True, "name": dev.name, "peak": 0.0, "error": ""}
        except Exception as exc:
            results[speaker] = {"ok": False, "name": dev.name, "peak": 0.0, "error": str(exc)}

    if streams:
        time.sleep(max(0.4, duration_seconds))
    for st in streams:
        try:
            st.stop()
            st.close()
        except Exception:
            pass

    for sp in ("YOU", "TEAMS"):
        if sp in results:
            results[sp]["peak"] = peaks[sp]
    return results


class _SpeakerAccumulator:
    """Buffers resampled mono audio for one speaker and emits VAD aware chunks."""

    def __init__(
        self,
        speaker: str,
        chunk_queue: queue.Queue[AudioChunk],
        session_t0: float,
        chunk_seconds: float,
        silence_rms: float,
    ) -> None:
        self.speaker = speaker
        self.chunk_queue = chunk_queue
        self.session_t0 = session_t0
        self.max_samples = int(TARGET_SAMPLE_RATE * max(3.0, chunk_seconds))
        self.min_emit_samples = int(TARGET_SAMPLE_RATE * 1.2)
        self.silence_rms = silence_rms
        self.hangover_ticks = 6

        self.buffer: list[np.ndarray] = []
        self.buffered_samples = 0
        self.chunk_start = 0.0
        self.speech_seen = False
        self.silent_ticks = 0

    def push(self, mono: np.ndarray, now: float) -> float:
        rms = float(np.sqrt(np.mean(np.square(mono))))
        is_speech = rms >= self.silence_rms
        if not self.buffer:
            if not is_speech:
                return min(1.0, rms * 10.0)
            self.chunk_start = max(0.0, now - self.session_t0)

        self.buffer.append(mono)
        self.buffered_samples += mono.size
        if is_speech:
            self.speech_seen = True
            self.silent_ticks = 0
        else:
            self.silent_ticks += 1

        if self.buffered_samples >= self.max_samples or (self.speech_seen and self.silent_ticks >= self.hangover_ticks):
            self.flush(now)
        return min(1.0, rms * 10.0)

    def flush(self, now: float | None = None) -> None:
        if self.speech_seen and self.buffered_samples >= self.min_emit_samples:
            merged = np.concatenate(self.buffer).astype(np.float32)
            ts_now = now if now is not None else time.monotonic()
            end_ts = max(self.chunk_start + 0.1, ts_now - self.session_t0)
            self.chunk_queue.put(
                AudioChunk(
                    speaker=self.speaker,
                    samples=merged,
                    start=self.chunk_start,
                    end=end_ts,
                )
            )
        self.buffer = []
        self.buffered_samples = 0
        self.speech_seen = False
        self.silent_ticks = 0


class SessionAudioRecorder:
    """Lightweight disk recorder for low CPU Antigravity audio mode."""

    def __init__(self, session_dir: Path) -> None:
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._files: dict[str, wave.Wave_write] = {}
        self._paths: dict[str, Path] = {}
        self._samples_written: dict[str, int] = {}

    def append(self, speaker: str, mono: np.ndarray) -> None:
        if mono.size == 0:
            return
        pcm16 = (np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
        with self._lock:
            wf = self._files.get(speaker)
            if wf is None:
                path = self.session_dir / f"{speaker.lower()}.wav"
                wf = wave.open(str(path), "wb")
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(TARGET_SAMPLE_RATE)
                self._files[speaker] = wf
                self._paths[speaker] = path
                self._samples_written[speaker] = 0
            wf.writeframes(pcm16)
            self._samples_written[speaker] = self._samples_written.get(speaker, 0) + mono.size

    def duration_seconds(self) -> float:
        with self._lock:
            if not self._samples_written:
                return 0.0
            return max(self._samples_written.values()) / float(TARGET_SAMPLE_RATE)

    def close(self) -> None:
        with self._lock:
            for wf in self._files.values():
                try:
                    wf.close()
                except Exception:
                    pass
            self._files.clear()

    def _read_tail_wav(self, speaker: str, max_seconds: float | None, dst: Path) -> bool:
        src = self._paths.get(speaker)
        if src is None or not src.exists():
            return False
        with self._lock:
            wf_open = self._files.get(speaker)
            if wf_open is not None:
                try:
                    wf_open._patchheader()
                except Exception:
                    pass
        try:
            with wave.open(str(src), "rb") as r:
                total = r.getnframes()
                if total == 0:
                    return False
                keep = total if max_seconds is None else min(total, int(max_seconds * TARGET_SAMPLE_RATE))
                if keep < total:
                    r.setpos(total - keep)
                frames = r.readframes(keep)
            with wave.open(str(dst), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(TARGET_SAMPLE_RATE)
                w.writeframes(frames)
            return True
        except Exception:
            return False

    def export_audio_segments(
        self,
        out_dir: Path,
        *,
        max_seconds_tail: float | None = None,
        segment_seconds: int = 1200,
    ) -> list[tuple[str, Path]]:
        out_dir.mkdir(parents=True, exist_ok=True)
        ffmpeg = shutil.which("ffmpeg")
        results: list[tuple[str, Path]] = []
        for speaker in ("TEAMS", "YOU"):
            if speaker not in self._paths:
                continue
            wav_tmp = out_dir / f"{speaker.lower()}_snap.wav"
            if not self._read_tail_wav(speaker, max_seconds_tail, wav_tmp):
                continue
            if ffmpeg is None:
                results.append((speaker, wav_tmp))
                continue
            if max_seconds_tail is not None:
                mp3_out = out_dir / f"{speaker.lower()}_recent.mp3"
                proc = subprocess.run(
                    [
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(wav_tmp),
                        "-ac", "1", "-ar", "16000", "-b:a", "32k",
                        str(mp3_out),
                    ],
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
                wav_tmp.unlink(missing_ok=True)
                if proc.returncode == 0 and mp3_out.exists():
                    results.append((speaker, mp3_out))
            else:
                pattern = out_dir / f"{speaker.lower()}_%02d.mp3"
                proc = subprocess.run(
                    [
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(wav_tmp),
                        "-ac", "1", "-ar", "16000", "-b:a", "32k",
                        "-f", "segment", "-segment_time", str(segment_seconds),
                        str(pattern),
                    ],
                    capture_output=True,
                    timeout=180,
                    check=False,
                )
                wav_tmp.unlink(missing_ok=True)
                parts = sorted(out_dir.glob(f"{speaker.lower()}_*.mp3"))
                if proc.returncode == 0 and parts:
                    for idx, part in enumerate(parts, start=1):
                        lbl = speaker if len(parts) == 1 else f"{speaker} part {idx}"
                        results.append((lbl, part))
        return results

    def export_mixed_replay_mp3(self, out_path: Path) -> Path | None:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            return None
        existing = [p for sp in ("TEAMS", "YOU") if (p := self._paths.get(sp)) and p.exists() and p.stat().st_size > 44]
        if not existing:
            return None
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if len(existing) == 1:
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(existing[0]),
                "-ac", "1", "-ar", "16000", "-b:a", "32k",
                str(out_path),
            ]
        else:
            cmd = [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(existing[0]),
                "-i", str(existing[1]),
                "-filter_complex", "amix=inputs=2:duration=longest:normalize=0",
                "-ac", "1", "-ar", "16000", "-b:a", "32k",
                str(out_path),
            ]
        proc = subprocess.run(cmd, capture_output=True, timeout=180, check=False)
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
            return out_path
        return None

    def cleanup_raw_wavs(self) -> int:
        self.close()
        removed = 0
        for p in list(self._paths.values()):
            try:
                if p.exists():
                    p.unlink()
                    removed += 1
            except Exception:
                pass
        for p in self.session_dir.glob("*.wav"):
            try:
                p.unlink()
                removed += 1
            except Exception:
                pass
        return removed

    def mark_completed(self) -> None:
        try:
            (self.session_dir / ".done").write_text("ok", encoding="utf-8")
        except Exception:
            pass

    @classmethod
    def from_existing(cls, session_dir: Path) -> "SessionAudioRecorder":
        rec = cls(session_dir)
        for speaker in ("TEAMS", "YOU"):
            p = session_dir / f"{speaker.lower()}.wav"
            if p.exists() and p.stat().st_size > 1000:
                rec._paths[speaker] = p
                try:
                    with wave.open(str(p), "rb") as wf:
                        rec._samples_written[speaker] = wf.getnframes()
                except Exception:
                    rec._samples_written[speaker] = max(0, (p.stat().st_size - 44) // 2)
        return rec


def find_unfinished_sessions(output_dir: Path) -> list[tuple[Path, float]]:
    sessions_root = output_dir / "_sessions"
    if not sessions_root.exists():
        return []
    found: list[tuple[Path, float]] = []
    for folder in sorted(sessions_root.iterdir(), reverse=True):
        if not folder.is_dir() or (folder / ".done").exists():
            continue
        wavs = [p for p in (folder / "teams.wav", folder / "you.wav") if p.exists() and p.stat().st_size > 32000]
        if not wavs:
            continue
        est_sec = max((p.stat().st_size - 44) / float(TARGET_SAMPLE_RATE * 2) for p in wavs)
        if est_sec >= 2.0:
            found.append((folder, est_sec))
    return found


class DualAudioCapture:
    """Captures macOS microphone and BlackHole 2ch loopback simultaneously."""

    def __init__(
        self,
        chunk_queue: queue.Queue[AudioChunk],
        *,
        mic_index: int | None = None,
        loopback_index: int | None = None,
        chunk_seconds: float = 5.0,
        silence_rms: float = 0.008,
        recorder: SessionAudioRecorder | None = None,
        on_level: Callable[[str, float], None] | None = None,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.chunk_queue = chunk_queue
        self.mic_index = mic_index
        self.loopback_index = loopback_index
        self.chunk_seconds = max(3.0, float(chunk_seconds))
        self.silence_rms = float(silence_rms)
        self.recorder = recorder
        self.on_level = on_level
        self.on_status = on_status

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._raw_queue: queue.Queue[tuple[str, np.ndarray, int, float]] = queue.Queue(maxsize=400)
        self._worker: threading.Thread | None = None
        self._streams: list[Any] = []
        self._accumulators: dict[str, _SpeakerAccumulator] = {}
        self._session_t0 = 0.0
        self.mic_name = "None"
        self.loopback_name = "None"
        self.active_speakers: list[str] = []

    @property
    def is_running(self) -> bool:
        return bool(self._streams) and not self._stop_event.is_set()

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._pause_event.set()
        else:
            self._pause_event.clear()

    def start(self, session_t0: float | None = None) -> None:
        import sounddevice as sd

        self._stop_event.clear()
        self._pause_event.clear()
        self._session_t0 = session_t0 if session_t0 is not None else time.monotonic()

        while not self._raw_queue.empty():
            try:
                self._raw_queue.get_nowait()
            except queue.Empty:
                break

        mics, loops = list_audio_devices()
        mic_dev = _pick_device(mics, self.mic_index)
        loop_dev = _pick_device(loops, self.loopback_index)

        if mic_dev is None and loop_dev is None:
            raise RuntimeError("No microphone or BlackHole loopback audio device found.")

        self.mic_name = mic_dev.name if mic_dev else "Unavailable"
        self.loopback_name = loop_dev.name if loop_dev else "Unavailable (install BlackHole 2ch)"

        self._accumulators = {}
        self._streams = []
        self.active_speakers = []
        errors: list[str] = []

        def make_callback(speaker: str, src_rate: int):
            def _cb(indata: np.ndarray, _frames: int, _ti: Any, _st: Any) -> None:
                if self._stop_event.is_set() or self._pause_event.is_set():
                    return
                if indata is not None and indata.size:
                    try:
                        self._raw_queue.put_nowait((speaker, indata.copy(), src_rate, time.monotonic()))
                    except queue.Full:
                        pass

            return _cb

        for dev, speaker in ((mic_dev, "YOU"), (loop_dev, "TEAMS")):
            if dev is None:
                if speaker == "TEAMS":
                    errors.append("BlackHole 2ch not installed (brew install blackhole-2ch)")
                continue
            try:
                blocksize = max(512, int(dev.sample_rate * 0.1))
                st = sd.InputStream(
                    device=dev.index,
                    samplerate=dev.sample_rate,
                    channels=dev.channels,
                    dtype="float32",
                    blocksize=blocksize,
                    callback=make_callback(speaker, dev.sample_rate),
                )
                st.start()
                self._accumulators[speaker] = _SpeakerAccumulator(
                    speaker=speaker,
                    chunk_queue=self.chunk_queue,
                    session_t0=self._session_t0,
                    chunk_seconds=self.chunk_seconds,
                    silence_rms=self.silence_rms,
                )
                self._streams.append(st)
                self.active_speakers.append(speaker)
            except Exception as exc:
                errors.append(f"{speaker} ({dev.name}): {exc}")

        if not self._streams:
            raise RuntimeError("Could not open macOS audio stream(s): " + "; ".join(errors))

        self._worker = threading.Thread(target=self._process_loop, name="audio-processor", daemon=True)
        self._worker.start()

        if self.on_status:
            if errors:
                self.on_status(f"Listening ({'/'.join(self.active_speakers)}) with warning: {'; '.join(errors)}")
            else:
                self.on_status(f"Listening: Mic [{self.mic_name}] + Loopback [{self.loopback_name}]")

    def stop(self) -> None:
        self._stop_event.set()
        for st in self._streams:
            try:
                st.stop()
            except Exception:
                pass
            try:
                st.close()
            except Exception:
                pass
        self._streams = []

        if self._worker is not None:
            self._worker.join(timeout=2.0)
            self._worker = None

        for acc in self._accumulators.values():
            acc.flush()
        if self.recorder is not None:
            self.recorder.close()
        self.active_speakers = []

    def _process_loop(self) -> None:
        while not self._stop_event.is_set() or not self._raw_queue.empty():
            try:
                speaker, raw, src_rate, now = self._raw_queue.get(timeout=0.15)
            except queue.Empty:
                continue
            acc = self._accumulators.get(speaker)
            if acc is None:
                continue
            mono = _to_mono_16k(raw, src_rate=src_rate)
            if mono.size == 0:
                continue
            if self.recorder is not None:
                self.recorder.append(speaker, mono)
            level = acc.push(mono, now)
            if self.on_level:
                self.on_level(speaker, level)

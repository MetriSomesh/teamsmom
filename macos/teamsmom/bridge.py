"""Bridge connecting TeamsMoM to the user's signed-in Antigravity CLI (`agy.exe`)."""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import AppConfig
from .lint import sanitize_mom_payload, strip_dashes
from .transcriber import TranscriptEntry, format_ts

SCHEMA_PATH = Path(__file__).resolve().parent / "mom_schema.json"


def _extract_version_tuple(model_id: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", model_id)]
    return tuple(nums) if nums else (0,)


def pick_best_model(models: list[tuple[str, str]], preference: str = "latest", effort: str = "medium") -> tuple[str, str]:
    """Select the newest matching model at the requested effort level."""
    if not models:
        fallback = f"gemini-helium-{effort}"
        return fallback, f"Gemini Helium ({effort.title()})"

    pref = (preference or "latest").strip().lower()
    if pref != "latest":
        for model_id, label in models:
            if model_id.lower() == pref or label.lower() == pref:
                return model_id, label

    eff = (effort or "medium").strip().lower()
    matching = [(mid, lbl) for mid, lbl in models if f"-{eff}" in mid.lower() or f"({eff})" in lbl.lower()]
    pool = matching if matching else models

    # Prefer the highest numeric version first while keeping CLI catalog order as tie-breaker
    # (agy lists the newest flagship family first when versions match or are unnumbered).
    ranked = sorted(
        enumerate(pool),
        key=lambda item: (_extract_version_tuple(item[1][0]), -item[0]),
        reverse=True,
    )
    return ranked[0][1]


def _extract_json_object(text: str) -> dict[str, Any]:
    """Extract a JSON object from agy `--output-format json` stdout or raw text."""
    stripped = (text or "").strip()
    if not stripped:
        raise ValueError("Antigravity returned empty output.")

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            # agy `--output-format json` wraps the answer in structured_output or result.
            for key in ("structured_output", "structuredOutput", "result", "response", "data"):
                val = parsed.get(key)
                if isinstance(val, dict) and ("assigned_to_me" in val or "action_items" in val):
                    return val
                if isinstance(val, str):
                    try:
                        inner = json.loads(val)
                        if isinstance(inner, dict) and ("assigned_to_me" in inner or "action_items" in inner):
                            return inner
                    except json.JSONDecodeError:
                        pass
            if "assigned_to_me" in parsed or "action_items" in parsed:
                return parsed
            # If agy returned plain text inside `result`/`response`, scan it below.
            for key in ("result", "response", "text", "content"):
                if isinstance(parsed.get(key), str):
                    stripped = parsed[key]
                    break
    except json.JSONDecodeError:
        pass

    # Fallback: locate the outermost JSON object block (handles optional markdown fences).
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", stripped, flags=re.DOTALL | re.IGNORECASE)
    if fence:
        return json.loads(fence.group(1))
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        return json.loads(stripped[start : end + 1])
    raise ValueError(f"Could not parse JSON MoM payload from response:\n{stripped[:400]}")


class AntigravityBridge:
    """Invokes the local signed-in `agy.exe` CLI for live Q&A and structured MoM creation."""

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self._cached_models: list[tuple[str, str]] | None = None

    def discover_models(self, *, refresh: bool = False) -> list[tuple[str, str]]:
        """Query `agy models` and return [(model_id, display_label), ...]."""
        if self._cached_models is not None and not refresh:
            return list(self._cached_models)

        try:
            proc = subprocess.run(
                [self.cfg.agy_path, "models"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            models: list[tuple[str, str]] = []
            for raw in (proc.stdout or "").splitlines():
                line = raw.strip()
                if not line:
                    continue
                if "\t" in line:
                    model_id, label = line.split("\t", 1)
                    models.append((model_id.strip(), label.strip()))
                elif " " in line and not line.lower().startswith("fetching"):
                    parts = line.split(None, 1)
                    models.append((parts[0].strip(), parts[1].strip()))
            self._cached_models = models
            return list(models)
        except Exception:
            return []

    def resolve_model(self, *, refresh: bool = False) -> tuple[str, str]:
        models = self.discover_models(refresh=refresh)
        return pick_best_model(models, self.cfg.model_preference, self.cfg.effort)

    def _run_agy(
        self,
        prompt: str,
        *,
        output_format: str = "text",
        schema_path: Path | None = None,
        add_dir: Path | None = None,
        timeout: int = 240,
    ) -> str:
        model_id, _ = self.resolve_model()
        cmd = [
            self.cfg.agy_path,
            "--model",
            model_id,
            "--effort",
            self.cfg.effort,
            "--output-format",
            output_format,
            "--disable-slash-commands",
        ]
        if schema_path is not None:
            cmd.extend(["--json-schema", str(schema_path)])
        if add_dir is not None:
            cmd.extend(["--add-dir", str(add_dir)])
        cmd.extend(["-p", prompt])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0 and not (proc.stdout or "").strip():
            stderr = (proc.stderr or "").strip()
            raise RuntimeError(f"agy exited with code {proc.returncode}: {stderr[:400]}")
        return (proc.stdout or "").strip()

    def _glossary_hint(self) -> str:
        terms = self.cfg.glossary_terms()
        if not terms:
            return ""
        return (
            "Known team names, acronyms, and project codenames (spell these accurately if heard): "
            + ", ".join(terms)
            + "."
        )

    def ask_live(self, question: str, entries: list[TranscriptEntry]) -> str:
        """Answer a mid-meeting catch-up question using the rolling transcript."""
        if not entries:
            return "No meeting speech has been captured yet. Start recording and try again."

        identity = self.cfg.identity_terms()
        identity_hint = (
            f"The user attending this meeting goes by: {', '.join(identity)}. "
            "Treat speaker tag YOU as this user."
            if identity
            else "Treat speaker tag YOU as the user attending this meeting."
        )
        glossary_hint = self._glossary_hint()
        recent = entries[-140:]
        transcript_text = "\n".join(e.to_line() for e in recent)

        # Keep CLI argument comfortably below Windows command line limits.
        if len(transcript_text) > 18000:
            transcript_text = transcript_text[-18000:]

        prompt = (
            "You are a concise live meeting assistant helping a teammate who zoned out for a moment. "
            "The transcript can mix English, Hindi, and Marathi. Understand all three and answer in clear English. "
            "Strict formatting rule: do NOT use any dashes (no em dash, no en dash, no hyphen bullets). "
            f"{identity_hint} {glossary_hint}\n\n"
            f"Question: {question.strip()}\n\n"
            f"Recent transcript:\n{transcript_text}"
        )
        answer = self._run_agy(prompt, output_format="text", timeout=90)
        return strip_dashes(answer, preserve_dates=True)

    def ask_live_audio(self, question: str, audio_clips: list[tuple[str, Path]], work_dir: Path) -> str:
        """Answer a mid-meeting question directly from recent recorded audio clips via Antigravity."""
        if not audio_clips:
            return "No audio has been captured yet. Start recording and try again."

        identity = self.cfg.identity_terms()
        identity_hint = (
            f"The user attending this meeting goes by: {', '.join(identity)}. "
            "Audio labeled YOU is the user's microphone; TEAMS is everyone else."
            if identity
            else "Audio labeled YOU is the user's microphone; TEAMS is everyone else."
        )
        glossary_hint = self._glossary_hint()
        file_list = "\n".join(f"- {label}: '{path}'" for label, path in audio_clips)
        prompt = (
            "You are a concise live meeting assistant helping a teammate who zoned out for a moment. "
            "Use your read_file tool to listen to the audio clip(s) below. "
            "The speech can mix English, Hindi, and Marathi. Understand all three and answer in clear English. "
            "Strict formatting rule: do NOT use any dashes (no em dash, no en dash, no hyphen bullets). "
            f"{identity_hint} {glossary_hint}\n\n"
            f"Audio clips (most recent ~2.5 minutes):\n{file_list}\n\n"
            f"Question: {question.strip()}"
        )
        answer = self._run_agy(prompt, output_format="text", add_dir=work_dir, timeout=120)
        return strip_dashes(answer, preserve_dates=True)

    def _parse_transcript_entries(self, raw_tr: list[Any], started_at: datetime) -> list[TranscriptEntry]:
        entries: list[TranscriptEntry] = []
        for item in raw_tr or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            ts_str = str(item.get("timestamp", "00:00"))
            parts = [int(p) for p in re.findall(r"\d+", ts_str)]
            if len(parts) == 3:
                sec = parts[0] * 3600 + parts[1] * 60 + parts[2]
            elif len(parts) == 2:
                sec = parts[0] * 60 + parts[1]
            elif len(parts) == 1:
                sec = parts[0]
            else:
                sec = 0
            entries.append(
                TranscriptEntry(
                    start=float(sec),
                    end=float(sec + 5),
                    speaker=str(item.get("speaker", "TEAMS")).strip() or "TEAMS",
                    text=text,
                    language=str(item.get("language", "en")).strip() or "en",
                    created_at=started_at.isoformat(timespec="seconds"),
                )
            )
        entries.sort(key=lambda e: e.start)
        return entries

    def _summarize_audio_chunk(
        self,
        label: str,
        path: Path,
        work_dir: Path,
        identity_text: str,
        glossary_hint: str,
        lang_hint: str,
    ) -> str:
        """Extract timestamped transcript lines and key facts from one long-meeting audio slice."""
        prompt = (
            "Use your read_file tool to listen to the audio segment below and produce concise, accurate notes.\n"
            f"Segment label: {label}\n"
            f"File: '{path}'\n"
            f"{lang_hint}\n"
            f"{identity_text}\n"
            + (f"{glossary_hint}\n" if glossary_hint else "")
            + "Speaker diarization: keep YOU for the user's mic track; on TEAMS tracks identify distinct voices "
            "by name when clearly addressed or introduced, otherwise label them Speaker 2, Speaker 3, etc.\n"
            "Write out:\n"
            "1. Key timestamped transcript lines: `[MM:SS] SPEAKER (en/hi/mr): text`\n"
            "2. Tasks assigned to the user and all other action items with owners and due dates.\n"
            "3. Decisions, open questions, risks, and blockers.\n"
            "Do NOT use em dashes or en dashes."
        )
        return self._run_agy(prompt, output_format="text", add_dir=work_dir, timeout=240)

    def generate_mom_from_audio(
        self,
        *,
        meeting_title: str,
        audio_clips: list[tuple[str, Path]],
        work_dir: Path,
        started_at: datetime,
        duration_seconds: float,
    ) -> tuple[dict[str, Any], list[TranscriptEntry]]:
        """Transcribe and build a complete MoM directly from audio clips.

        Automatically switches to map-reduce chunk notes for long meetings (3+ clips)
        so 60 to 90+ minute calls never lose middle details or hit a single-call timeout.
        """
        model_id, model_label = self.resolve_model()
        identity = self.cfg.identity_terms()
        identity_text = (
            f"User identity and aliases: {', '.join(identity)}. Audio labeled YOU is this user; TEAMS is everyone else."
            if identity
            else "Audio labeled YOU is the user attending the meeting; TEAMS is everyone else."
        )
        glossary_hint = self._glossary_hint()
        lang_hint = (
            "The meeting may mix English, Hindi, and Marathi (including Hinglish and Marathi English code switching)."
            if self.cfg.language_mode == "auto"
            else f"Primary language hint: {self.cfg.language_mode}."
        )
        diarization_rule = (
            "Speaker diarization: label the user's microphone audio as YOU. On TEAMS audio, identify distinct "
            "speakers by name using context, introductions, and the team glossary when clear; otherwise use "
            "consistent labels such as Speaker 2, Speaker 3."
        )

        # Long meeting map-reduce path (typically 40+ min calls split into multiple 20-min MP3 segments).
        if len(audio_clips) >= 3:
            part_notes: list[str] = []
            for label, path in audio_clips:
                note = self._summarize_audio_chunk(label, path, work_dir, identity_text, glossary_hint, lang_hint)
                part_notes.append(f"=== {label} ===\n{note}")
            combined = "\n\n".join(part_notes)
            combined_file = work_dir / "combined_notes.txt"
            combined_file.write_text(combined, encoding="utf-8")
            merge_prompt = (
                "Read the combined chronological segment notes at "
                f"'{combined_file}' and merge them into a single deduplicated Minutes of Meeting (MoM) JSON object "
                "matching the required schema.\n"
                "Rules:\n"
                "1. Preserve every assigned task, decision, open question, risk, and key speaker name accurately.\n"
                "2. Include a chronological `transcript` array built from the timestamped lines across all segments.\n"
                "3. Strict typography rule: NEVER use dashes anywhere in prose (no em dash, no en dash, no spaced hyphens, "
                "no hyphenated filler). Only keep YYYY-MM-DD in due_date if an exact date exists.\n"
                f"4. {identity_text}\n"
                + (f"5. {glossary_hint}\n" if glossary_hint else "")
                + "6. Assign sequential IDs like A1, A2, A3 to action_items.\n\n"
                f"Meeting title: {meeting_title}\n"
                f"Date: {started_at.strftime('%Y-%m-%d %H:%M')}\n"
                f"Duration: {format_ts(duration_seconds)}\n"
            )
            raw = self._run_agy(
                merge_prompt,
                output_format="json",
                schema_path=SCHEMA_PATH,
                add_dir=work_dir,
                timeout=300,
            )
        else:
            file_list = "\n".join(f"- {label}: '{path}'" for label, path in audio_clips)
            prompt = (
                "Use your read_file tool to listen carefully to every audio file listed below, "
                "then return a detailed, accurate Minutes of Meeting (MoM) JSON object matching the required schema.\n"
                "Rules:\n"
                f"1. {lang_hint} Understand every language accurately and write the MoM summaries and tasks in clear English.\n"
                "2. Include a chronological `transcript` array covering key spoken turns with timestamp (MM:SS or HH:MM:SS), "
                "speaker, language (en, hi, or mr), and accurate text (keep English in Latin script; "
                "write Hindi/Marathi naturally as spoken).\n"
                f"3. {diarization_rule}\n"
                "4. Strict typography rule: NEVER use dashes anywhere in prose (no em dash, no en dash, no spaced hyphens, "
                "no hyphenated filler). Use commas, periods, or colons instead. Only keep YYYY-MM-DD in due_date if an exact date exists.\n"
                "5. Pay special attention to tasks assigned to the user so they never miss what they promised to do. "
                f"{identity_text}\n"
                + (f"6. {glossary_hint}\n" if glossary_hint else "")
                + "7. Assign sequential IDs like A1, A2, A3 to action_items.\n"
                "8. If a section has no items, return an empty array.\n\n"
                f"Meeting title: {meeting_title}\n"
                f"Date: {started_at.strftime('%Y-%m-%d %H:%M')}\n"
                f"Duration: {format_ts(duration_seconds)}\n\n"
                f"Audio files to inspect:\n{file_list}"
            )
            raw = self._run_agy(
                prompt,
                output_format="json",
                schema_path=SCHEMA_PATH,
                add_dir=work_dir,
                timeout=360,
            )

        mom = _extract_json_object(raw)
        mom = sanitize_mom_payload(mom)
        entries = self._parse_transcript_entries(mom.pop("transcript", []), started_at)

        mom.setdefault("title", strip_dashes(meeting_title))
        if not mom.get("title"):
            mom["title"] = strip_dashes(meeting_title)
        mom["meta"] = {
            "date": started_at.strftime("%Y-%m-%d"),
            "time": started_at.strftime("%H:%M"),
            "duration": format_ts(duration_seconds),
            "duration_seconds": round(duration_seconds, 1),
            "model_id": model_id,
            "model_label": strip_dashes(model_label),
            "effort": self.cfg.effort,
            "segment_count": len(entries),
            "transcription_mode": "antigravity audio (chunked)" if len(audio_clips) >= 3 else "antigravity audio",
        }
        return mom, entries

    def generate_mom(
        self,
        *,
        meeting_title: str,
        entries: list[TranscriptEntry],
        started_at: datetime,
        duration_seconds: float,
    ) -> dict[str, Any]:
        """Generate a structured, sanitized, dash-free MoM dictionary from the transcript."""
        model_id, model_label = self.resolve_model()
        identity = self.cfg.identity_terms()
        identity_text = (
            f"User identity and aliases: {', '.join(identity)}. Also treat speaker label YOU as this user."
            if identity
            else "Treat speaker label YOU as the user attending the meeting."
        )

        glossary_hint = self._glossary_hint()
        transcript_body = "\n".join(e.to_line() for e in entries) if entries else "[00:00] TEAMS: (No speech captured)"
        prompt_text = (
            "Create a detailed, accurate Minutes of Meeting (MoM) JSON object matching the required schema.\n"
            "Rules:\n"
            "1. The transcript may mix English, Hindi, and Marathi (including Hinglish and Marathi English code switching). "
            "Understand every language accurately and write the MoM in clear, natural professional English.\n"
            "2. Strict typography rule: NEVER use dashes anywhere in prose (no em dash, no en dash, no spaced hyphens, no hyphenated filler). "
            "Use commas, periods, or colons instead. Only keep YYYY-MM-DD in due_date if an exact date exists, otherwise say TBD.\n"
            "3. Pay special attention to tasks assigned to the user so they never miss what they promised to do. "
            f"{identity_text}\n"
            + (f"4. {glossary_hint}\n" if glossary_hint else "")
            + "5. Keep source_quote short and close to what was actually said, with the matching timestamp (MM:SS or HH:MM:SS).\n"
            "6. Assign sequential IDs like A1, A2, A3 to action_items.\n"
            "7. If a section has no items, return an empty array.\n\n"
            f"Meeting title: {meeting_title}\n"
            f"Date: {started_at.strftime('%Y-%m-%d %H:%M')}\n"
            f"Duration: {format_ts(duration_seconds)}\n"
        )

        # Write full transcript to a temp directory and grant read access if large, avoiding Windows arg length limits.
        with tempfile.TemporaryDirectory(prefix="teamsmom_") as tmpdir:
            tmp_path = Path(tmpdir) / "meeting_transcript.txt"
            tmp_path.write_text(transcript_body, encoding="utf-8")

            if len(transcript_body) <= 14000:
                full_prompt = prompt_text + "\nTranscript:\n" + transcript_body
                raw = self._run_agy(
                    full_prompt,
                    output_format="json",
                    schema_path=SCHEMA_PATH,
                    timeout=240,
                )
            else:
                full_prompt = (
                    prompt_text
                    + f"\nRead the complete meeting transcript at file path '{tmp_path}' and return only the JSON object."
                )
                raw = self._run_agy(
                    full_prompt,
                    output_format="json",
                    schema_path=SCHEMA_PATH,
                    add_dir=Path(tmpdir),
                    timeout=300,
                )

        mom = _extract_json_object(raw)
        mom = sanitize_mom_payload(mom)

        # Ensure metadata fields are always populated reliably.
        mom.setdefault("title", strip_dashes(meeting_title))
        if not mom.get("title"):
            mom["title"] = strip_dashes(meeting_title)
        mom["meta"] = {
            "date": started_at.strftime("%Y-%m-%d"),
            "time": started_at.strftime("%H:%M"),
            "duration": format_ts(duration_seconds),
            "duration_seconds": round(duration_seconds, 1),
            "model_id": model_id,
            "model_label": strip_dashes(model_label),
            "effort": self.cfg.effort,
            "segment_count": len(entries),
        }
        return mom

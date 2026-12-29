"""Core automated tests for TeamsMoM."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from teamsmom.audio import SessionAudioRecorder, find_unfinished_sessions
from teamsmom.bridge import AntigravityBridge, _extract_json_object, pick_best_model
from teamsmom.config import AppConfig
from teamsmom.html_renderer import delete_meeting, list_meetings, render_meeting_html, update_archive_index
from teamsmom.lint import find_dash_violations, sanitize_mom_payload, strip_dashes
from teamsmom.transcriber import TranscriptEntry, load_transcript_file
from teamsmom.watcher import detect_teams_meeting_title


class LintTests(unittest.TestCase):
    def test_strip_dashes_removes_prose_dashes_and_keeps_iso_dates(self) -> None:
        raw = "Follow-up — send deck – before 2026-12-31 -- agreed by all - Rahul"
        cleaned = strip_dashes(raw)
        self.assertEqual(find_dash_violations(cleaned), [])
        self.assertIn("2026-12-31", cleaned)
        self.assertIn("Follow up", cleaned)
        self.assertNotIn("—", cleaned)
        self.assertNotIn("–", cleaned)

    def test_sanitize_mom_payload_preserves_technical_keys(self) -> None:
        payload = {
            "title": "Sprint Review — Q4",
            "summary": "We aligned – on rollout - next week.",
            "action_items": [
                {
                    "id": "A-1",
                    "task": "Fix sign-in bug — ASAP",
                    "due_date": "2027-01-05",
                    "timestamp": "02:14",
                    "source_quote": "Fix sign-in — urgent",
                }
            ],
        }
        cleaned = sanitize_mom_payload(payload)
        self.assertEqual(cleaned["title"], "Sprint Review, Q4")
        self.assertEqual(cleaned["action_items"][0]["id"], "A-1")
        self.assertEqual(cleaned["action_items"][0]["due_date"], "2027-01-05")
        self.assertEqual(cleaned["action_items"][0]["source_quote"], "Fix sign-in — urgent")
        self.assertEqual(find_dash_violations(cleaned["action_items"][0]["task"]), [])


class BridgeTests(unittest.TestCase):
    def test_pick_best_model_prefers_latest_medium(self) -> None:
        models = [
            ("gemini-helium-high", "Gemini Helium (High)"),
            ("gemini-helium-medium", "Gemini Helium (Medium)"),
            ("gemini-4-hydrogen-high", "Gemini Hydrogen (High)"),
            ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)"),
        ]
        mid, lbl = pick_best_model(models, preference="latest", effort="medium")
        self.assertEqual(mid, "gemini-4-hydrogen-medium")
        self.assertIn("Medium", lbl)

    def test_pick_best_model_respects_explicit_preference(self) -> None:
        models = [
            ("gemini-helium-medium", "Gemini Helium (Medium)"),
            ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)"),
        ]
        mid, _ = pick_best_model(models, preference="gemini-helium-medium", effort="medium")
        self.assertEqual(mid, "gemini-helium-medium")

    def test_extract_json_object_handles_envelope(self) -> None:
        wrapped = json.dumps(
            {
                "type": "result",
                "structured_output": {
                    "title": "Sync",
                    "assigned_to_me": [],
                    "action_items": [],
                },
            }
        )
        out = _extract_json_object(wrapped)
        self.assertEqual(out["title"], "Sync")


class TranscriptTests(unittest.TestCase):
    def test_load_vtt_and_txt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vtt = Path(tmp) / "call.vtt"
            vtt.write_text(
                "WEBVTT\n\n00:00:05.000 --> 00:00:10.000\n<v Rohan>Tu kal report bhej dena.</v>\n",
                encoding="utf-8",
            )
            entries = load_transcript_file(vtt)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].speaker, "Rohan")
            self.assertIn("report", entries[0].text)

            txt = Path(tmp) / "call.txt"
            txt.write_text("[01:12] TEAMS (mr): Udyaparyant update pathav.\n", encoding="utf-8")
            entries2 = load_transcript_file(txt)
            self.assertEqual(entries2[0].language, "mr")
            self.assertEqual(entries2[0].timestamp, "01:12")


class HtmlRendererTests(unittest.TestCase):
    def test_renders_self_contained_html_and_archive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "meetings"
            cfg = AppConfig(user_name="Somesh", output_dir=str(out_dir))
            mom = {
                "title": "Weekly Backend Sync — Mobile <script>alert(1)</script>",
                "summary": "Discussed API latency — agreed on caching.",
                "languages_detected": ["English", "Hindi", "Marathi"],
                "participants": ["Somesh", "Rohan", "Priya"],
                "assigned_to_me": [
                    {
                        "task": "Profile login endpoint — share report",
                        "due_date": "2027-01-03",
                        "priority": "high",
                        "context": "Asked by Rohan in Hindi.",
                        "timestamp": "01:10",
                        "source_quote": "Somesh tu login latency check kar",
                    }
                ],
                "action_items": [
                    {
                        "id": "A1",
                        "task": "Profile login endpoint",
                        "owner": "Somesh",
                        "due_date": "2027-01-03",
                        "priority": "high",
                        "status": "open",
                        "is_mine": True,
                        "timestamp": "01:10",
                        "source_quote": "Somesh tu login latency check kar",
                    }
                ],
                "decisions": [
                    {
                        "decision": "Move cache TTL to 5 minutes",
                        "rationale": "Reduces database reads during peak traffic.",
                        "owner": "Backend team",
                        "timestamp": "02:30",
                    }
                ],
                "open_questions": [],
                "risks_and_blockers": [],
                "topic_notes": [],
                "meta": {
                    "date": "2026-12-29",
                    "time": "23:20",
                    "duration": "12:04",
                    "model_label": "Gemini Hydrogen (Medium)",
                    "effort": "medium",
                },
            }
            entries = [
                TranscriptEntry(start=70.0, end=76.0, speaker="TEAMS", text="Somesh tu login latency check kar", language="hi"),
                TranscriptEntry(start=150.0, end=156.0, speaker="YOU", text="Ho, mi udyaparyant share karto.", language="mr"),
            ]
            html_path = render_meeting_html(
                mom=mom,
                entries=entries,
                output_dir=out_dir,
                cfg=cfg,
                audio_file="demo.mp3",
            )
            (out_dir / "demo.mp3").write_bytes(b"fake")
            index_path = update_archive_index(out_dir)

            page = html_path.read_text(encoding="utf-8")
            self.assertIn("Assigned to you", page)
            self.assertIn('command="--sort"', page)
            self.assertIn("color-scheme", page)
            self.assertIn('id="meeting-audio"', page)
            self.assertIn('src="demo.mp3"', page)
            self.assertNotIn("<script>alert(1)</script>", page)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
            # No unicode em/en dashes in rendered meeting page text.
            self.assertNotIn("—", page)
            self.assertNotIn("–", page)

            index_html = index_path.read_text(encoding="utf-8")
            self.assertIn(html_path.name, index_html)
            self.assertIn("My open tasks", index_html)
            self.assertIn("Profile login endpoint", index_html)
            self.assertIn("Audio replay", index_html)
            self.assertNotIn("—", index_html)
            self.assertNotIn("–", index_html)


class FeatureTests(unittest.TestCase):
    def test_glossary_hint_and_config(self) -> None:
        cfg = AppConfig(glossary=["Phoenix API", "Priya", "phoenix api", "OKR"])
        self.assertEqual(cfg.glossary_terms(), ["Phoenix API", "Priya", "OKR"])
        bridge = AntigravityBridge(cfg)
        hint = bridge._glossary_hint()
        self.assertIn("Phoenix API", hint)
        self.assertIn("Priya", hint)

    def test_session_recovery_and_wav_cleanup(self) -> None:
        import numpy as np

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "meetings"
            sess_dir = out_dir / "_sessions" / "20261229_235900"
            rec = SessionAudioRecorder(sess_dir)
            # Write ~3 seconds of 16 kHz audio.
            samples = np.zeros(16000 * 3, dtype=np.float32)
            rec.append("TEAMS", samples)
            rec.close()

            unfinished = find_unfinished_sessions(out_dir)
            self.assertEqual(len(unfinished), 1)
            self.assertEqual(unfinished[0][0], sess_dir)
            self.assertGreaterEqual(unfinished[0][1], 2.5)

            reloaded = SessionAudioRecorder.from_existing(sess_dir)
            reloaded.mark_completed()
            removed = reloaded.cleanup_raw_wavs()
            self.assertEqual(removed, 1)
            self.assertEqual(find_unfinished_sessions(out_dir), [])

    def test_watcher_runs_safely(self) -> None:
        result = detect_teams_meeting_title()
        self.assertTrue(result is None or isinstance(result, str))

    def test_archive_list_and_delete_meeting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "meetings"
            cfg = AppConfig(user_name="Somesh", output_dir=str(out_dir))
            mom = {
                "title": "Test Call",
                "summary": "Quick test.",
                "assigned_to_me": [],
                "action_items": [],
                "decisions": [],
                "meta": {"date": "2026-12-30", "time": "00:05", "duration": "00:10"},
            }
            html_path = render_meeting_html(mom=mom, entries=[], output_dir=out_dir, cfg=cfg, audio_file="clip.mp3")
            (out_dir / "clip.mp3").write_bytes(b"mp3")
            records = list_meetings(out_dir)
            self.assertEqual(len(records), 1)
            slug = records[0]["slug"]
            self.assertTrue(delete_meeting(out_dir, slug))
            self.assertFalse(html_path.exists())
            self.assertFalse((out_dir / "clip.mp3").exists())
            self.assertEqual(list_meetings(out_dir), [])


if __name__ == "__main__":
    unittest.main()

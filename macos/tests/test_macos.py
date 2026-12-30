"""Cross platform unit tests for the macOS edition of TeamsMoM."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from teamsmom.audio import SessionAudioRecorder, _is_virtual_loopback, _to_mono_16k, find_unfinished_sessions
from teamsmom.bridge import AntigravityBridge, pick_best_model
from teamsmom.config import AppConfig
from teamsmom.html_renderer import delete_meeting, list_meetings, render_meeting_html, update_archive_index
from teamsmom.lint import find_dash_violations, sanitize_mom_payload, strip_dashes
from teamsmom.watcher import detect_teams_meeting_title


class MacOSTeamsMoMTests(unittest.TestCase):
    def test_virtual_loopback_detection(self) -> None:
        self.assertTrue(_is_virtual_loopback("BlackHole 2ch"))
        self.assertTrue(_is_virtual_loopback("Soundflower (2ch)"))
        self.assertTrue(_is_virtual_loopback("Loopback Audio"))
        self.assertFalse(_is_virtual_loopback("MacBook Air Microphone"))
        self.assertFalse(_is_virtual_loopback("AirPods Pro"))

    def test_resample_stereo_to_mono_16k(self) -> None:
        sr = 48000
        t = np.linspace(0, 1.0, sr, endpoint=False, dtype=np.float32)
        stereo = np.stack([0.3 * np.sin(2 * np.pi * 440 * t), 0.3 * np.sin(2 * np.pi * 440 * t)], axis=1)
        mono = _to_mono_16k(stereo, src_rate=sr)
        self.assertEqual(mono.ndim, 1)
        self.assertTrue(15500 <= mono.size <= 16500)

    def test_recovery_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "meetings"
            sess = out_dir / "_sessions" / "20261230_100000"
            rec = SessionAudioRecorder(sess)
            rec.append("TEAMS", np.zeros(16000 * 3, dtype=np.float32))
            rec.close()
            self.assertEqual(len(find_unfinished_sessions(out_dir)), 1)
            reloaded = SessionAudioRecorder.from_existing(sess)
            reloaded.mark_completed()
            self.assertEqual(reloaded.cleanup_raw_wavs(), 1)
            self.assertEqual(find_unfinished_sessions(out_dir), [])

    def test_lint_bridge_html_and_archive(self) -> None:
        cleaned = strip_dashes("Follow-up — send note – by 2027-01-02")
        self.assertEqual(find_dash_violations(cleaned), [])
        self.assertIn("2027-01-02", cleaned)
        self.assertEqual(sanitize_mom_payload({"title": "Sync — M2"})["title"], "Sync, M2")

        models = [("gemini-helium-medium", "Gemini Helium (Medium)"), ("gemini-4-hydrogen-medium", "Gemini Hydrogen (Medium)")]
        mid, _ = pick_best_model(models, preference="latest", effort="medium")
        self.assertEqual(mid, "gemini-4-hydrogen-medium")

        cfg = AppConfig(user_name="Aarav", glossary=["Phoenix", "Priya"])
        self.assertIn("Phoenix", AntigravityBridge(cfg)._glossary_hint())

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "meetings"
            cfg.output_dir = str(out_dir)
            mom = {
                "title": "M2 Test Meeting",
                "summary": "Verified macOS build.",
                "assigned_to_me": [],
                "action_items": [],
                "decisions": [],
                "meta": {"date": "2026-12-30", "time": "10:15", "duration": "00:30"},
            }
            hp = render_meeting_html(mom=mom, entries=[], output_dir=out_dir, cfg=cfg)
            idx = update_archive_index(out_dir)
            self.assertTrue(hp.exists() and idx.exists())
            slug = list_meetings(out_dir)[0]["slug"]
            self.assertTrue(delete_meeting(out_dir, slug))

    def test_watcher_safe_off_macos(self) -> None:
        res = detect_teams_meeting_title()
        self.assertTrue(res is None or isinstance(res, str))


if __name__ == "__main__":
    unittest.main()

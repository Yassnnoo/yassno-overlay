import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import yassno_launcher as launcher
import yassno_overlay as overlay


class StabilityTests(unittest.TestCase):
    def test_scroll_tcl_decimal(self):
        view = Mock()
        launcher.HomeViewport.yview(view, "scroll", "-3.0", "units")
        view.yview_scroll.assert_called_once_with(-3, "units")

    def test_mixed_import(self):
        with patch.object(launcher, "import_ibt_file", side_effect=[ValueError("empty"), "ok.json"]):
            made, errors = launcher.import_sessions(["bad.ibt", "good.IBT"])
        self.assertEqual(made, ["ok.json"])
        self.assertIn("bad.ibt", errors[0])

    def test_finish_and_shutdown(self):
        for game in ("rf2", "lmu", "iracing"):
            for last in (90., 89.):
                with self.subTest(game=game, last=last), tempfile.TemporaryDirectory() as folder, \
                        patch.object(overlay, "STATS_DIR", folder), patch.object(overlay, "telemetry_enabled", return_value=False):
                    rec = overlay.SessionRecorder()
                    frame = overlay.make_demo_source(game)()
                    frame.update(track="Check", kind="RACE", game_phase=5)
                    me = next(c for c in frame["cars"] if c["player"])
                    me.update(laps=9, last=90., finish=0, garage=False, speed=40.)
                    rec.update(frame)
                    me.update(laps=10, last=last, finish=1)
                    rec.update(frame)
                    rec.update(frame)
                    rec.flush()
                    rec.flush()
                    data = json.loads(Path(rec.path).read_bytes())
                    self.assertEqual([lap["lap"] for lap in data["laps"]], [10])
                    self.assertEqual(data["laps"][0]["time"], last if last != 90 else None)
                    self.assertEqual(len(data["drivers"][str(me["key"])]["laps"]), 1)

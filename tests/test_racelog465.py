import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_overlay as overlay
import yassno_radio as radio


class RaceLogTests(unittest.TestCase):
    def test_sessions(self):
        for game in ("iracing", "rf2", "lmu"):
            with self.subTest(game=game), tempfile.TemporaryDirectory() as tmp:
                log = overlay.RaceLog(game, tmp)
                r = radio.TeamRadio()
                frame = overlay.make_demo_source(game)()
                try:
                    with patch.object(radio, "journal", log):
                        for pack in ("pro", "katya", "pizdabol"):
                            cfg = dict(radio.DEFAULTS, radio_enabled=True, radio_pack=pack, radio_cat_damage=False)
                            log.sample_at = 0
                            log.tick(frame, True, 0, r, cfg)
                            r.enqueue(["damage.spin"], cfg, 50)
                        r.contact.proposal = dict(reason="Шины", target=17, count=2)
                        for ok in (False, True):
                            log.sample_at = 0
                            log.tick(frame, ok, 0, r, cfg)
                        log.moved -= 10
                        log.sample_at = 0
                        log.tick(frame, True, 0, r, cfg)
                        log.forecast(dict(forecast=dict(tyres=[dict(wheel=2, pred=78, actual=74)],
                                                        fuel=dict(pred=1,actual=2), pits=[dict(pred=30,actual=28)])))
                finally:
                    log.close()
                text = Path(log.path).read_text("utf8")
                for expected in ("категория выключена","нет свежих данных","Шины","ЗЛ","-4.00","Финиш","Пит, с","CPU","katya","pro","pizdabol"):
                    self.assertIn(expected, text)
                self.assertNotIn("Ошибка диагностики", text)
                self.assertEqual(text.count("категория выключена"), 1)

    def test_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = overlay.RaceLog("rf2", tmp)
            log.close()
            for batch in range(5):
                for _ in range(400):
                    log.emit("x"*500)
                self.assertEqual(log.queue.qsize(), 256)
                log.write()
            files = list(Path(tmp).iterdir())
            self.assertEqual(len(files), 2)
            self.assertTrue(all(f.stat().st_size <= log.LIMIT for f in files))

    def test_unwritable(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp)/"bad"
            bad.touch()
            log = overlay.RaceLog("lmu", bad)
            log.close()
            self.assertFalse(log.worker.is_alive())
            self.assertGreater(log.lost, 0)

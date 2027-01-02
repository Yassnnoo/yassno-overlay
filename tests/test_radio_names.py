import unittest
from unittest.mock import Mock

import yassno_radio as radio


class DriverNames(unittest.TestCase):
    def setUp(self):
        self.team = radio.TeamRadio()
        self.team.player = Mock(busy=False)

    def send(self, key, now, **options):
        cfg = dict(radio.DEFAULTS, **options)
        self.team.pending = {key: now + 20}
        self.team.dispatch(cfg, now)
        self.assertNotIn("_address", cfg)
        return self.team.caption[2]

    def test_optional(self):
        for name in ("", "Unknown"):
            self.team.reset()
            self.send("practice.hello", 10, radio_driver_name=name)
            self.assertNotIn("_address", self.team.player.play.call_args.args[0])

    def test_address_spacing_and_urgent(self):
        opts = dict(radio_driver_name="Миха")
        self.assertTrue(self.send("practice.hello", 10, **opts).startswith("Миха, "))
        self.assertEqual(self.team.player.play.call_args.args[0]["_address"], "Миха")
        self.assertFalse(self.send("lap.personal_best", 80, **opts).startswith("Миха"))
        self.assertFalse(self.send("fuel.critical", 220, **opts).startswith("Миха"))
        self.assertTrue(self.send("race.finish", 280, **opts).startswith("Миха"))

    def test_text_only(self):
        self.assertTrue(self.send("qual.start", 12, radio_driver_name="Леха", radio_text=True).startswith("Леха, "))
        self.team.player.play.assert_not_called()

    def test_original_audio_preserved(self):
        raw = bytes(12000)
        self.assertIs(radio.audio.with_address(raw, radio.DEFAULTS, 24000, 1), raw)
        for pack in ("pizdabol", "katya", "pro"):
            for name in radio.DRIVER_NAMES:
                cfg = dict(radio_pack=pack, _address=name)
                pcm = radio.audio.with_address(raw, cfg, 24000, 1)
                self.assertGreater(len(pcm), len(raw)+12000)
                self.assertTrue(any(pcm))

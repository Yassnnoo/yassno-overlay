import unittest
from unittest.mock import patch
from types import SimpleNamespace
import yassno_ets2 as ets
import yassno_launcher as launcher
import yassno_settings as settings
import yassno_radio as radio


class DirectButtons(unittest.TestCase):
    def test_press_and_release(self):
        dev = 3120686958
        di = object.__new__(ets._DirectButtons)
        di.devices = {dev: object()}
        di.next_scan = float("inf")
        di.buf = bytearray(128)
        di.call = lambda *a: 0
        with patch.object(ets,"_direct",di), patch.object(ets.sys,"platform","win32"):
            for button in (0,31,32,63,127):
                di.buf[button] = 128
                pair = dev,button
                self.assertEqual(ets.joy_state([dev]),{pair})
                self.assertEqual(settings.standings_button({"stand_wheel":list(pair)}),pair)
                self.assertEqual(radio.button(f"{dev}:{button}"),pair)
                di.buf[button] = 0
                self.assertFalse(ets.joy_state([dev]))
        self.assertIsNone(radio.button(f"{dev}:128"))
        self.assertIsNone(radio.button("0:32"))
        self.assertEqual(radio.button("0:31"),(0,31))

    def test_capture_edge(self):
        pair = (3120686958,127)
        saved = []
        widget = SimpleNamespace(previous={pair},until=float("inf"),save=saved.append,
                                 watch=None,after=lambda *a: 42)
        with patch.object(ets,"joy_state",side_effect=[{pair},set(),{pair}]):
            for _ in range(3):
                launcher.StandingsWheel.watch(widget)
        self.assertEqual(saved,[pair])

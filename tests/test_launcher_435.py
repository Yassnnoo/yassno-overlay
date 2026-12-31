import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import yassno_launcher as l


class StartPage(unittest.TestCase):
    def test_schedule_preview_rollover(self):
        for game in ("lmu","iracing"):
            h = object.__new__(l.HomePage)
            h.app = NS(home_game=None)
            h._cover_game = game
            events = [dict(name="Daily",track="Track "+str(i),duration="20 min",
                           category="Sports Car",starts=[100+i*300]) for i in range(6)]
            h._schedule_states = {game:dict(cache=dict(updated=90,fetched=90,events=events),
                                      next=float("inf"),error=False,busy=False,queue=l.queue.Queue())}
            h._race_labels,h._race_signature,h._race_show_all = [],None,False
            h.draw_race_grid,h.next_race,h.race_source,h.race_more = Mock(),Mock(),Mock(),Mock()
            h.ir_category = NS(get=lambda:"Sports Car")
            with patch.object(l.time,"time",return_value=95):
                h.update_race_schedule()
                self.assertEqual(len(h._race_rows),4)
                self.assertIn("00:00:05",h.next_race.configure.call_args.kwargs["text"])
                h.toggle_race_schedule()
                self.assertEqual(len(h._race_rows),6)
            with patch.object(l.time,"time",return_value=101):
                h.update_race_schedule()
                self.assertIn("Track 1",h.next_race.configure.call_args.kwargs["text"])
            with patch.object(l.time,"time",return_value=1800):
                h.update_race_schedule()
                h.next_race.grid_remove.assert_called_once()

    def test_crew_switch_keeps_radio(self):
        a = object.__new__(l.App)
        a.view,a.selected,a.cfg = "lts","rf2",{}
        a.save_cfg,a.show_lts = Mock(),Mock()
        a.lts_page = NS(section="radio")
        for game in l.GAMES:
            a.pick_game(game)
            self.assertEqual(a.selected,game)
            a.show_lts.assert_called_with("radio")

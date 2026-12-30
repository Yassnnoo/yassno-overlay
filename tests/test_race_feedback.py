import unittest
from unittest.mock import patch
import yassno_debrief as db
import yassno_overlay as overlay
import yassno_radio as radio


def recording(t=90):
    return dict(laps=[dict(lap=i,time=t,fuel_used=2.) for i in range(2,9)])


class Feedback(unittest.TestCase):
    def test_pace(self):
        p=dict(pace=90,burn=2)
        self.assertEqual(db.live_comment(recording(92),p)[0],"fade")
        self.assertEqual(db.live_comment(recording(88),p)[0],"strong")
        d=recording()
        for row in d["laps"][-3:]:
            row["fuel_used"]=2.2
        self.assertEqual(db.live_comment(d,p)[0],"burn")
        for flag in ("pit","off","yellow","invalid","close"):
            d["laps"][-1][flag]=6
            self.assertIsNone(db.live_comment(d,p))
            del d["laps"][-1][flag]

    def test_end(self):
        d=recording()
        self.assertEqual(db.race_verdict(d)[0],"stable")
        self.assertEqual(db.race_verdict(d,92)[0],"improved")
        self.assertEqual(db.race_verdict(d,87)[0],"slower")
        self.assertEqual(db.race_verdict(dict(d,finish_fuel=8))[0],"reserve")
        self.assertEqual(db.race_verdict(dict(d,grid_position=1,finish_position=5))[0],"lost")
        d["laps"][1]["off"]=d["laps"][3]["off"]=True
        self.assertEqual(db.race_verdict(d)[0],"off")

    def test_race_radio(self):
        for game in ("rf2","lmu","iracing"):
            for pack in ("katya","pizdabol","pro"):
                r=radio.TeamRadio()
                cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_pack=pack)
                me=dict(key=1,laps=8,place=4,driver="Pilot",finish=0,speed=50)
                f=dict(game=game,kind="RACE",game_phase=5)
                r.recording=dict(recording(92),grid_position=8)
                r.pilot=dict(pace=90)
                with patch.object(r.player,"play") as play:
                    self.assertFalse(r.race_feedback(cfg,f,me,1,[]))
                    r.detector.quiet=True
                    for frame in (dict(f,kind="PRACTICE"),dict(f,rain=.1),dict(f,game_phase=6)):
                        self.assertFalse(r.race_feedback(cfg,frame,me,2,[]))
                    self.assertFalse(r.race_feedback(cfg,f,me,2,["pit.box"]))
                    self.assertTrue(r.race_feedback(cfg,f,me,3,[]))
                    self.assertEqual(r.caption[2],db.COMMENTS[pack]["fade"])
                    r.caption=None
                    self.assertFalse(r.race_feedback(cfg,f,me,4,[]))
                    me.update(finish=1)
                    r.recording.update(finish_position=4)
                    self.assertFalse(r.race_feedback(cfg,f,me,5,["race.finish","reactions.bye"]))
                    self.assertTrue(r.race_feedback(cfg,f,me,8,[]))
                    self.assertEqual(r.caption[2],db.COMMENTS[pack]["gain"])
                    self.assertEqual(play.call_args.kwargs["words"][-1],"racegain")
                    r.caption=None
                    self.assertFalse(r.race_feedback(cfg,f,me,15,[]))
                    self.assertEqual(play.call_count,2)

    def test_real_detector(self):
        for game in ("rf2","lmu","iracing"):
            r=radio.TeamRadio()
            frame=overlay.make_demo_source()()
            me=next(c for c in frame["cars"] if c.get("player"))
            me.update(place=6,finish=0,laps=8,garage=False,in_pits=False,pit_state=0,speed=52.)
            frame.update(game=game,kind="RACE",game_phase=5,cars=[me],yellow=0,elapsed=100,session_start=3)
            r.recording=recording()
            cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_text=True)
            with patch.object(r.player,"play") as play:
                for t in range(1,19):
                    if t==2:
                        me["finish"]=1
                        frame["game_phase"]=8
                    r.tick(cfg,frame,overlay.fuel_calc,t)
                self.assertEqual(r.recording.get("review_code"),"stable",game)
                play.assert_not_called()

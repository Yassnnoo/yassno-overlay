import unittest
from unittest.mock import Mock,patch
import yassno_intel as intel
import yassno_radio as radio


class RaceCraft(unittest.TestCase):
    def setUp(self):
        self.me=dict(driver="A",key=1,cls="GT",place=3,player=True,speed=50,laps=8,last=90.,gap_leader=2.,lap_dist=3900)
        self.rival=dict(driver="B",key=2,cls="GT",place=2,laps=8,last=90.1,gap_leader=1.2,lap_dist=3936)
        self.third=dict(driver="C",key=3,cls="GT",place=1,laps=8,last=92,gap_leader=.7,lap_dist=3960)
        self.frame=dict(game="rf2",game_phase=5,inputs=dict(steer=0),track_len=4000,kind="RACE",
                        max_laps=30,cars=[self.me,self.rival])
        self.h={}
        for c in (self.me,self.rival,self.third):
            t=c["last"]
            h=intel.History(8,0,t,c["driver"])
            h.samples.extend([t]*4)
            self.h[c["key"]]=h

    def call(self,fuel=None,plan=None):
        return radio.battle_advice(self.frame,self.me,self.h,fuel or {},plan or {})

    def test_decisions(self):
        self.assertEqual(self.call()[0],"evenpace")
        self.h[2].samples.extend([91]*5)
        self.assertEqual(self.call()[0],"attack")
        self.frame["cars"].append(self.third)
        self.assertEqual(self.call()[0],"packwait")
        self.me.update(lap_dist=3936)
        self.rival.update(lap_dist=3972)
        self.third.update(lap_dist=8,laps=7,cls="LMP",place=18)
        self.assertEqual(self.call()[0],"packwait")
        self.third.update(in_pits=True)
        self.assertEqual(self.call()[0],"attack")
        self.third.update(in_pits=False,lap_dist=3990,place=2)
        self.rival.update(place=1)
        self.assertEqual(self.call()[0],"packwait")
        self.frame["max_laps"]=11
        self.assertEqual(self.call(dict(avg=2,left=2,fuel=12))[0],"packwait")
        self.assertIsNone(self.call(plan=dict(stops=[[9,0]])))
        self.frame["safety_flag"]=True
        self.assertIsNone(self.call())

    def test_rear_first(self):
        self.frame["cars"].append(self.third)
        rear=dict(driver="D",key=4,cls="GT",place=4,laps=8,last=89,gap_leader=3,lap_dist=3856)
        self.frame["cars"].append(rear)
        self.h[4]=intel.History(8,0,89,"D")
        self.h[4].samples.extend([89]*4)
        self.assertEqual(self.call()[0],"defend")

    def test_tyre_service(self):
        for game in ("lmu","rf2","iracing"):
            for after in ([1]*4,[1,1,.8,.8],[.8]*4,None):
                race=intel.RaceIntel()
                f=dict(self.frame,game=game,cars=[self.rival])
                for i in range(10):
                    self.rival.update(laps=i,pitstops=0,tyre_wear=[1-i*.025]*4,in_pits=False)
                    race.update(dict(f,elapsed=i*90),{})
                h=race.history[2]
                self.assertEqual(h.tyre_age(),None if game=="iracing" else 9)
                self.rival.update(in_pits=True,pitstops=1)
                race.update(dict(f,elapsed=820),{})
                self.rival.update(in_pits=False,tyre_wear=after)
                race.update(dict(f,elapsed=831),{})
                self.assertEqual(h.tyre_age(),0 if game!="iracing" and after==[1]*4 else None)

    def test_borderline(self):
        self.h[2].samples.extend([90.3]*5)
        self.assertEqual(self.call()[0],"attack")
        self.h[1].tyre_lap=0
        self.h[2].tyre_lap=5
        self.assertIsNone(self.call())
        self.h[1].tyre_lap=5
        self.h[2].tyre_lap=0
        self.h[2].samples.extend([90.22]*5)
        self.assertEqual(self.call()[0],"attack")

    def test_radio(self):
        for game in ("lmu","rf2","iracing"):
            for key in ("packwait","evenpace"):
                for pack in radio.TRAFFIC_LINES:
                    self.setUp()
                    self.frame["game"]=game
                    if key=="packwait":
                        self.frame["cars"].append(self.third)
                    r=radio.TeamRadio()
                    r.race_intel=intel.RaceIntel()
                    r.race_intel.session=intel.session_key(self.frame)
                    r.race_intel.history=self.h
                    r.player=Mock(busy=False)
                    cfg=dict(radio.DEFAULTS,radio_pack=pack)
                    with patch("pathlib.Path.is_file",return_value=True):
                        for i in range(5):
                            self.assertFalse(r.battle(cfg,self.frame,self.me,{}, {},10+i*.5,[]))
                        self.assertTrue(r.battle(cfg,self.frame,self.me,{}, {},12.5,[]))
                        self.assertEqual(r.current,"rivals."+key)
                        self.assertEqual(r.traffic_card[0],r.caption)
                        r.player.play.assert_called_once()
                        self.assertFalse(r.battle(cfg,self.frame,self.me,{}, {},13,[]))

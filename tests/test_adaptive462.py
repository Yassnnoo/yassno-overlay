import unittest
from unittest.mock import Mock,patch
import yassno_radio as radio
import yassno_intel as intel


class AdaptiveRadio(unittest.TestCase):
    def setUp(self):
        self.r=radio.TeamRadio()
        self.r.player=Mock(busy=False,last=None)
        self.cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_mode=4,radio_text=True)
        self.me=dict(driver="A",key=1,cls="GT",place=3,player=True,speed=50,laps=8,last=90.,gap_leader=2.,lap_dist=3980)
        self.other=dict(driver="B",key=2,cls="GT",place=2,laps=9,last=91,gap_leader=1.2,lap_dist=16)
        self.f=dict(game="rf2",game_phase=5,inputs=dict(steer=0),track_len=4000,kind="RACE",max_laps=30,cars=[self.me])

    def send(self,t,events):
        self.r.timing.update(self.f,self.me,t)
        self.r.enqueue(events,self.cfg,t)
        self.r.dispatch(self.cfg,t)

    def test_wait_and_caption(self):
        self.f["inputs"]["brk"]=.7
        self.r.detector.captions["lap.personal_best"]="1:30.000"
        self.send(10,["lap.personal_best"])
        self.assertIsNone(self.r.current)
        self.r.detector.captions.clear()
        self.f["inputs"]["brk"]=0
        self.send(10.3,[])
        self.assertIsNone(self.r.current)
        self.send(11,[])
        self.assertEqual(self.r.caption[2],"1:30.000")
        self.r.gate=0
        self.send(13,["lap.sector"])
        self.assertFalse(self.r.pending)
        self.assertEqual(self.r.current,"lap.personal_best")

    def test_expiry(self):
        for changed in ("lap","time","car"):
            self.setUp()
            self.f["inputs"]["steer"]=.3
            self.f["cars"].append(self.other)
            self.send(2,["rivals.catching" if changed=="car" else "lap.personal_best"])
            self.assertTrue(self.r.pending)
            if changed=="lap":
                self.me["laps"]+=1
            if changed=="car":
                self.other["key"]=4
            self.f["inputs"]["steer"]=0
            self.send(20 if changed=="time" else 4,[])
            self.assertFalse(self.r.pending)
            self.assertIsNone(self.r.current)

    def test_urgent(self):
        self.f["inputs"]["brk"]=.6
        self.send(10,["race.half","fuel.critical"])
        self.assertEqual(self.r.current,"fuel.critical")
        self.assertIn("race.half",self.r.pending)

    def test_traffic(self):
        self.f["cars"].append(self.other)
        self.send(1,["race.half"])
        self.assertTrue(self.r.timing.fight)
        self.assertIsNone(self.r.current)
        self.other["in_pits"]=True
        self.send(2,[])
        self.assertIsNone(self.r.current)
        self.send(3,[])
        self.assertEqual(self.r.current,"race.half")

    def test_memory(self):
        self.f["cars"].append(self.other)
        self.r.timing.update(self.f,self.me,1)
        self.r.timing.remember("rivals.catching",1)
        self.assertTrue(self.r.timing.duplicate("rivals.rematch",2))
        self.assertFalse(self.r.timing.duplicate("rivals.closing",2))
        self.other["key"]=18
        self.r.timing.update(self.f,self.me,3)
        self.assertFalse(self.r.timing.duplicate("rivals.rematch",3))
        self.r.reset()
        self.assertFalse(self.r.timing.recent)

    def test_short(self):
        for g in ("lmu","rf2","iracing"):
            for k in radio.SHORT_CALLS:
                for i,code in enumerate(("attack","defend","packwait","evenpace")):
                    self.setUp()
                    self.cfg.update(radio_pack=k,radio_text=False)
                    self.f.update(game=g,cars=[self.me,self.other])
                    self.r.race_intel=intel.RaceIntel()
                    self.r.race_intel.session=intel.session_key(self.f)
                    for c in self.f["cars"]:
                        self.r.race_intel.history[c["key"]]=intel.History(c["laps"],0,c["last"],c["driver"])
                    with patch.object(radio,"battle_advice",return_value=(code,2,"test")),patch("pathlib.Path.is_file",return_value=True):
                        for n in range(6):
                            t=1+n*.5
                            self.r.timing.update(self.f,self.me,t)
                            self.r.battle(self.cfg,self.f,self.me,{}, {},t,[])
                    self.assertEqual(self.r.current,"rivals."+radio.SHORT_KEYS[i])
                    self.assertEqual(self.r.caption[2],radio.SHORT_CALLS[k][i])
                    self.r.player.play.assert_called_once()

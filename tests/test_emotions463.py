import unittest
from unittest.mock import Mock,patch
import yassno_radio as radio
import yassno_intel as intel
from yassno_radio_events import RaceStory,STORY_EVENTS,CREW_STYLE


class Emotions(unittest.TestCase):
    def setUp(self):
        self.me=dict(driver="A",key=1,cls="GT",place=2,player=True,speed=50,laps=8,last=90.,gap_leader=1.5)
        self.other=dict(driver="B",key=2,cls="GT",place=1,laps=8,last=91,gap_leader=0.)
        self.frame=dict(game="rf2",game_phase=5,inputs=dict(steer=0),track_len=4000,kind="RACE",max_laps=11,cars=[self.me,self.other])
        self.story=RaceStory()
        self.t=0

    def swap(self):
        for k in ("place","gap_leader"):
            self.me[k],self.other[k]=self.other[k],self.me[k]

    def advance(self,n,pack="pro"):
        out=[]
        for _ in range(n):
            key=self.story.update(self.frame,self.me,pack,self.t)
            if key:
                out.append(key)
            self.t+=1
        return out

    def test_chase(self):
        for pack,(wait,_,late) in CREW_STYLE.items():
            self.setUp()
            self.frame["max_laps"]=8+late
            self.assertFalse(self.advance(int(wait+1),pack))
            self.assertEqual(self.advance(1,pack),["race.winbattle"])
            self.story.spoken("race.winbattle",pack,self.t)
            self.assertFalse(self.advance(40,pack))

    def test_gates(self):
        for fields in [dict(safety_flag=True),dict(yellow=1),dict(kind="PRACTICE"),
                       dict(kind="QUALIFYING"),dict(max_laps=40),dict(teammate_driving=True)]:
            self.setUp()
            self.frame.update(fields)
            self.assertFalse(self.advance(15))
        for fields in [dict(in_pits=True),dict(missing_position=True),dict(pitstops=1),dict(cls="LMP"),dict(driver="Changed")]:
            self.setUp()
            self.advance(2)
            self.other.update(fields)
            self.swap()
            self.assertFalse(self.advance(4))

    def test_retake(self):
        self.swap()
        self.advance(2)
        self.swap()
        self.assertFalse(self.advance(2))
        self.assertEqual(self.advance(1),["rivals.leadlost"])
        self.story.spoken("rivals.leadlost","pro",self.t)
        self.advance(11)
        self.swap()
        self.assertEqual(self.advance(3),["rivals.retake"])

    def test_swap_noise(self):
        self.advance(2)
        self.swap()
        self.assertFalse(self.advance(2))
        self.swap()
        self.assertFalse(self.advance(3))

    def test_midfield(self):
        self.frame["cars"].append(dict(key=3,driver="C",cls="GT",place=1,gap_leader=0,laps=8))
        self.me.update(place=2,gap_leader=12.)
        self.other.update(place=3,gap_leader=13.)
        self.advance(2)
        self.swap()
        self.assertEqual(self.advance(3),["rivals.setback"])
        self.advance(181)
        self.swap()
        self.assertEqual(self.advance(3),["rivals.pass"])

    def test_radio(self):
        for game in ("rf2","iracing","lmu"):
            for pack in CREW_STYLE:
                for i,key in enumerate(STORY_EVENTS):
                    self.setUp()
                    self.frame.update(game=game)
                    cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_pack=pack)
                    r=radio.TeamRadio()
                    r.player=Mock(busy=False,last=None)
                    r.session=intel.session_key(self.frame)+(1,"A")
                    r.plan.refresh=Mock()
                    with patch("pathlib.Path.is_file",return_value=True):
                        r.detector.captions={}
                        r.enqueue([key],cfg,20)
                        r.dispatch(cfg,20)
                        self.assertEqual(r.caption[2],radio.STORY_LINES[pack][i])
                        r.player.play.assert_called_once()

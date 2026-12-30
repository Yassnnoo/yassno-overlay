import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import yassno_intel as intel
import yassno_radio as radio


class Battle(unittest.TestCase):
    def setUp(self):
        self.me = dict(key=1,driver="A",laps=6,place=2,player=True,speed=50,gap_leader=2)
        self.car = dict(key=2,driver="B",laps=6,place=1,gap_leader=0)
        self.frame = dict(game="rf2",kind="RACE",game_phase=5,inputs=dict(steer=0),
                          max_laps=20,cars=[self.me,self.car])
        self.history = {}
        for car,t in [(self.me,90),(self.car,90.7)]:
            h = intel.History(6,0,t,car["driver"])
            h.samples.extend([t]*3)
            self.history[car["key"]] = h

    def advice(self,fuel=None,plan=None):
        return radio.battle_advice(self.frame,self.me,self.history,fuel or {},plan or {})

    def test_six_situations(self):
        self.assertEqual(self.advice()[0],"attack")
        self.car["gap_leader"]=1
        self.assertEqual(self.advice(plan=dict(stops=[[8,0]]))[0],"save")
        self.car.update(place=3,gap_leader=3)
        self.history[2].samples.extend([89]*4)
        self.assertEqual(self.advice()[0],"defend")
        self.frame["cars"]=[self.me]
        self.assertEqual(self.advice(dict(left=2,avg=2,fuel=6))[0],"push")
        self.assertIsNone(self.advice(dict(left=2,avg=2,fuel=4)))
        self.assertIsNone(self.advice(dict(left=2,avg=2,fuel=7,ve=dict(laps=1))))
        cut = dict(gain=2,cut="Андеркат P1")
        self.assertEqual(radio.pit_call(cut,7,self.me,{}),"battlecut")
        self.assertIsNone(radio.pit_call(cut,8,self.me,{}))
        traffic = dict(previous=7,gain=2,reason="Обход трафика P3")
        self.assertEqual(radio.pit_call(traffic,8,self.me,dict(fuel=6,avg=2)),"battletraffic")
        self.assertIsNone(radio.pit_call(traffic,8,self.me,dict(fuel=3,avg=2)))

    def test_guards(self):
        for obj,key,value in [(self.car,"cls","GT"),(self.car,"in_pits",True),(self.car,"driver","X"),
                              (self.frame,"kind","TEST"),(self.frame,"rain",.1),
                              (self.me,"off_track",True),(self.me,"finish",1)]:
            old=obj.get(key)
            obj[key]=value
            self.assertIsNone(self.advice(),key)
            obj[key]=old
        self.history[1].samples.pop()
        self.assertIsNone(self.advice())

    def test_radio(self):
        for game in ("rf2","lmu","iracing"):
            self.frame["game"]=game
            for pack in radio.BATTLE_LINES:
                r=radio.TeamRadio()
                r.race_intel=Mock(history=self.history,session=intel.session_key(self.frame))
                r.player=Mock(busy=False)
                cfg=dict(radio.DEFAULTS,radio_pack=pack)
                for t in (10,10.5,11,11.5):
                    r.battle(cfg,self.frame,self.me,{}, {},t,[])
                r.player.play.assert_called_once()
                self.assertEqual(r.player.play.call_args.kwargs["words"],("battleattack",))
                r.caption=None
                self.assertFalse(r.battle(cfg,self.frame,self.me,{}, {},300,[]))

    def test_recordings(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(1,31):
                words=("front",*radio.spoken_count(n,seconds=True))
                self.assertEqual(radio.recorded_answer(Path(tmp),words),words)
                (Path(tmp)/f"gap{n}s.mp3").touch()
                self.assertEqual(radio.recorded_answer(Path(tmp),words),("front",f"gap{n}s"))

    def test_numeric_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            words=("tank","30","2","liters2","|","pace1","30","7")
            self.assertEqual(radio.recorded_answer(Path(tmp),words),words)
            for n in (32,37):
                (Path(tmp)/f"{n}.mp3").touch()
            self.assertEqual(radio.recorded_answer(Path(tmp),words),("tank","32","liters2","|","pace1","37"))
            (Path(tmp)/"litreLabel.mp3").touch()
            self.assertEqual(radio.recorded_answer(Path(tmp),words),("litreLabel","32","|","pace1","37"))

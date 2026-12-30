import unittest
from types import SimpleNamespace
import yassno_radio as r


class SpokenTelemetry(unittest.TestCase):
    def setUp(self):
        self.me=dict(place=2,laps=4,last=90,lap_dist=1200,player=True)
        self.other=dict(place=1,laps=4,lap_dist=1300)
        self.frame=dict(cars=[self.me,self.other],track_len=4000)
        self.q=SimpleNamespace(mode="answer",index=3,plan={},fuel={})

    def say(self):
        return r.spoken_answer(self.q,self.frame,self.me)

    def test_rounding(self):
        for v,words in ((.1,"under"),(1,"one sec1"),(2.7,"3 sec2"),(11,"11 sec5"),
                        (21,"20 one sec1"),(22,"20 two sec2"),(27.3,"20 7 sec5"),
                        (27.5,"20 8 sec5"),(114,"100 14 sec5"),(400,"400 sec5")):
            self.assertEqual(r.spoken_count(v,seconds=True),words.split())
        for v in (None,float("nan"),1000,-1):
            self.assertFalse(r.spoken_count(v))

    def test_gaps(self):
        for game in ("rf2","lmu","iracing"):
            self.frame.update(game=game)
            self.other.update(lap_dist=1320,place=1)
            self.q.index=3
            self.assertEqual(self.say()[1:],("3","sec2"))
            self.other.update(lap_dist=1180,place=3)
            self.q.index=4
            self.assertEqual(self.say(),("rearClose",))
        self.other.update(missing_position=True)
        self.assertEqual(self.say(),("none",))

    def test_fuel(self):
        self.q.index=1
        self.q.fuel=dict(fuel=32,avg=3)
        self.assertEqual(self.say(),("tank","30","2","liters2","|","fuel","10","laps5"))
        self.q.index=0
        self.q.plan={"stops":[[10,20]]}
        self.q.fuel["add_litres"]=20.1
        self.assertEqual(self.say(),("box","5","laps5","|","fill","20","1","liter"))

    def test_remaining_topics(self):
        self.q.index=2
        self.me.update(tyre_wear=[.81,.85,.9,.95])
        self.assertEqual(self.say(),("wear","80","1","percent"))
        self.q.index=5
        self.frame.update(track_temp=21.5,rain=.3)
        self.assertIn("rain",self.say())
        self.q.mode="brief"
        self.assertIn("2",self.say())
        self.q.mode="offer"
        self.q.offered=(None,24,1.8)
        self.q.details={"gain":1.8}
        self.assertEqual(self.say()[1:],("20","4","|","gain","2"))

    def test_inputs(self):
        self.assertFalse(r.clear_to_speak({"inputs":{"brk":.7}}))
        self.assertFalse(r.clear_to_speak({"inputs":{"steer":-.42}}))
        self.assertTrue(r.clear_to_speak({}))

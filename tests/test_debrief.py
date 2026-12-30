import unittest
import yassno_debrief as db


class RaceReport(unittest.TestCase):
    def test_across_sims(self):
        for game in ("iracing","rf2","lmu"):
            with self.subTest(game=game):
                laps = [dict(lap=i,time=91 if i<7 else 90,observed=88,
                             fuel_left=7,fuel_used=2,tyres=[.7]*4) for i in range(1,13)]
                laps[0]["pit"]=True
                laps[5].update(pit=True,time=110,entry=True,stopped=6,lane=27)
                laps[6].update(pit=True,time=95)
                laps[9].update(close=10,time=91)
                data=dict(game=game,kind="RACE",laps=laps,drivers={"1":{"laps":[[i,92,0,0,0,0] for i in range(1,13)]}},
                          results=[dict(key=0,player=True,pos=2),dict(key=1,pos=1,driver="A")])
                sections=dict(db.report(data))
                self.assertEqual(len([s for s,v in sections["Стратегия и темп"] if s.startswith("Пит")]),1)
                self.assertIn("6.0 с",str(sections["Стратегия и темп"]))
                self.assertIn("-1.00 с",str(sections["Сдвиг пит-стопа"]))
                self.assertIn("+1.0 с",str(sections["Трафик"]))
                self.assertIn("P1",str(sections["Борьба за позицию"]))
                self.assertEqual("70%" in str(sections),game!="iracing")

    def test_missing_data(self):
        self.assertTrue(db.report(dict(laps=[])))
        report=str(db.report(dict(laps=[dict(lap=1,pit=True,time=None)])))
        self.assertNotIn("Пит · круг",report)
        self.assertNotIn("0.0 с",report)

    def test_garage_and_pit(self):
        me=dict(in_pits=True,speed=0,place=2)
        data,cur={},{}
        prev=None
        for t,pit,speed in [(0,True,0),(1,False,20),(2,False,20)]:
            me.update(in_pits=pit,speed=speed,gap_next=.6)
            prev=db.sample(dict(elapsed=t,yellow=-1),me,data,cur,prev)
        self.assertNotIn("yellow",cur)
        self.assertNotIn("entry",cur)
        self.assertEqual(cur["close"],1)
        for t in (3,4,5,50):
            me.update(in_pits=True,speed=0)
            prev=db.sample(dict(elapsed=t),me,data,cur,prev)
        self.assertTrue(cur["entry"])
        self.assertEqual(cur["stopped"],2)

import unittest
from collections import deque
import yassno_intel as intel


class RivalTests(unittest.TestCase):
    def setup_race(self,game):
        self.engine=intel.RaceIntel()
        self.me=dict(player=True,key=1,driver="Me",laps=0,place=2,lap_dist=2000,last=0,pitstops=0)
        self.front=dict(self.me,player=False,key=2,driver="Leader",place=1,lap_dist=2100)
        self.back=dict(self.me,player=False,key=3,driver="Chaser",place=3,lap_dist=1900)
        self.f=dict(game=game,kind="RACE",max_laps=40,track_len=4000,track="Ring",
                    session_start=1,cars=[self.me,self.front,self.back],elapsed=1)
        self.step()

    def step(self):
        self.f["elapsed"]+=2
        self.engine.update(self.f,{})

    def advance(self,n):
        for _ in range(n):
            for car,t in zip(self.f["cars"],(100,101,99)):
                car["laps"]+=1
                car["last"]=t+car["laps"]*.001
            self.step()
            self.step()

    def rows(self,c,plan=None):
        return dict(self.engine.rival_rows(self.f,self.me,c,plan))

    def test_games(self):
        for game in ("rf2","lmu","iracing"):
            self.setup_race(game)
            self.advance(6)
            self.assertEqual(self.rows(self.front)["Догоним"],"≈ 2.5 кр.")
            self.assertEqual(self.rows(self.back)["Нас догонят"],"≈ 2.5 кр.")
            self.assertNotIn("Догоним",self.rows(self.front,dict(stops=[[7,25]])))
            self.f["max_laps"]=8
            self.assertNotIn("Нас догонят",self.rows(self.back))
            self.f["safety_flag"]=True
            self.assertNotIn("Наш темп",self.rows(self.front))

    def test_stops(self):
        for game in ("rf2","lmu","iracing"):
            self.setup_race(game)
            self.advance(9)
            for i in (1,2):
                self.front["in_pits"]=True
                self.step()
                self.advance(1)
                self.front["pitstops"]=i
                self.step()
                self.front["in_pits"]=False
                self.step()
                self.assertNotIn("Наш темп",self.rows(self.front))
                self.advance(9 if i==1 else 4)
            h=self.engine.history[2]
            self.assertEqual(list(h.stints),[10,10])
            self.assertEqual(h.pit_window(40),(29,31))
            self.assertIsNone(h.pit_window(30))
            self.assertEqual(self.rows(self.front)["Окно пита"],"≈ 29–31 кр.")
            self.assertEqual(intel.pit_context(self.f,self.me,self.engine.history).windows[1],(29,31))
            self.front["driver"]="New"
            self.step()
            self.assertFalse(self.engine.history[2].stints)

    def test_late_join_and_reset(self):
        self.setup_race("iracing")
        self.front.update(laps=12,pitstops=1)
        self.f["session_start"]=2
        self.step()
        self.front.update(laps=15,pitstops=2)
        self.step()
        self.assertFalse(self.engine.history[2].stints)
        self.front.update(laps=25,pitstops=3)
        self.step()
        self.assertEqual(self.engine.history[2].pit_window(40),(33,37))
        self.f["session_start"]=3
        self.step()
        self.assertFalse(self.engine.history[2].stints)

    def test_inconsistent_or_short_stints(self):
        h=intel.History(25,2,100,"A",stint_start=25,stints=deque([8,17]))
        self.assertIsNone(h.pit_window(60))
        h.stints.append(2)
        self.assertIsNone(h.pit_window(60))

    def test_ignore_dirty_and_missing(self):
        self.setup_race("lmu")
        self.front["lap_invalid"]=True
        self.advance(6)
        self.assertNotIn("Наш темп",self.rows(self.front))
        self.front["lap_invalid"]=False
        self.advance(5)
        self.front["missing_position"]=True
        self.assertNotIn("Догоним",self.rows(self.front))
        self.front["in_pits"]=True
        self.assertEqual(self.rows(self.front)["Статус"],"В боксах")

    def test_cut_uncertainty(self):
        options=[intel.PitOption(10,110,20,split={10:110}),intel.PitOption(9,107,20,split={10:107})]
        ctx=intel.PitContext(pace=45,cars=((1,1,45,True),))
        self.assertIn("cut",intel.compare_stops(options,10,8,ctx))
        ctx.windows[1]=(9,11)
        self.assertNotIn("cut",intel.compare_stops(options,10,8,ctx))

    def test_timed_race(self):
        self.setup_race("lmu")
        self.advance(6)
        self.f.update(max_laps=0,end_et=self.f["elapsed"]+120)
        self.assertNotIn("Догоним",self.rows(self.front))
        self.f.update(end_et=self.f["elapsed"]+600)
        self.assertIn("Догоним",self.rows(self.front))

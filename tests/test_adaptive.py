import unittest
from collections import deque
from dataclasses import asdict
import yassno_intel as intel
import yassno_strategy as sim
from yassno_overlay import EngineerWindow
from yassno_radio import Contact


class AdaptiveStops(unittest.TestCase):
    def setUp(self):
        self.me=dict(player=True,key=1,cls="GT",place=2,laps=8,lap_dist=0)
        self.rival=dict(key=2,cls="GT",place=3,laps=7,lap_dist=4000*(1-31/90),pitstops=1)
        self.frame=dict(kind="RACE",max_laps=20,track_len=4000,cars=[self.me,self.rival])
        self.own=intel.History(8,0,90,"",dirty=False,samples=deque([90]*4))
        self.other=intel.History(7,1,88,"",tracking=True,stint_start=4,dirty=False,recent=deque([88,88.1]))
        self.fuel=dict(left=12,avg=2,fuel=9,cap=40,n=4)

    def context(self):
        return intel.pit_context(self.frame,self.me,{1:self.own,2:self.other},25)

    def plan(self):
        plan=intel.auto_plan(self.frame,self.me,self.fuel,None)
        return intel.refine_auto(plan,None,self.frame,self.me,self.context())

    def test_defence(self):
        for game in ("iracing","rf2","lmu"):
            self.frame["game"]=game
            plan=self.plan()
            self.assertEqual((plan["previous"],plan["target"],plan["cover"]),(12,10,3))
            self.assertGreater(plan["margin"],1)
            self.assertLess(plan["baseline"],-1)
            self.assertFalse(plan["gain"])
            self.assertIn("P3",str(EngineerWindow.tactic_rows(plan)))
            q=Contact()
            q.consider_auto(plan,0,True,True)
            self.assertFalse(q.auto)
            q.consider_auto(dict(plan,opponent=4),1,True,True)
            self.assertFalse(q.mode)

    def test_manual(self):
        race=sim.Race(20,2,40,1,25)
        tyre=sim.Compound("Soft",90,(2,)*4,0)
        plan=dict(stops=[[12,25]],changes=["Soft"],race=asdict(race),
                  compounds=[asdict(tyre)]*2,reserve=1)
        advice={}
        intel.live_values(self.frame,self.me,self.fuel,None,plan,None,advice,self.context())
        self.assertEqual(advice["cover"],3)
        self.assertEqual(plan["stops"],[[12,25]])

    def test_guards(self):
        for obj,key,value in [(self.frame,"yellow",1),(self.frame,"kind","TEST"),
                              (self.frame,"safety_flag",True),(self.rival,"in_pits",True),
                              (self.rival,"cls","Other"),(self.rival,"missing_position",True),
                              (self.rival,"pitstops",0),(self.rival,"lap_dist",3900)]:
            old=obj.get(key)
            obj[key]=value
            self.assertNotIn("cover",self.plan() or {})
            if old is None:
                obj.pop(key)
            else:
                obj[key]=old
        self.other.recent=deque([87,90])
        self.assertNotIn("cover",self.plan())
        self.other.recent=deque([87])
        self.assertNotIn("cover",self.plan())

    def test_window(self):
        ctx=intel.PitContext(loss=25,pace=90,cars=((3,-19,92,True),))
        cost,_=ctx.traffic(2,25,90)
        ctx.pit_offsets[3]=(1,2)
        reduced,_=ctx.traffic(2,25,90)
        self.assertTrue(0<reduced<cost)

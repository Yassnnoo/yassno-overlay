import unittest
from dataclasses import asdict,replace
from collections import deque
import yassno_intel as intel
import yassno_strategy as sim
from yassno_radio import Contact


class Tactics(unittest.TestCase):
    def setUp(self):
        self.me = dict(key=1,place=2,player=True,laps=8,lap_dist=0,cls="GT")
        self.frame = dict(kind="RACE",track_len=4000,cars=[self.me],max_laps=20)
        self.fuel = dict(left=12,avg=2,fuel=16,cap=40,n=4)
        self.race = sim.Race(20,2,40,1,25)
        self.c = sim.Compound("Soft",90,(2,)*4,0)

    def simulate(self,ctx):
        plan = dict(stops=[[10,25]],changes=["Soft"],race=asdict(self.race),
                    compounds=[asdict(self.c)]*2,reserve=1)
        advice = {}
        values = intel.live_values(self.frame,self.me,self.fuel,None,plan,None,advice,ctx)
        self.assertEqual(values["pit"],"через 1 кр.")
        self.assertEqual(values["stops"],"1")
        return advice,values

    def test_three_games(self):
        for game in ("rf2","lmu","iracing"):
            for pace,opponent,expected,lap in ((92,91.8,"Андеркат P1",9),(88,88.5,"Оверкат P1",12)):
                rival = dict(key=2,laps=8,lap_dist=45,place=1,cls="GT")
                frame = dict(self.frame,game=game,safety_flag=False,cars=[rival,self.me])
                history = {i:intel.History(8,0,t,"",samples=deque([t]*4))
                           for i,t in ((1,pace),(2,opponent))}
                ctx = intel.pit_context(frame,self.me,history)
                self.frame = frame
                advice,_ = self.simulate(ctx)
                self.assertEqual(advice["stop"],lap)
                self.assertEqual(advice["cut"],expected)
                self.assertEqual(advice["rival_lap"],10)
                frame["safety_flag"]=True
                self.assertFalse(self.simulate(intel.pit_context(frame,self.me,history))[0])

    def test_costs(self):
        self.race=replace(self.race,pit=18,rate=2,tyre_time=7)
        for mode,expected in (("fixed",18),("parallel",25),("serial",29.5)):
            self.race=replace(self.race,service=mode)
            _,values=self.simulate(intel.PitContext(pace=90))
            self.assertEqual(values["loss"],f"{expected:.1f} с")
        self.assertEqual(self.simulate(intel.PitContext(loss=35))[1]["loss"],"35.0 с")

    def test_small_gain_and_noise(self):
        for ctx in (intel.PitContext(pace=90.5),intel.PitContext(pace=92,scatter=2)):
            self.assertFalse(self.simulate(ctx)[0])
        q=Contact()
        self.assertFalse(q.stable_change(10,0))
        self.assertFalse(q.stable_change(11,2))
        self.assertTrue(q.stable_change(11,4))

    def test_traffic_and_auto(self):
        self.fuel.update(fuel=9,left=12)
        plan=intel.auto_plan(self.frame,self.me,self.fuel,None)
        self.assertEqual(plan["target"],12)
        ctx=intel.PitContext(loss=25,pace=90,cars=((5,-16.5,92,True),))
        result=intel.refine_auto(plan,None,self.frame,self.me,ctx)
        self.assertEqual(result["target"],10)
        self.assertIn("P5",result["reason"])
        self.assertGreaterEqual(result["gain"],1.5)
        self.assertEqual(result["stops"],[[10,25]])

    def test_no_loss_no_traffic(self):
        ctx=intel.PitContext(pace=90,cars=((5,-16.5,92,True),))
        self.assertEqual(ctx.traffic(4,None,90),(0.,None))

    def test_stint_limit(self):
        self.race=replace(self.race,max_stint=10)
        self.assertFalse(self.simulate(intel.PitContext(pace=88))[0])

    def test_measured_stop(self):
        from yassno_radio_events import PitComparison
        tracker=PitComparison()
        tracker.trace.extend([(5,3500),(9,100),(99.8,3490)])
        me=dict(in_pits=True,speed=0,lap_dist=3500)
        for i in range(60):
            tracker.update(dict(self.frame,elapsed=100+i*.5),me,{}, {})
        me.update(in_pits=False,lap_dist=100,speed=40)
        tracker.update(dict(self.frame,elapsed=130),me,{}, {})
        self.assertEqual(tracker.observed_loss,26)
        ctx=intel.pit_context(self.frame,self.me,{},override=24,observed=26)
        self.assertEqual(ctx.loss,24)

    def test_later_call(self):
        from yassno_overlay import EngineerWindow
        q=Contact()
        q.poll(0,False)
        q.offered=((1,0,10),12,4)
        q.details=dict(loss=22,gain=4,reason="Темп до пита")
        q.show("offer",0,9,"status")
        q.poll(1,True)
        q.poll(2.3,True)
        self.assertEqual(q.apply(dict(stops=[[10,25]]),self.me)["stops"],[[12,22]])
        self.assertIn(("Потеря на пите","≈ 22.0 с"),EngineerWindow.tactic_rows(q.details))

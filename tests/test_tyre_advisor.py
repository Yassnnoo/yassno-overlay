import tempfile
import unittest
from types import SimpleNamespace
from yassno_strategy import TyreAdvisor
from yassno_overlay import EngineerWindow, WearTracker
from yassno_radio_events import EVENTS


class AdviceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = TyreAdvisor(tmp.name)
        self.car = dict(key=1,model="GT",laps=3,lap_dist=0,player=True,last=90)
        self.f = dict(game="rf2",kind="RACE",max_laps=8,track_len=4000,cars=[self.car])

    def sample(self,pct=90,rates=(1,)*4,n=4,changed=(),**kwargs):
        self.car.update(kwargs)
        raw = [pct]*4 if isinstance(pct,int) else pct
        self.car["tyre_wear"] = [x/100 for x in raw]
        estimate = dict(pct=raw,rates=rates,count=n)
        return self.a.update(self.f,self.car,rates,n,estimate,changed)

    def test_three_sims_card_and_spacing(self):
        for game in ("iracing","lmu","rf2"):
            self.f["game"]=game
            self.assertIsNone(self.sample(n=1,laps=2))
            self.assertIsNone(self.sample(n=2,laps=3)["cue"])
            r=self.sample()
            self.assertEqual(r["finish"],85)
            self.assertEqual(self.a.next_call(),"tyres.keep")
            self.a.spoken()
            self.assertIsNone(self.a.next_call())
            self.sample(12)
            self.assertIsNone(self.a.next_call())
            q=SimpleNamespace(mode="answer",index=2,fuel=dict(tyre_report=r))
            self.assertIn("85",EngineerWindow.detail(None,q,self.f,self.car)[2][-1][1])
            self.assertEqual(self.sample(11,laps=6,rates=(4,)*4)["cue"],"change")
            self.assertIn(self.a.next_call(),EVENTS)
            self.car["laps"]=3

    def test_pit_partial(self):
        for game in ("iracing","lmu","rf2"):
            self.f["game"]=game
            self.sample(laps=3,in_pits=False)
            self.sample([100,100,86,87],laps=5,in_pits=True,changed={0,1})
            self.sample([100,100,86,87],laps=5,in_pits=True)
            self.assertEqual(self.a.errors,[[None,None,-2.,-1.]])
            self.a.writer.join()
            other=TyreAdvisor(self.a.folder.parent)
            self.a=other
            self.assertEqual(self.sample(laps=6,in_pits=False)["error"],2)
            self.assertIsNone(self.sample(model="Other")["error"])
            self.car["model"]="GT"

    def test_stale_ir(self):
        self.f["game"]="iracing"
        self.sample()
        self.sample(laps=6,in_pits=True)
        self.assertFalse(self.a.errors)
        self.sample(85)
        self.assertEqual(len(self.a.errors),1)
        self.f["teammate_driving"]=True
        self.assertIsNone(self.sample())
        self.assertIsNone(self.a.next_call())
        self.a.writer.join()

    def test_pace(self):
        self.f.update(kind="PRACTICE")
        for traffic in (True,False):
            self.f["session_start"]=int(traffic)
            for i,t in enumerate([90,90,90,90,90,90.2,91,91.1]):
                self.f["cars"]=[self.car]+([dict(lap_dist=20)] if traffic and i==5 else [])
                report=self.sample(99-i,laps=i,last=t)
            self.assertEqual(report["cue"],None if traffic else "fade")
            self.assertIsNone(report["finish"])

    def test_axle_and_yellow(self):
        self.f.update(kind="TEST")
        for rates,event in [((2,2,1,1),"front_loss"),((1,1,2,2),"rear_loss")]:
            self.sample(laps=2)
            self.assertEqual(self.sample(rates=rates,laps=3)["cue"],event)
        self.f["yellow"]=1
        self.assertIsNone(self.sample(rates=rates)["cue"])

    def test_direct_and_timed(self):
        self.f.update(max_laps=0,end_et=450,elapsed=180)
        tracker=WearTracker()
        for i in range(6):
            self.car.update(laps=i,wheels=[dict(wear=1-i*.01)]*4)
            tracker.update(self.f)
            r=self.a.update(self.f,self.car,tracker.per_lap(),len(tracker.hist),extra=True)
        self.assertAlmostEqual(r["finish"],91)
        self.car["wheels"][0]["wear_known"]=False
        self.assertIsNone(self.a.update(self.f,self.car,[1]*4,5))

    def test_first_ir_prediction(self):
        self.f.update(game="iracing")
        self.sample(n=1)
        self.sample(87,n=1,laps=5,lap_dist=3800)
        self.sample(85,n=1,laps=6,lap_dist=0,in_pits=True)
        self.a.writer.join()
        self.assertAlmostEqual(self.a.errors[0][0],-1.95)

    def test_team_radio(self):
        from unittest.mock import Mock
        import yassno_radio as radio
        for sim,pack in [("iracing","katya"),("rf2","pro"),("lmu","pizdabol")]:
            r=radio.TeamRadio()
            r.player.play=Mock()
            r.tyre_advisor=self.a
            cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_mode=3,radio_pack=pack,
                     radio_cat_fuel=False,radio_cat_tyres=False)
            self.f.update(game=sim,kind="PRACTICE",game_phase=5,inputs=dict(thr=1,steer=0,brk=0))
            self.car.update(speed=50,driver="A",best=88)
            for i in range(5):
                self.f["elapsed"]=i*90+1
                self.sample(98-i,laps=i,rates=(2,2,1,1))
                r.tick(cfg,self.f,Mock(),self.f["elapsed"])
            self.assertNotIn("front_loss",self.a.called)
            cfg.update(radio_cat_tyres=True)
            for i in range(1,5):
                self.f["elapsed"]+=10
                r.tick(cfg,self.f,Mock(),self.f["elapsed"])
            self.assertIn("front_loss",self.a.called)
            self.assertEqual(sum(call.args[1]=="tyres.front_loss" for call in r.player.play.call_args_list),1)

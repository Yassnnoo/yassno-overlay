import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as overlay

SIMS = ("iracing","rf2","lmu")


class SmartPitTests(unittest.TestCase):
    def visit(self, game, speed=0, missing=False, neutral=False):
        self.r = r = radio.TeamRadio()
        self.me = dict(key=1,laps=4,lap_dist=3800,player=True,cls="GT",place=3,
                       pitstops=0,speed=40,fuel=6,has_tel=True,ir_sets=(1,)*4,
                       tyre_wear=[.8]*4,front="Soft",best=90)
        self.other = dict(key=2,laps=4,lap_dist=3900,cls="GT",place=2,pitstops=0)
        self.f = dict(kind="RACE",game=game,track_len=4000,max_laps=30,
                      yellow=int(neutral),cars=[self.me,self.other])
        r.contact.values = dict(pit="этот круг")
        r.contact.fuel = dict(add_litres=20,add_lap=5,add_visit=0)
        for i in range(17):
            car = dict(self.me,in_pits=0<i<16,speed=speed if 4<=i<=10 else 30,
                       fuel=16 if i>=9 else 6,pitstops=int(i>=8),
                       has_tel=not (missing and i==5))
            if i>=9:
                car.update(ir_sets=(2,)*4,tyre_wear=[1.]*4)
            self.f.update(elapsed=100+i*.5,cars=[car,self.other])
            r.pits.update(self.f,car,r.contact,22 if i==16 else None)
        self.me = car
        return r.pits.report

    def test_service(self):
        for game in SIMS:
            report = self.visit(game)
            self.assertEqual(report[1],"pitshort")
            rows = dict(report[3])
            self.assertIn("10.0",rows["Дозаправка"])
            self.assertIn("22.0",rows["Потеря на пите"])
            self.assertIn("Заменено шин" if game=="iracing" else "Шины",rows)
            self.r.elapsed = 108
            self.r.enqueue(["pit.good","pit.exit"],{},108)
            with patch.object(self.r.player,"play") as play:
                self.r.dispatch({},108)
                self.assertEqual(play.call_args.kwargs["words"],("pitshort",))
                self.assertFalse(self.r.pending)
                self.assertIs(self.r.pit_card[0],self.r.caption)
            self.assertIsNone(self.visit(game,speed=12))
            report = self.visit(game,missing=True)
            self.assertFalse(report[1])
            self.assertNotIn("Дозаправка",dict(report[3]))

    def test_order(self):
        for game in SIMS:
            for win in (True,False):
                self.visit(game)
                for i in range(8):
                    me = dict(self.me,place=2 if win else 3)
                    other = dict(self.other,in_pits=i<3,pitstops=1,place=3 if win else 2,
                                 lap_dist=3700 if win else 3900)
                    self.f.update(elapsed=108.5+i*.5,cars=[me,other])
                    self.r.pits.update(self.f,me,self.r.contact,None)
                    if i<6:
                        self.assertIsNone(self.r.pits.result)
                self.assertEqual(self.r.pits.result[1],"pitwin" if win else "pitmiss")
                self.assertIsNone(self.r.pits.rival)
            self.visit(game,neutral=True)
            self.assertIsNone(self.r.pits.rival)

    def test_forecast(self):
        self.visit("rf2")
        h = NS(stops=0,pit_window=lambda n:(5,7))
        self.assertIn("≈ P2",dict(intel.pit_field(self.f,self.me,22,{2:h})).values())
        self.assertEqual(len(intel.pit_field(self.f,self.me,None,{2:h})),1)
        self.other["cls"]="LMP"
        self.assertFalse(intel.pit_field(self.f,self.me,22,{2:h}))

    def test_no_button(self):
        for game in SIMS:
            self.visit(game)
            live = object.__new__(overlay.LiveEngineerWindow)
            win = object.__new__(overlay.EngineerWindow)
            cfg = dict(radio_enabled=True,radio_contact="",radio_text=True)
            main = NS(cfg=cfg,radio=self.r,live_engineer=live,hid=lambda k:False,
                      intel=NS(analyze=lambda *a: ({},None)))
            live.main = win.main = NS(_m=main,cfg=cfg)
            live.plan_for = lambda *a: {}
            self.r.session = (1,)
            data = dict(n=4,avg=2,fuel=16,cap=40,left=25)
            with patch.object(overlay.fuel_calc,"compute",return_value=data):
                win.update_contact(self.f,109)
                self.assertTrue(self.r.contact.plan["auto"])
                self.assertGreater(self.r.contact.plan["target"],5)
                self.f["aero"]={"puncture":True}
                win.update_contact(self.f,112)
                self.assertEqual(self.r.contact.plan["target"],5)
                self.assertEqual(self.r.contact.proposal["reason"],"Прокол")
                live.plan_for = lambda *a: dict(stops=[[4,20],[9,25]],changes=["Soft","Hard"])
                win.update_contact(self.f,115)
                self.assertFalse(self.r.contact.plan.get("auto"))

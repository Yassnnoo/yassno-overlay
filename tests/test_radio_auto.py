import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as overlay


class AutoPlanTests(unittest.TestCase):
    def setUp(self):
        self.me = dict(laps=4, lap_dist=0, tyre_wear=[.8]*4, player=True, fuel=13, has_tel=True)
        self.frame = dict(kind="RACE", track_len=4000, cars=[self.me])
        self.data = dict(n=3, avg=2, fuel=13, cap=30, left=26)
        self.q = radio.Contact()

    def plan(self, **kw):
        return intel.auto_plan(self.frame, self.me, dict(self.data,**kw), [2]*4)

    def test_bounds(self):
        for p in (self.plan(n=2),self.plan(left=None),self.plan(cap=0),self.plan(avg=0)):
            self.assertFalse(p)
        self.assertEqual(self.plan()["stops"],[[10,None],[24,None]])
        self.assertIsNone(self.plan(left=5)["target"])
        self.assertEqual(self.plan(ve={"laps":3,"avg":8})["target"],7)
        self.me["tyre_wear"] = [.16]*4
        self.assertEqual(self.plan()["target"],7)
        self.frame["kind"]="QUALIFYING"
        self.assertFalse(self.plan())

    def test_accept_and_revise(self):
        q = self.q
        q.poll(0,False)
        q.consider_auto(self.plan(),1,True,True)
        q.poll(2,True)
        q.poll(3.3,True)
        q.poll(3.5,False)
        self.assertEqual(q.plan["target"],10)
        q.poll(7,False)
        q.consider_auto(self.plan(),50,True,True)
        self.assertFalse(q.mode)
        self.frame["aero"]={"puncture":True}
        q.consider_auto(self.plan(),51,True,True)
        self.assertEqual(q.proposal["target"],5)
        q.poll(61,False)
        self.assertEqual(q.auto["target"],10)

    def test_display_only(self):
        self.q.consider_auto(self.plan(),1,True,False)
        self.assertEqual(self.q.mode,"estimate")
        self.q.poll(11,False)
        self.assertIsNone(self.q.auto)

    def test_contact_integration(self):
        r = radio.TeamRadio()
        r.session = (1,)
        live = object.__new__(overlay.LiveEngineerWindow)
        win = object.__new__(overlay.EngineerWindow)
        cfg = dict(radio_enabled=True,radio_contact="0:1",radio_text=True)
        main = NS(cfg=cfg,radio=r,live_engineer=live,hid=lambda k:False,
                  intel=NS(analyze=lambda *a: ({},None)))
        live.main = win.main = NS(_m=main,cfg=cfg)
        live.plan_for = lambda *a: {}
        with patch.object(overlay.fuel_calc,"compute",return_value=self.data):
            win.update_contact(self.frame,1)
            self.assertEqual(r.contact.mode,"auto")
            self.assertIn("10-",win.detail(r.contact,self.frame,self.me)[2][0][1])
            live.plan_for = lambda *a: dict(stops=[[9,25]],changes=["Soft"])
            win.update_contact(self.frame,2)
            self.assertFalse(r.contact.mode)
            self.assertEqual(r.contact.plan["stops"][0][0],9)

import unittest
from collections import deque
from unittest.mock import Mock,patch
from types import SimpleNamespace as NS
from dataclasses import asdict
import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as ov
import yassno_strategy as sim


class Decisions(unittest.TestCase):
    def setUp(self):
        self.me = dict(player=True,key=1,driver="A",place=1,cls="GT",laps=8,lap_dist=3000,
                       speed=55,gap_leader=0,has_tel=True,fuel=16)
        self.car = dict(key=2,driver="B",place=2,cls="GT",laps=8,lap_dist=2950,gap_leader=1)
        self.frame = dict(game="rf2",game_phase=5,inputs=dict(steer=0),kind="RACE",track_len=4000,
                          max_laps=20,cars=[self.me,self.car])
        self.h = {i:intel.History(8,0,t,n,samples=deque([t]*4)) for i,t,n in [(1,90,"A"),(2,87,"B")]}
        self.fuel = dict(left=11.25,avg=2,fuel=16,cap=40,n=4)
        race = sim.Race(20,2,40,1,25)
        tyre = sim.Compound("Soft",90,(2,)*4,0)
        self.plan = dict(stops=[[12,25]],changes=["Soft"],race=asdict(race),
                         compounds=[asdict(tyre)]*2,reserve=1)

    def test_projection(self):
        self.car.update(lap_dist=1800,gap_leader=27)
        for game in ("iracing","lmu","rf2"):
            self.frame["game"]=game
            ctx=intel.pit_context(self.frame,self.me,self.h,25)
            a=intel.PitOption(9,1100,25,split={9:47.5})
            b=intel.PitOption(11,1101,25,split={11:227.5})
            self.assertEqual(intel.rejoin_rows([a,b],9,11,8.75,ctx),
                             [("Пит на 9-м","≈ P1"),("Пит на 11-м","≈ P2")])
            a.split[9]=48.75
            self.assertEqual(ctx.rejoin(a,8.75),"P1–P2")
            self.assertIsNone(ctx.rejoin(a,8.96))
            for flag in (dict(rain=.15),dict(safety_flag=True),dict(yellow=1),dict(kind="PRACTICE")):
                self.assertIsNone(intel.pit_context(self.frame|flag,self.me,self.h).rejoin(a,8.75))
            self.assertIsNone(intel.pit_context(self.frame,self.me,{1:self.h[1]}).rejoin(a,8.75))

    def test_overcut(self):
        ctx=intel.PitContext(pace=90,loss=25,cars=((2,-25,92,True),),exits={2:(2,.2)})
        a=intel.PitOption(9,1100,25,split={9:47.5,10:143})
        b=intel.PitOption(10,1096,25,split={10:137.5})
        offer=intel.compare_stops([a,b],9,8.75,ctx)
        self.assertEqual(offer["cut"],"Оверкат P2")
        offer.update(previous=9)
        self.assertTrue(radio.overcut_call(offer,10,self.frame,self.me))
        self.assertFalse(radio.overcut_call(offer,10,self.frame|dict(rain=.3),self.me))
        self.assertIn("Оверкат",str(ov.EngineerWindow.tactic_rows(offer)))

    def test_battle(self):
        self.h[1].sectors.extend([(30,30,30)]*3)
        self.h[2].sectors.extend([(29,28,30)]*3)
        self.assertEqual(intel.sector_edge(*self.h.values()),"S2 · 2.00 с")
        for game in ("iracing","lmu","rf2"):
            self.frame["game"]=game
            for pack in radio.BATTLE_LINES:
                r=radio.TeamRadio()
                r.race_intel=NS(history=self.h,session=intel.session_key(self.frame))
                r.player=Mock(busy=False)
                cfg=dict(radio.DEFAULTS,radio_pack=pack)
                for t in (10,10.5,11,11.5):
                    r.battle(cfg,self.frame,self.me,{}, {},t,[])
                self.assertEqual(r.current,"rivals.conserve")
                self.assertEqual(r.player.play.call_count,1)
                self.assertIn("S2",r.battle_card[1])
        self.frame["max_laps"]=11
        self.assertEqual(radio.battle_advice(self.frame,self.me,self.h,{},{} )[0],"defend")

    def test_resource(self):
        for game in ("iracing","lmu","rf2"):
            self.frame["game"]=game
            ctx=intel.pit_context(self.frame,self.me,self.h)
            spoken,advice={},{}
            intel.live_values(self.frame,self.me,self.fuel|dict(fuel=4),None,self.plan,None,advice,ctx,spoken)
            self.assertEqual(advice["stop"],10)
            self.assertEqual(spoken["limit_reason"],"Топливо")
            self.assertEqual(self.plan["stops"],[[12,25]])

    def test_unbound_overcut_offer(self):
        for game in ("iracing","lmu","rf2"):
            self.frame["game"]=game
            for pack in radio.BATTLE_LINES:
                r=radio.TeamRadio()
                r.session=(1,)
                r.player=Mock(busy=False)
                win=object.__new__(ov.EngineerWindow)
                cfg=dict(radio_enabled=True,radio_contact="",radio_pack=pack)
                live=NS()
                main=NS(cfg=cfg,radio=r,live_engineer=live,hid=lambda k:False)
                win.main=NS(_m=main,cfg=cfg)
                plan=dict(stops=[[9,25]])
                def snapshot(frame,advice):
                    advice.update(stop=10,gain=2.,cut="Оверкат P2",rival_place=2,rival_lap=9,
                                  reason="Темп до пита",rejoins=[("Пит на 9-м","≈ P2"),("Пит на 10-м","≈ P1")])
                    return {},{},plan
                live.snapshot=snapshot
                win.update_contact(self.frame,1)
                self.assertFalse(r.contact.mode)
                win.update_contact(self.frame,3.1)
                self.assertEqual(r.contact.mode,"offer")
                self.assertEqual(r.player.play.call_args.args[1],"strategy.overcut")
                title,tag,rows,hint=win.detail(r.contact,self.frame,self.me)
                self.assertIn("≈ P1",str(rows))
                self.assertNotIn("Удерживай",hint)
                win.update_contact(self.frame,15)
                self.assertFalse(r.contact.mode)
                self.assertIsNone(r.contact.accepted)
                self.assertEqual(r.player.play.call_count,1)

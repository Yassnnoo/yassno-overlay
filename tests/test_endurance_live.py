import csv
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_endurance as e
import yassno_radio as radio


def drive(folder,game,start=1800108000):
    plan=dict(e.default_plan(),minutes=360,start=start,block=1,stint=55,pit=60)
    plan["names"][:3]=["Артём","Владимир","Максим"]
    e.save_plan(folder/(game+".json"),plan)
    sync=e.RaceSync(folder)
    me=dict(player=True,driver="Артём",laps=27,has_tel=True,speed=38,in_pits=False,
            fuel=8.2,place=4,front="Medium",rear="Medium",
            wheels=[dict(wear=.64+i*.03,temp=90+i,press=173+i,brake=405+i*20) for i in range(4)])
    f=dict(game=game,kind="RACE",track="Spa-Francorchamps",session_start=2,game_phase=5,elapsed=0,
           end_et=21600,air=22,track_temp=29,rain=0,cars=[me])
    def sample(t,**change):
        me.update(change)
        f["elapsed"]=t
        sync.update(f,start+t,dict(pct=[63,65,68,72]) if game=="iracing" else None)
    return plan,sync,me,f,sample


class TestRaceSync(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_sims(self):
        for game in ("iracing","lmu","rf2"):
            plan,sync,me,f,sample=drive(self.root,game)
            sample(2900)
            for t in range(2901,2907):
                sample(t,in_pits=True,speed=19)
            sample(2907,in_pits=False)
            self.assertFalse(sync.data["pits"])
            sample(3220)
            sample(3221,in_pits=True)
            for t in range(3222,3237):
                sample(t,speed=0,fuel=63.4)
            sample(3237,speed=14,in_pits=False,driver="Владимир")
            data=e.live_read(e.live_file(self.root,game))
            self.assertTrue(data["linked"])
            self.assertIn(game,e.active_games(self.root,[game],plan["start"]+3238))
            self.assertFalse(e.active_games(self.root,[game],plan["start"]+3245))
            pit,=data["pits"]
            self.assertEqual(pit["entry"],3221)
            self.assertEqual(pit["after"]["fuel"],63.4)
            self.assertEqual(pit["before"]["wheels"][0]["wear"],64)
            self.assertEqual(pit["after"]["driver"],"Владимир")
            self.assertEqual(e.adjusted(plan,data)[1][1],3237)
            self.assertIn("90.0 °C",str(e.pit_details(pit)))
            if game=="iracing":
                self.assertIn("Расчёт",str(e.pit_details(pit)))
            reload=e.RaceSync(self.root)
            reload.update(f,plan["start"]+3238)
            self.assertEqual(len(reload.data["pits"]),1)

    def test_alerts(self):
        for game in ("iracing","rf2","lmu"):
            for pack in ("pro","katya","pizdabol"):
                root=self.root/game/pack
                p,s,me,f,tick=drive(root,game)
                r=radio.TeamRadio()
                r.session=("race",)
                r.player.play=lambda cfg,key:played.append((cfg["radio_pack"],key))
                cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_pack=pack)
                played=[]
                for t in (2990,3000,3001,3003,3240,3243):
                    tick(t)
                    r.caption=None
                    s.announce(r,cfg,f,t)
                self.assertEqual(played,[(pack,"endurance.300"),(pack,"endurance.60")])

    def test_no_false_pit(self):
        p,s,m,f,t=drive(self.root,"lmu")
        t(5)
        t(6,in_pits=True,speed=0)
        t(7)
        t(8)
        t(45,in_pits=False)
        self.assertFalse(s.data["pits"])
        t(46,garage=True,in_pits=True)
        t(47,garage=False)
        t(48)
        t(49)
        t(50,in_pits=False)
        self.assertFalse(s.data["pits"])

    def test_no_cue(self):
        p,s,m,f,t=drive(self.root,"rf2")
        e.save_plan(self.root/"rf2.json",dict(p,block=2))
        t(3000)
        self.assertIsNone(s.notice)
        e.save_plan(self.root/"rf2.json",dict(p,sync=False))
        t(3240)
        self.assertFalse(s.data["linked"])
        f["kind"]="PRACTICE"
        t(3300)
        self.assertFalse(e.active_games(self.root,["rf2"],p["start"]+3300))

    def test_share(self):
        p=e.default_plan()
        p["names"][0]="=1+2<script>"
        data=e.export_plan(p,e.schedule(p),"iRacing")
        e.share_file(self.root/"share.html",data)
        self.assertNotIn("<script>",(self.root/"share.html").read_text("utf8"))
        e.share_file(self.root/"share.csv",data)
        self.assertIn("'=1+2",(self.root/"share.csv").read_text("utf-8-sig"))

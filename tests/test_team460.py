import unittest
from unittest.mock import Mock
import yassno_radio as r
import yassno_intel as intel


class TeamTests(unittest.TestCase):
    def setUp(self):
        self.me=dict(driver="Pilot",player=True,key=1,laps=4,lap_dist=2000,fuel=16,speed=50)
        self.f=dict(game="lmu",kind="RACE",game_phase=5,track_len=4000,cars=[self.me],max_laps=20)
        self.profile=dict(count=9,pace=94,source="race",burn=2,turn=((450,"gas"),3))
        self.t=r.TeamDecision()

    def update(self,plan=None,events=(),fuel=None,weather=None,now=1):
        self.t.update(self.f,self.me,plan,fuel,None,weather or {},events,(),now)

    def test_covered(self):
        for g in ("lmu","rf2","iracing"):
            self.f["game"]=g
            self.t=r.TeamDecision()
            self.update(dict(stops=[[10,20]]),["fuel.short"],dict(n=5,laps_fuel=6))
            self.assertFalse(self.t.allow("fuel.short"))
            self.assertTrue(self.t.allow("rivals.catching"))
            for changes in (dict(refuel=False),dict(save_target=1.8),dict(stops=[[11,20]])):
                self.update(dict(stops=[[10,20]])|changes,["fuel.short"],dict(n=5,laps_fuel=6))
                self.assertTrue(self.t.allow("fuel.short"))
                self.assertFalse(self.t.allow("rivals.catching"))
                self.assertFalse(self.t.allow("fuel.enough"))
            self.update(events=["tyres.puncture","flags.yellow"])
            self.assertFalse(self.t.allow("coach.gas"))
            self.assertTrue(self.t.allow("tyres.puncture"))
            self.assertFalse(self.t.strategy(dict(gain=1,reason="Темп")))
            self.assertTrue(self.t.strategy(dict(reason="Прокол")))
            self.update(now=10)

    def test_queue(self):
        radio=r.TeamRadio()
        radio.player=Mock(busy=False,last=None)
        radio.session=intel.session_key(self.f)+(1,"Pilot")
        radio.pending={"coach.gas":20,"rivals.catching":20,"tyres.keep":20}
        radio.detector.detect=Mock(return_value=["tyres.puncture","rivals.catching"])
        radio.plan.refresh=Mock()
        radio.tick(dict(r.DEFAULTS,radio_enabled=True,radio_cat_fuel=False,radio_cat_pit=False),self.f,None,10)
        self.assertEqual(radio.current,"tyres.puncture")
        self.assertEqual(radio.pending,{})

    def test_weather(self):
        self.update(weather=dict(switch="wettyres"))
        for k in ("tyres.keep","rivals.catching","coach.earlier","weather.compound"):
            self.assertFalse(self.t.allow(k))
        self.assertTrue(self.t.allow("weather.wettyres"))
        self.assertFalse(self.t.strategy(dict(cover=3)))
        self.assertTrue(self.t.strategy(dict(switch="wettyres")))

    def test_grid(self):
        for g in ("lmu","rf2","iracing"):
            self.f["game"]=g
            for pack in r.BATTLE_LINES:
                cfg=dict(r.DEFAULTS,radio_pack=pack)
                manual=dict(stops=[[12,20]])
                rows,words=r.team_briefing(self.profile,self.f,self.me,manual,None,cfg)
                self.assertEqual(words[0],"traingas")
                self.assertIn("7-го",dict(rows)["По расходу"])
                self.assertNotIn("offer",words)
                self.assertEqual(manual["stops"][0][0],12)
                rows,words=r.team_briefing(self.profile,self.f,dict(self.me,fuel=31),manual,None,cfg)
                self.assertIn("offer",words)
                self.assertIn("Запас до пита",dict(rows))
                rows,words=r.team_briefing(self.profile,dict(self.f,wet=.7),self.me,manual,None,cfg)
                self.assertFalse(words)
                self.assertNotIn("По расходу",dict(rows))

    def test_explanation(self):
        q=r.Contact()
        q.mode="auto"
        q.proposal=dict(reason="Топливо",revision="12 → 10",target=10,range_left=5.5)
        q.fuel=dict(avg=2,fuel=12)
        self.assertIn("5.5",intel.reason_rows(q.proposal)[0][1])
        words=r.spoken_answer(q,self.f,self.me)
        self.assertIn("fuel",words)
        self.assertIn("offer",words)

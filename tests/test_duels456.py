import unittest
from unittest.mock import Mock,patch
from pathlib import Path
from tempfile import TemporaryDirectory
import yassno_debrief as db
import yassno_intel as intel
import yassno_radio as radio


class Duels(unittest.TestCase):
    def setup_grid(self,g):
        self.me=dict(driver="Pilot",key=1,driver_id="11",player=True,place=2,cls="GT",laps=5,last=90,speed=50,gap_leader=1)
        self.car=dict(driver="Other Driver",key=2,driver_id="" if g=="rf2" else "27",place=1,cls="GT",laps=5,last=91,gap_leader=0)
        self.frame=dict(game=g,kind="RACE",game_phase=5,inputs=dict(steer=0),max_laps=30,cars=[self.me,self.car],elapsed=0)
        self.data=dict(game=g,kind="RACE",started="day",drivers={"2":dict(self.car,laps=[[i,90,30,30,30,0] for i in range(2,7)])})
        self.tracker=intel.DuelTracker()

    def tick(self,n,gap):
        self.car.update(place=1 if gap>0 else 3,gap_leader=1-gap)
        for i in range(n):
            self.frame["elapsed"]+=.5
            self.tracker.update(self.frame,self.me,self.data)

    def test_swaps(self):
        for g in ("lmu","iracing","rf2"):
            self.setup_grid(g)
            self.tick(10,.5)
            self.tick(3,-.3)
            self.tick(5,.4)
            self.assertNotIn("pass",self.data["duels"][0])
            self.tick(25,-.4)
            self.tick(10,.4)
            self.assertEqual(len(db.duel_rows(self.data)),1)
            key=intel.unique_rival(self.frame,self.car)
            h=db.rival_history([self.data,self.data,dict(self.data,started="day2")])[key]
            self.assertEqual((h["won"],h["lost"],h["pressure"],h["meetings"]),(2,2,2,2))
            self.assertEqual(intel.duel_tip(h,"attack"),"rematch")
            self.frame["cars"].append(dict(self.car,key=3))
            self.assertIsNone(intel.unique_rival(self.frame,self.car))

    def test_ignore(self):
        for obj,attr in (("car","in_pits"),("car","off_track"),("frame","safety_flag"),("me","garage")):
            self.setup_grid("lmu")
            self.tick(8,.5)
            getattr(self,obj)[attr]=True
            self.tick(12,-.5)
            self.assertNotIn("pass",self.data["duels"][0])
        self.setup_grid("rf2")
        self.frame["kind"]="TEST"
        self.tick(12,.4)
        self.assertNotIn("duels",self.data)

    def test_voice(self):
        with TemporaryDirectory() as tmp,patch.object(radio,"voices_dir",return_value=Path(tmp)):
            for game in ("rf2","lmu","iracing"):
                for tip in ("rematch","pressure"):
                    self.setup_grid(game)
                    if tip=="pressure":
                        self.car.update(place=3,gap_leader=2)
                    race=intel.RaceIntel()
                    race.session=intel.session_key(self.frame)
                    uid=intel.unique_rival(self.frame,self.car)
                    race.pilot=dict(rivals={uid:dict(attack=3,won=2,lost=1,pressure=3,defend=4,meetings=3,pace=91,spread=.32,races=3,observed=0)})
                    for c,t in [(self.me,90),(self.car,91 if tip=="rematch" else 89)]:
                        h=intel.History(5,0,t,c["driver"])
                        h.samples.extend([t]*4)
                        race.history[c["key"]]=h
                    self.assertIn("Стабильность",dict(race.rival_rows(self.frame,self.me,self.car)))
                    for pack in radio.DUEL_LINES:
                        p=Path(tmp)/pack/"duels456"
                        p.mkdir(parents=True,exist_ok=True)
                        (p/(tip+".mp3")).touch()
                        r=radio.TeamRadio()
                        r.race_intel=race
                        r.player=Mock(busy=False)
                        for t in (10,10.5,11,11.5):
                            r.battle(dict(radio.DEFAULTS,radio_pack=pack),self.frame,self.me,{}, {},t,[])
                        self.assertEqual(r.current,"rivals."+tip)
                        self.assertEqual(r.caption[2],radio.DUEL_LINES[pack][int(tip=="rematch")])
                        r.player.play.assert_called_once()

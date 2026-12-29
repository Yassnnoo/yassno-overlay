import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_intel as intel
import yassno_overlay as overlay
import yassno_strategy as sim


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.me = dict(player=True, model="GT", laps=4, lap_dist=0, tyre_wear=[.8]*4,
                       fuel=13, fuel_cap=30, has_tel=True, last=90, best=89, garage=False, in_pits=False)
        self.frame = dict(game="rf2", kind="RACE", session_start=1, track="Estoril",
                          track_len=4000, max_laps=20, cars=[self.me], elapsed=360)
        self.fuel = dict(left=16, avg=2, fuel=13, cap=30, stops=1)

    def test_scoped_plan(self):
        race = sim.Race(20,2,30,1,25)
        c = sim.Compound("Soft",90,(2,)*4,.1)
        plan = sim.simulate(race,[c],[(10,0,True),(10,0,True)])
        with tempfile.TemporaryDirectory() as t, patch.object(intel.profiles, "settings_dir", return_value=Path(t)):
            intel.activate(intel.identity(self.frame,self.me),race,plan,2)
            active = intel.active_plan(self.frame,self.me)
            self.assertEqual(active["number"],2)
            result = intel.live_values(self.frame,self.me,self.fuel,[2]*4,active,(7,25))
            self.assertEqual(result["mix"],"Soft")
            self.assertEqual(result["exit"],"P7  ·  25.0 с")
            self.assertEqual(result["add"],"20.0 л")
            self.assertEqual(result["life"],"32.5 кр.")
            self.assertEqual(result["balance"],"-19.0 л")
            self.assertEqual(result["save"],"1.19 л/кр.")
            self.assertEqual(result["finish"],"48  48  /  48  48")
            for changes in (dict(track="Spa"),dict(kind="PRACTICE"),dict(max_laps=21),dict(game="lmu")):
                self.assertFalse(intel.active_plan(dict(self.frame,**changes),self.me))
            self.assertFalse(intel.active_plan(self.frame,dict(self.me,model="GT2")))
            done = intel.live_values(self.frame,dict(self.me,laps=10,pitstops=1),
                                     dict(self.fuel,left=10,fuel=21),[2]*4,active,None)
            self.assertEqual(done["stops"],"0")
            self.assertNotIn("mix",done)

    def test_no_invented_values(self):
        values = intel.live_values(self.frame,dict(self.me,tyre_wear=None),{},None,{},None)
        self.assertEqual(set(values),{"lap","left","plan"})
        self.assertNotIn("pit",intel.live_rows(dict(live_pit=False)))
        self.assertEqual(len(intel.live_rows(dict(live_view="minimal"))),4)

    def test_refuel_outliers_timed(self):
        fc=overlay.FuelCalc()
        fc.update(self.frame)
        fc.laps.extend([(2,90),(2,90),(10,230)])
        self.frame.update(max_laps=0,end_et=550)
        with patch.object(overlay,"game_now",return_value=360):
            d=fc.compute(self.frame,clean=True)
        self.assertEqual((d["avg"],d["left"]),(2,3))
        self.me.update(laps=5,fuel=28)
        fc.update(self.frame)
        self.assertEqual(len(fc.laps),3)
        self.me["model"]="other"
        fc.update(self.frame)
        self.assertFalse(fc.laps)

    def test_tyre_change(self):
        w=overlay.WearTracker()
        for i in range(4):
            self.me.update(laps=i,tyre_wear=[1-i*.02]*4)
            w.update(self.frame)
        self.assertAlmostEqual(w.per_lap()[0],2)
        self.me.update(tyre_wear=[1]*4,in_pits=True)
        w.update(self.frame)
        self.assertFalse(w.hist)

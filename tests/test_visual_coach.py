import unittest
from types import SimpleNamespace
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import yassno_coach as coach
from yassno_debrief import sector_training


class VisualCoach(unittest.TestCase):
    def test_sections_cover_lap_once(self):
        lap = SimpleNamespace(time=90, at=lambda col,d:d/10)
        areas = [(10,100,170),(200,300,450),(640,700,780)]
        splits,turns = coach.training_sample(lap,areas)
        self.assertEqual(splits,[20,30,40])
        self.assertEqual(turns,[16,25,14])
        result = coach.training_summary({1:(splits,turns),2:([21,29,39],turns)})
        self.assertEqual(result["ideal"],88)

    def test_streak_and_instability(self):
        def sample(t):
            return ([t],[t])
        samples = {1:sample(10),2:sample(10.08),4:sample(10.01),5:sample(10.6)}
        result = coach.training_summary(samples)["goals"][0]
        self.assertTrue(result["unstable"])
        self.assertEqual(result["streak"],2)
        samples[3] = sample(10.09)
        self.assertEqual(coach.training_summary(samples)["goals"][0]["streak"],3)
        self.assertIsNone(coach.training_summary({1:sample(1),2:sample(float("nan"))}))

    def test_sector_fallback(self):
        rows = {1:dict(time=90,s1=30,s2=30,s3=30),2:dict(time=91,s1=29,s2=31,s3=31),
                3:dict(time=90,s1=1,s2=1,s3=1)}
        result = sector_training(rows)
        self.assertEqual(result["ideal"],89)
        self.assertEqual(result["count"],2)

    def test_no_fake_line_or_cache_change(self):
        lap = SimpleNamespace(c={"x":[0,0],"z":[0,0],"d":[0,50]},at=lambda col,d:0)
        self.assertFalse(coach.corner_view(lap,lap,(0,20,50))[0])
        coords = ([0,100],[0,20],[0,80])
        view = coach.with_path(lap,coords)
        self.assertEqual(view.c["x"],[0,10])
        self.assertEqual(lap.c["x"],[0,0])
        self.assertIs(coach.with_path(view,coords),view)

    def test_ibt_match_needs_two_laps(self):
        session = dict(game="iracing",started="2026-12-31 11:48:18",model="A",track="B",track_len=1000,
                       laps=[dict(lap=1,time=71),dict(lap=2,time=70)])
        def read(path,choice,sample):
            for n in (1,2):
                for i in range(101):
                    sample(n,i/100,i,lambda key:30+i/10000)
            return dict(laps=[dict(lap=1,time=71),dict(lap=2,time=70)])
        with TemporaryDirectory() as d,patch("yassno_strategy.ibt_record",read):
            Path(d,"car 2026-12-31 11-49-37.ibt").touch()
            self.assertEqual(set(coach.disk_paths(session,d)),{1,2})
            session["laps"][1]["time"]=70.2
            self.assertFalse(coach.disk_paths(session,d))

import unittest

from yassno_coach import driving_review
from yassno_debrief import session_insight


class Lap:
    length = 1000

    def __init__(self, brake=150, gas=240, speed=0, gear=3, lag=.2):
        self.brake, self.gas, self.speed, self.gear, self.lag = brake, gas, speed, gear, lag

    def at(self, key, x):
        return dict(brk=float(self.brake <= x < 190), thr=float(x >= self.gas),
                    spd=90+abs(x-200)*.1+(self.speed if x>=200 else 0),
                    gear=self.gear, str=0, t=x/35+self.lag*(x>=230))[key]


class TestDriving(unittest.TestCase):
    def review(self, lap, peers=()):
        return driving_review(lap, Lap(lag=0), [(100,200,300)], peers)[1]

    def test_braking(self):
        early = Lap(brake=140)
        result = self.review(early, [early, early])
        self.assertEqual(result["code"], "early")
        self.assertIn("3 из 3", result["trend"])
        self.assertEqual(self.review(Lap(brake=162, speed=-5))["code"], "late")
        self.assertIsNone(self.review(Lap(brake=0)))
        self.assertIsNone(self.review(Lap(brake=140, lag=0)))

    def test_exit(self):
        self.assertEqual(self.review(Lap(gas=260, speed=-3))["code"], "gas")
        self.assertEqual(self.review(Lap(gear=2, speed=-3))["code"], "gear")
        self.assertIsNone(self.review(Lap(gear=0, speed=-3)))

    def test_splits(self):
        rows = {n: dict(lap=n, time=90, s1=30, s2=30, s3=30) for n in range(1,7)}
        rows[4].update(time=91, s1=31)
        self.assertEqual(session_insight(rows, 4, 1)["code"], "single")
        rows[5]["compound"] = "soft"
        self.assertIsNone(session_insight(rows, 4, 1))
        rows[5].update(compound=None, time=91, s1=31)
        self.assertEqual(session_insight(rows, 5, 1)["code"], "fade")
        rows[2].update(time=91, s1=31)
        self.assertEqual(session_insight(rows, 4, 1)["code"], "repeat")

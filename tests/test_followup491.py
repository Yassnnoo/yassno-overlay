import json
import tempfile
import unittest
from pathlib import Path

import yassno_debrief as db
import yassno_coach as coach
import yassno_radio as radio


def lap(n,s=30):
    return dict(lap=n,time=s+60,s1=s,s2=30,s3=30)


class FollowUp491(unittest.TestCase):
    def setUp(self):
        self.race = dict(game="lmu",track="Test",track_len=4000,track_config="GP",
                         kind="RACE",model="GT",driver="Pilot",started="2026-01-01",
                         laps=[lap(i,29 if i<4 else 30) for i in range(1,10)])

    def test_strategy(self):
        q = radio.Contact()
        q.mode = "offer"
        q.offered = (1,0,9),8,1.3
        q.details = dict(reason="Трафик",gain=1.3)
        for mode in ("offer","offer","accept"):
            q.mode = mode
            db.record_call(self.race,q,dict(laps=6))
        self.assertEqual(len(self.race["strategy_calls"]),1)
        self.race["laps"][7]["entry"] = True
        self.race["forecast"] = dict(pits=[dict(entry_lap=8,actual=21.5,position=4)])
        review = str(dict(db.report(self.race))["Советы и действия"])
        for word in ("принято","Возможный выигрыш","по рекомендации","21.5","P4"):
            self.assertIn(word,review)

    def test_no_confirmation(self):
        q = radio.Contact()
        q.proposal = dict(target=None,visits=0,reason="До финиша")
        for mode in ("auto","auto_no"):
            q.mode = mode
            db.record_call(self.race,q,dict(laps=6))
        self.assertIn("без подтверждения",str(db.call_review(self.race,self.race["laps"])))

    def test_streak(self):
        goal = db.race_goal(self.race)
        self.assertEqual(goal["limit"],29.5)
        for flag in ("pit","off","yellow","outlap","invalid","partial"):
            self.assertEqual(db.goal_streak(goal,[lap(2,29),dict(lap(3,29),**{flag:True}),lap(4,29)]),1)
        self.assertEqual(db.goal_streak(goal,[lap(2,29),lap(4,29),lap(5,29)]),2)
        self.assertFalse(db.race_goal(dict(self.race,laps=[lap(1)])))
        self.assertEqual(db.race_goal(dict(self.race,laps=[dict(r,s1=None) for r in self.race["laps"]]))["key"],"time")

    def test_handoff(self):
        for game in ("iracing","lmu","rf2"):
            with tempfile.TemporaryDirectory() as folder:
                race = dict(self.race,game=game)
                Path(folder,"race.json").write_text(json.dumps(race))
                practice = dict(race,kind="TEST" if game=="iracing" else "PRACTICE",
                                started="2026-01-02",laps=[lap(i,29) for i in range(1,5)])
                def load(**changes):
                    return db.read_pilot(folder,dict(practice,**changes),race,training=True)["race_goal"]
                goal = load()
                self.assertEqual(goal["label"],"S1")
                self.assertFalse(load(track_config="short"))
                self.assertFalse(load(track="Other"))
                for pack in ("pro","katya","pizdabol"):
                    r = radio.TeamRadio()
                    r.coach.race_goal = goal
                    cfg = dict(radio.DEFAULTS,radio_pack=pack,radio_enabled=True,radio_text=True)
                    r.enqueue(["practice.hello"],cfg,100)
                    r.dispatch(cfg,101)
                    self.assertIn("29.500",str(r.training_card))
                    r.coach.check_goal(dict(practice,kind="QUALIFYING"))
                    self.assertIsNotNone(r.coach.race_goal)
                    r.coach.check_goal(practice)
                    self.assertIsNone(r.coach.race_goal)
                    self.assertEqual(r.coach.completed_goal["gain"],1)
                Path(folder,"practice.json").write_text(json.dumps(practice))
                self.assertIsNone(load())

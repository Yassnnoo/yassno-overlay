import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as overlay


class Replay490(unittest.TestCase):
    def test_roundtrip(self):
        for game in ("rf2","lmu","iracing"):
            with self.subTest(game=game), tempfile.TemporaryDirectory() as tmp, \
                    patch.object(overlay,"STATS_DIR",tmp), patch.object(overlay,"telemetry_enabled",return_value=False):
                frame = overlay.make_demo_source(game)()
                frame.update(kind="RACE",game_phase=5,session_start=100,track="Test",track_len=4000,max_laps=80,end_et=7200)
                rec = overlay.SessionRecorder()
                for i in range(365):
                    t = i
                    frame.update(elapsed=t,player_elapsed=t)
                    for c in frame["cars"]:
                        c.update(laps=i//90,lap_dist=t%90/90*4000,last=90+i//90*.01 if i>=90 else 0,
                                 finish=0,fuel=90-t/45,speed=44.,in_pits=False,garage=False)
                    rec.update(frame)
                rec.flush()
                folder = Path(tmp)/"tel"/Path(rec.path).stem
                self.assertEqual(len(list(folder.glob("radio*.gz"))),4)
                before = {p:p.read_bytes() for p in Path(tmp).rglob("*") if p.is_file()}
                with patch.object(radio.Player,"play",side_effect=AssertionError), patch.object(radio.PlanSource,"refresh",side_effect=AssertionError):
                    for key in ("pro","katya","pizdabol"):
                        rows = radio.replay_session(rec.data,folder,dict(radio_pack=key))
                        self.assertTrue(any(x[4] for x in rows))
                        self.assertTrue(any(x[2]=="расчёт" for x in rows))
                self.assertEqual(before,{p:p.read_bytes() for p in Path(tmp).rglob("*") if p.is_file()})

    def test_missing_and_gap(self):
        with tempfile.TemporaryDirectory() as folder:
            data = dict(game="rf2",kind="RACE",laps=[dict(lap=1,time=90)])
            target = Path(folder)/"radio001.json.gz"
            target.write_bytes(b"bad")
            self.assertEqual(radio.replay_session(data,folder,{})[0][2],"итог")
            f = overlay.make_demo_source("rf2")()
            me = next(c for c in f["cars"] if c["player"])
            sample = radio.replay_sample(f,me,{})
            self.assertNotIn("player_name",sample)
            target.write_bytes(gzip.compress(json.dumps([dict(sample,elapsed=t) for t in (1,2,10)]).encode()))
            self.assertEqual(sum(r[2]=="пауза" for r in radio.replay_session(data,folder,{})),1)

    def test_live_pair(self):
        f,me = dict(kind="RACE"),dict(laps=4)
        data = dict(n=5,avg=2,fuel=20,cap=60,left=20)
        a = intel.auto_plan(f,me,data,None)
        b = intel.auto_plan(f,me,dict(data,avg=2.5),None)
        before = json.dumps(a)
        self.assertIn("проверяем",str(intel.plan_pair(f,me,data,a,b,stable=False)))
        self.assertIn("кр. 11",str(intel.plan_pair(f,me,data,a,b)))
        self.assertEqual(json.dumps(a),before)
        self.assertFalse(intel.plan_pair(f,dict(me,in_pits=True),data,a,b))
        self.assertFalse(intel.plan_pair(dict(kind="TEST"),me,data,a,b))
        self.assertIn("нет расчёта",str(intel.plan_pair(f,me,data,dict(stops=[[9,None]]))))

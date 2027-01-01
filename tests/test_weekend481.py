import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import irfake
import yassno_debrief as db
import yassno_readers as readers
import yassno_strategy as strategy
import yassno_overlay as overlay


def stage(game, kind, n, phase=5):
    car = dict(player=True,driver="Test pilot",model="GT",vehicle="GT #4",has_tel=True)
    return dict(game=game,kind=kind,session_start=n,session_type=n,game_phase=phase,
                track="Test circuit",track_len=4000,track_config="GP",cars=[car],elapsed=2)


def recording(t, f, now):
    return dict(f,weekend=t.observe(f,now),driver="Test pilot",model="GT",laps=[])


class Weekends(unittest.TestCase):
    def test_program(self):
        for event_type,expected in [("Race",True),("Test",False)]:
            yaml = irfake.YAML.replace("WeekendInfo:",f"WeekendInfo:\n SubSessionID: 125\n EventType: {event_type}")
            with patch.object(irfake,"YAML",yaml):
                f = readers.IracingReader().parse(irfake.build(1,.1,45))
                self.assertEqual(f["event_id"],125)
                self.assertEqual(f["race_program"],expected)
                if not expected:
                    self.assertEqual(db.WeekendTracker().observe(f,10),{"mode":"test"})

    def test_iracing(self):
        f = dict(stage("iracing","PRACTICE",1),event_id=8,race_program=True,event_stage=0)
        p = recording(db.WeekendTracker(),f,0)
        race = recording(db.WeekendTracker(),dict(f,kind="RACE",event_stage=2),10)
        other = recording(db.WeekendTracker(),dict(f,event_id=9),20)
        practice = recording(db.WeekendTracker(),dict(f,race_program=False),30)
        rows = list(enumerate((p,other,race,practice)))
        self.assertEqual(len(db.weekend_view(rows,p)[1]),2)
        self.assertEqual(db.weekend_view(rows,practice),("Свободная тренировка",[]))
        self.assertEqual(db.weekend_view(rows,dict(p,kind="TEST"))[1],[])
        self.assertEqual(db.weekend_view(rows,dict(p,weekend=None))[1],[])
        self.assertNotEqual(db.weekend_key(p),db.weekend_key(dict(p,track_config="Short")))

    def test_continuity(self):
        for game in ("rf2","lmu"):
            t = db.WeekendTracker()
            p = recording(t,stage(game,"PRACTICE",1),1)
            self.assertEqual(db.weekend_view([(0,p)],p)[0],"Свободная тренировка")
            t.observe(stage(game,"PRACTICE",1,8),60)
            q = recording(t,stage(game,"QUALIFYING",5,8),62)
            w = recording(t,stage(game,"WARMUP",9,8),65)
            race = recording(t,stage(game,"RACE",10),67)
            rows = list(enumerate((race,p,q,w)))
            label,stages = db.weekend_view(rows,p)
            self.assertEqual(label,"Гоночный уикенд")
            self.assertEqual([x[0] for x in stages],[1,2,3,0])
            self.assertEqual(len(db.weekend_rows(stages)),4)
            self.assertNotEqual(db.weekend_key(race),db.weekend_key(recording(t,stage(game,"PRACTICE",1),69)))

    def test_no_guessing(self):
        for game in ("rf2","lmu"):
            for phase,delay,changes in [(5,1,{}),(8,130,{}),(8,1,{"elapsed":350}),
                                         (8,1,{"track_config":"Short"}),(8,1,{"track_len":3900}),(8,1,{"startup_event":2})]:
                t = db.WeekendTracker()
                p = recording(t,stage(game,"PRACTICE",1,phase),0)
                q = recording(t,dict(stage(game,"QUALIFYING",5),**changes),delay)
                self.assertNotEqual(db.weekend_key(p),db.weekend_key(q))

    def test_estimate(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = db.WeekendTracker()
            p = recording(t,stage("rf2","PRACTICE",1,8),0)
            race = recording(t,stage("rf2","RACE",10),2)
            p["laps"] = [dict(lap=i,time=90.,fuel_used=2.) for i in range(1,6)]
            for i in range(4):
                d = dict(p,weekend=None,laps=[dict(l,fuel_used=5.) for l in p["laps"]]) if i else p
                (Path(tmp)/f"{i}.json").write_text(json.dumps(d))
            result = strategy.race_history(tmp,("rf2","GT","Test circuit · 4000 м"),current=race)
            self.assertTrue(result["weekend"])
            self.assertEqual(result["rate"],2.)
            self.assertEqual(result["burns"],4)

    def test_plan(self):
        f = stage("lmu","PRACTICE",1)
        f["weekend"] = db.WeekendTracker().observe(f,10)
        with patch.object(overlay.intel,"active_plan",return_value={"laps":20}):
            rec=overlay.SessionRecorder()
            rec._new_session(f,f["cars"][0])
            self.assertEqual(rec.data["weekend"]["mode"],"prep")

    def test_recorded_stages(self):
        import time
        with tempfile.TemporaryDirectory() as td, patch.object(overlay,'HERE',td), \
                patch.object(overlay,'STATS_DIR',td), patch.object(overlay,'telemetry_enabled',return_value=False), \
                patch.object(overlay.intel,'active_plan',return_value={}):
            logs=Path(td)/'logs'
            logs.mkdir()
            (logs/'lmu-race-schedule.json').write_text(json.dumps(dict(updated=time.time(),
                events=[dict(name="Daily",track="Track",starts=[time.time()+900])])))
            for game in ['lmu','rf2','iracing']:
                rec=overlay.SessionRecorder()
                tracker=db.WeekendTracker()
                frame=overlay.make_demo_source(game)()
                for i,kind in [(1,"PRACTICE"),(5,"QUALIFYING"),(10,"RACE")]:
                    frame.update(kind=kind,session_start=i,session_type=i,event_id=15,race_program=True,
                                 event_stage=i,game_phase=8,track="Track",track_len=4000,elapsed=2)
                    frame["weekend"]=tracker.observe(frame,i)
                    rec.update(frame)
                    rec.flush()
                records=[(p,json.loads(p.read_bytes())) for p in Path(td).glob(game+"*.json")]
                label,stages=db.weekend_view(records,rec.data)
                self.assertEqual(len(stages),3)
                if game=="lmu":
                    self.assertTrue(stages[0][1]["weekend"]["scheduled"].startswith("Daily"))
                    self.assertEqual(stages[0][1]["weekend"]["mode"],"free")

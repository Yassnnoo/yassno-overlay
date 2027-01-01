import unittest
from test_coach import Coaching as _Fixture
import yassno_debrief as db
from yassno_coach import Practice

samples = _Fixture.samples
del _Fixture


def run_laps(c,*errors):
    for error in errors:
        c.ready=True
        c.samples=samples(error)
        c.finish(1500)


def session(game,kind,notes):
    return dict(game=game,kind=kind,driver="Pilot",model="GT",track="Test",track_len=1500,
                pilot_turns=notes,laps=[dict(lap=i,time=30) for i in range(2,6)])


class PersonalCoach(unittest.TestCase):
    def test_return_and_recovery(self):
        for game,kind in (("lmu","PRACTICE"),("rf2","PRACTICE"),("iracing","TEST")):
            with self.subTest(game=game):
                first=Practice()
                run_laps(first,False,True,True)
                data=session(game,kind,first.notes)
                second=Practice()
                second.incoming=db.pilot_memory([data],data)["training"]
                run_laps(second,False)
                self.assertIsNone(second.focus)
                run_laps(second,True)
                self.assertEqual(second.focus[1],"brake")
                run_laps(second,False)
                self.assertNotEqual(second.notes[-1][2],"done")
                run_laps(second,False)
                self.assertEqual(second.streak,2)
                self.assertNotEqual(second.notes[-1][2],"done")
                run_laps(second,False)
                self.assertEqual(second.notes[-1][2],"done")
                self.assertAlmostEqual(second.notes[-1][-1],.32)
                later=session(game,kind,second.notes)
                later["started"]="2026-12-31"
                p=db.pilot_memory([data,later],later)
                self.assertNotIn("turn",p)
                self.assertIn("Улучшено",str(db.profile_rows(p)))
                third=Practice()
                third.incoming=p["training"]
                run_laps(third,False,True,True)
                self.assertIsNone(third.focus)
                run_laps(third,True)
                self.assertEqual(third.notes[-1][2],"open")

    def test_legacy_and_layout(self):
        d=session("rf2","PRACTICE",[[695,"brake"],[12,"bogus"]])
        c=Practice()
        c.incoming=db.pilot_memory([d],d)["training"]
        run_laps(c,False,True)
        self.assertEqual(c.focus[1],"brake")
        for diff in (dict(driver="Someone"),dict(track_len=1600),dict(model="Other"),dict(game="lmu")):
            self.assertFalse(db.pilot_memory([d],dict(d,**diff)))
        self.assertFalse(db.training_notes([dict(d,kind="RACE")],1500))

    def test_yellow_breaks_streak(self):
        c=Practice()
        run_laps(c,False,True,True,False)
        self.assertTrue(c.gains)
        c.number=4
        c.tick(dict(kind="PRACTICE",inputs=dict(thr=1),track_len=1500,yellow=1),
               dict(laps=4,speed=50,lap_dist=300),200,True)
        self.assertFalse(c.gains)
        run_laps(c,False)
        self.assertEqual(c.notes[-1][2],"open")

    def test_priority_and_suppression(self):
        c=Practice()
        a=((20,200,300),"gas")
        b=((450,600,750),"brake")
        c.memory[a]=dict(status="open",count=2)
        c.losses=[{b:.22}]
        self.assertEqual(c.choose({a:.17,b:.22}),a)
        self.assertEqual(c.choose({a:.17,b:.55}),b)
        self.assertIsNone(c.choose({}))

    def test_archive(self):
        import gzip,json,tempfile
        from pathlib import Path
        from yassno_coach import archived_cues
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            d=session("iracing","TEST",[])
            for i,error in enumerate([False,True,True],2):
                cols=dict(zip(("d","t","spd","thr","brk"),zip(*samples(error))))
                cols = {k:[v for v in values for _ in range(3)] for k,values in cols.items()}
                cols["x"]=cols["z"]=[0]*len(cols["d"])
                with gzip.open(root/f"lap{i:03d}.json.gz","wt") as f:
                    json.dump(dict(cols=cols,time=cols["t"][-1]),f)
            self.assertIn((700,"brake"),archived_cues([(root,d)],1500))
            d["laps"][1]["off"]=True
            self.assertFalse(archived_cues([(root,d)],1500))

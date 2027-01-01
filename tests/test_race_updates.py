import unittest
from types import SimpleNamespace
import yassno_debrief as db
import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as overlay


class RaceUpdates(unittest.TestCase):
    def setUp(self):
        self.me=dict(laps=5,lap_dist=0,speed=50,tyre_wear=[1.]*4)
        self.frame=dict(kind="RACE",track_len=4000)
        self.d=dict(n=5,avg=2,fuel=20.6,cap=40,left=10)

    def test_saving(self):
        for sim in ("rf2","iracing","lmu"):
            self.frame["game"]=sim
            p=intel.auto_plan(self.frame,self.me,self.d,None)
            self.assertAlmostEqual(p["save_target"],1.96)
            self.assertEqual(p["target"],14)
            for change in (dict(fuel=10),dict(ve=dict(laps=9,avg=4))):
                self.assertIsNone(intel.auto_plan(self.frame,self.me,self.d|change,None)["save_target"])
            self.frame["yellow"]=1
            self.assertIsNone(intel.auto_plan(self.frame,self.me,self.d,None)["save_target"])
            self.frame["yellow"]=0

    def test_estimate(self):
        self.frame["game"]="iracing"
        self.me["tyre_wear"]=[.1]*4
        self.d.update(ir_tread=dict(count=4,pct=[24]*4,rates=[2]*4))
        p=intel.auto_plan(self.frame,self.me,self.d,[1]*4)
        self.assertEqual(p["target"],14)
        self.d["tyre_report"]=dict(grade="средняя",error=2)
        revised=intel.auto_plan(self.frame,self.me,self.d,None)
        self.assertEqual(revised["target"],11)
        self.assertIsNone(revised["save_target"])
        self.assertEqual(revised["reason"],"Шины")
        intel.explain_revision(revised,p)
        self.assertIn("14 → кр. 11",revised["revision"])
        q=radio.Contact()
        q.auto=p
        q.auto_after=99
        q.consider_auto(revised,10,True,True)
        self.assertEqual(q.mode,"auto")
        self.assertEqual(q.auto["target"],14)
        for key in ("katya","pro","pizdabol"):
            q.fuel=self.d
            q.values={}
            q.plan=p
            self.assertTrue(radio.spoken_answer(q,self.frame,self.me))
            self.assertIn("Пересчёт",str(overlay.EngineerWindow.detail(SimpleNamespace(tactic_rows=lambda _:[]),q,self.frame,self.me)))

    def test_style(self):
        for game in ("iracing","lmu","rf2"):
            cur={}
            for i in range(901):
                k=i%100
                self.frame.update(elapsed=i/10,inputs=dict(thr=float(1<=k<=70),brk=float(75<=k<=90)))
                db.pedal_sample(self.frame,self.me,cur)
                db.pedal_sample(self.frame,self.me,cur)
            rows=[]
            for i in range(1,6):
                rec=dict(time=90,lap=i,pit=i==2)
                db.finish_style(cur,rec)
                rows.append(rec)
            style=db.control_style(rows)
            self.assertEqual(style["laps"],3)
            self.assertEqual(style["quick"],100)
            self.assertEqual(style["snap"],100)
            self.assertAlmostEqual(style["full"],70)
            d=dict(game=game,kind="TEST",track="A",track_len=4000,driver="A",model="B",laps=rows)
            self.assertIn("Открытие газа",str(db.profile_rows(db.pilot_memory([d],d))))
            self.assertFalse(db.control_style(rows[:4]))

    def test_missing(self):
        cur={}
        for t in (1,1,1.1,77):
            db.pedal_sample(dict(elapsed=t,inputs=dict(thr=0,brk=1)),self.me,cur)
        rec=dict(time=80)
        db.finish_style(cur,rec)
        self.assertNotIn("style",rec)
        self.assertEqual(db.plan_review([dict(lap=1)],True),[])

    def test_history(self):
        rows=[]
        for i in range(1,13):
            r=dict(lap=i,time=90+(i%3),s1=30+i%3,s2=30,s3=30)
            if i<6:
                db.plan_sample(r,dict(stops=[[7 if i<4 else 6,None]]),self.me)
            if i==6:
                r["entry"]=True
            rows.append(r)
        report=dict(db.report(dict(laps=rows)))["План и пилотирование"]
        self.assertIn("кр. 7 → кр. 6",str(report))
        self.assertIn("по плану",str(report))
        self.assertIn("S1",str(report))
        rows[1]["s1"]=0
        self.assertFalse(db.race_focus(rows))

    def test_personal_focus(self):
        rows = [dict(lap=i+2,time=90+i*.1,style=dict(seconds=90,full=52,coast=6,braking=15,
                pushes=10,quick=1 if i<3 else 5,releases=10,snap=2)) for i in range(9)]
        answers = {db.next_session(dict(laps=rows),pack)[1] for pack in db.COMMENTS}
        self.assertEqual(len(answers),3)
        self.assertTrue(all("10%" in s and "50%" in s for s in answers))
        self.assertIsNone(db.next_session(dict(laps=rows[:8]),"pro"))

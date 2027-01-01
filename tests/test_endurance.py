import tempfile
import unittest
from pathlib import Path
from datetime import datetime
import yassno_endurance as e


class EnduranceTest(unittest.TestCase):
    def test_exact(self):
        plan = dict(e.default_plan(),minutes=180,stint=60,pit=0,block=2)
        r=e.schedule(plan)
        self.assertEqual([x[0] for x in r],[0,0,1])
        self.assertEqual(e.phase(r,-1),(-1,"До старта",1))
        self.assertEqual(e.phase(r,3600),(1,"На трассе",3600))
        self.assertEqual(e.phase(r,10800),(3,"Финиш",0))

    def test_midnight(self):
        t=int(datetime(2027,1,16,23,55).timestamp())
        self.assertEqual(e.stamp(t,360),"00:01 +1")
        self.assertEqual(e.clock(86400),"24:00:00")
        self.assertEqual(e.duration("12:30"),750)
        for value in ("0","2:77","48:30","x","-2","0:"):
            self.assertRaises(ValueError,e.duration,value)

    def test_pit(self):
        p=dict(e.default_plan(),minutes=60,stint=58,pit=60)
        rows=e.schedule(p)
        self.assertEqual(e.phase(rows,3480),(0,"На пит-стопе",60))
        self.assertEqual(e.phase(rows,3540),(1,"На трассе",60))
        self.assertEqual(rows[-1][-2:],(3600,3600))

    def test_recalculate(self):
        p=dict(e.default_plan(),minutes=1440,count=4,edits={"1":dict(pilot=3,stint=48,pit=80)})
        rows=e.schedule(p)
        self.assertEqual(rows[1],(3,3360,6240,6320))
        self.assertEqual(rows[2][1],6320)
        with tempfile.TemporaryDirectory() as root:
            file=Path(root)/"iracing.json"
            e.save_plan(file,p)
            self.assertEqual(e.read_plan(file),p)
            self.assertFalse((Path(root)/"rf2.json").exists())

    def test_contiguous(self):
        for m in (1,45,75,180,360,720,1440,2880):
            for pit in (0,15,59,90,3600):
                rows=e.schedule(dict(e.default_plan(),minutes=m,pit=pit))
                self.assertEqual(sum(l-s for _,s,t,l in rows),m*60)
                self.assertTrue(all(a[-1]==b[1] for a,b in zip(rows,rows[1:])))

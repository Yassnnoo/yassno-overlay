import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import yassno_strategy as st
import yassno_intel as intel
import yassno_radio as radio
import yassno_overlay as overlay


class Tyres(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model=st.IrTread(tmp.name,Path(tmp.name))
        self.frame=dict(game="iracing",kind="RACE",track_id=192,track_config="Road",track_len=5687,max_laps=30)
        self.me=dict(model="GT",ir_compound=0,ir_sets=(1,)*4,tyre_wear=(1.,)*4,laps=0,lap_dist=0)
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.model.table=[(.004,.005,.006,.007)]

    def drive(self, laps):
        for i in range(1,laps*10+1):
            self.me.update(laps=i//10,lap_dist=(i%10)*568.7)
            self.model.update(self.frame,self.me)

    def test_estimate_and_voice(self):
        self.drive(10)
        e=self.model.estimate()
        self.assertAlmostEqual(min(e["pct"]),93)
        q=SimpleNamespace(fuel={"ir_tread":e},plan={},index=2,mode="answer")
        self.assertEqual(radio.spoken_answer(q,self.frame,self.me),("wearEstimate","90","3","percent2"))
        q.values=intel.live_values(self.frame,self.me,q.fuel,None,{},None)
        self.assertTrue(q.values["wear"].startswith("≈"))
        self.assertIn("≈",q.values["finish"])
        title,tag,rows,hint=overlay.EngineerWindow.detail(None,q,self.frame,self.me)
        self.assertEqual(tag,"ОЦЕНКА")
        self.assertEqual(rows[0],("Задняя правая","≈ 93 %"))
        self.assertEqual(self.me["tyre_wear"],(1.,)*4)

    def test_do_not_speak_stale_snapshot(self):
        q=SimpleNamespace(fuel={},plan={},index=2,mode="answer")
        self.assertEqual(radio.spoken_answer(q,self.frame,self.me),("none",))
        self.assertNotIn("wear",intel.live_values(self.frame,self.me,{},None,{},None))

    def test_pit_without_change_and_partial_change(self):
        self.drive(10)
        self.me["in_pits"]=True
        self.model.update(self.frame,self.me)
        self.assertAlmostEqual(min(self.model.estimate()["pct"]),93)
        self.me["ir_sets"]=(2,1,1,1)
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"][0],100)
        self.assertAlmostEqual(min(self.model.estimate()["pct"]),93)

    def test_measured_wear_corrects_estimate(self):
        self.drive(10)
        self.me.update(in_pits=True,tyre_wear=(.92,)*4)
        self.model.update(self.frame,self.me)
        self.assertAlmostEqual(min(self.model.estimate()["pct"]),92)

    def test_no_mixing(self):
        self.me["ir_compound"]=1
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.assertIsNone(self.model.estimate())

    def test_filter(self):
        self.assertIsNone(st.ir_stint_rate(1,(1.,)*4,(.98,)*4))
        self.assertIsNone(st.ir_stint_rate(10,(1.,)*4,(1.,)*4))
        self.assertIsNone(st.ir_stint_rate(10,(.84,)*4,(1.,)*4))
        self.assertAlmostEqual(st.ir_stint_rate(10,(1.,)*4,(.95,)*4)[0],.005)

    def test_learn_from_practice(self):
        self.frame.update(kind="PRACTICE")
        self.me.update(in_pits=True)
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.me.update(in_pits=False)
        self.drive(5)
        self.me.update(in_pits=True,tyre_wear=(.97,)*4)
        self.model.update(self.frame,self.me)
        self.model.writer.join()
        self.frame.update(kind="RACE")
        self.me.update(in_pits=False,tyre_wear=(1.,)*4)
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.assertAlmostEqual(min(self.model.estimate()["pct"]),97)

    def test_delayed_snapshot(self):
        self.me.update(in_pits=True,ir_sets=(2,1,1,1))
        self.model.update(self.frame,self.me)
        self.me.update(tyre_wear=(.94,)*4)
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"],[100,94,94,94])

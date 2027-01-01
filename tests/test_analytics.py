import unittest
import yassno_debrief as db


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.rows=[dict(lap=i,time=90+i*.2,s1=30,s2=30,s3=30+i*.2,
                        fuel_used=2,tyres=[1-i*.01]*4) for i in range(1,11)]

    def test_analysis_across_games(self):
        self.rows[2]["pit"]=True
        self.rows[3]["pit"]=True
        self.rows[6]["off"]=True
        self.rows[7]["yellow"]=True
        self.rows[8]["invalid"]=True
        for sim in ("lmu","rf2","iracing"):
            s=db.overview(dict(game=sim,kind="RACE",laps=self.rows))
            self.assertEqual(s["pits"],[3])
            self.assertEqual([r["lap"] for r in s["clean"]],[2,5,6,10])
            self.assertEqual(s["best"]["lap"],2)
            self.assertEqual(s["events"][7],"Вылет")
            self.assertEqual(len(s["stints"]),2)
            self.assertEqual(s["stints"][1][2]=="—",sim=="iracing")

    def test_empty_and_sparse(self):
        self.assertIsNone(db.overview(dict(laps=[]))["best"])
        self.assertIsNone(db.overview(dict(laps=[None,dict(lap=1,time=67,outlap=True)]))["best"])
        self.assertIsNone(db.overview(dict(laps=self.rows[:1]))["stable"])
        self.assertEqual(db.sector_pair(dict(s1=20),self.rows[1]),[])
        self.rows[0]["s2"]=30.7
        self.assertEqual(db.sector_pair(self.rows[0],self.rows[1]),[])

    def test_crew(self):
        parts=db.sector_pair(self.rows[4],self.rows[1])
        self.assertAlmostEqual(parts[2][2],.6)
        replies={db.engineer_note(pack,5,2,parts) for pack in db.COMMENTS}
        self.assertEqual(len(replies),3)
        self.assertTrue(all("S3" in t and "0.60" in t for t in replies))

    def test_estimate(self):
        self.rows[2]["estimated_pct"]=[90]*4
        self.rows[3]["estimated_pct"]=[89]*4
        s=db.overview(dict(laps=self.rows,game="iracing"))
        self.assertEqual(s["stints"][0][2],"≈ 90.0 → 89.0%")

    def test_old_telemetry(self):
        import gzip, tempfile
        from pathlib import Path
        from unittest.mock import patch
        import yassno_launcher as l
        data=dict(laps=self.rows)
        with tempfile.TemporaryDirectory() as td, patch.object(l,"TEL_DIR",td):
            folder=Path(td)/"test"
            folder.mkdir()
            (folder/"lap001.json.gz").write_bytes(gzip.compress(b'{"partial": true, "cols":{}}'))
            matched=l.analytics_record("test.json",data)
            self.assertEqual(db.overview(matched)["best"]["lap"],2)
            self.assertNotIn("partial",self.rows[0])

    def test_analysis_recordings(self):
        import yassno_radio_events as events
        for pack in db.COMMENTS:
            self.assertEqual(db.analysis_call(pack,2,2,[]),"best")
            self.assertEqual(db.analysis_call(pack,3,2,[]),"missing")
            self.assertEqual(db.analysis_call(pack,3,2,[(30,30,.04)]*3),"close")
            for idx in range(3):
                parts=[(30,30,0)]*3
                parts[idx]=(31,30,1)
                for allow in (True,False):
                    key=db.analysis_call(pack,3,2,parts,allow)
                    self.assertIn("lap.analysis_"+key,events.EVENTS)
                    self.assertEqual(key,"s3_clean" if (pack=="pizdabol" and not allow and idx==2) else f"s{idx+1}")

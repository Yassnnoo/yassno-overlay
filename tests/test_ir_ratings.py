import tempfile
import unittest
from pathlib import Path
import yassno_ir_schedule as schedule
import yassno_readers as sdk
import yassno_launcher as l


class Ratings(unittest.TestCase):
    def session(self):
        return sdk.parse_ir_session("""WeekendInfo:
 SeriesID: 299
 SessionID: 1002
 EventType: Race
 Category: Road
DriverInfo:
 DriverUserID: 13
 DriverCarIdx: 1
 Drivers:
 - CarIdx: 1
   UserID: 13
   IRating: 1840
   LicString: A 3.11
""")

    def test_testdrive(self):
        info = self.session()
        self.assertEqual(sdk.ir_profile(info)["irating"],1840)
        for edit in (dict(event_type="Test"),dict(session_id=0),dict(series_id=0),
                     dict(user_id=14),dict(sessions=[dict(type="Offline Testing")])):
            self.assertIsNone(sdk.ir_profile(dict(info,**edit)))
        info["drivers"][1]["irating"]=1
        self.assertIsNone(sdk.ir_profile(info))

    def test_history(self):
        profile = sdk.ir_profile(self.session())
        catalog = {str(n):dict(category=cat,name=f"Series {n}") for n,cat in enumerate(schedule.CATEGORIES.values(),1)}
        with tempfile.TemporaryDirectory() as folder:
            schedule.save_rating(folder,None)
            self.assertFalse(list(Path(folder).iterdir()))
            for n in range(1,6):
                for i in range(2):
                    schedule.save_rating(folder,dict(profile,series_id=n),100)
            self.assertEqual(len(schedule.rating_history(folder,catalog)),5)
            for n in (1861,1850):
                schedule.save_rating(folder,dict(profile,series_id=1,irating=n),101)
            self.assertEqual([x[3] for x in schedule.rating_history(folder,catalog)][:3],[-11,21,None])
            schedule.save_rating(folder,dict(profile,user_id='44',series_id=1),102)
            self.assertEqual(len(schedule.rating_history(folder,catalog)),1)

    def test_safety_history_migrates(self):
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder:
            with closing(sqlite3.connect(Path(folder)/"irating.sqlite3")) as db,db:
                db.execute("CREATE TABLE samples (id INTEGER PRIMARY KEY, member TEXT, series INTEGER, session INTEGER, category TEXT, rating INTEGER, stamp INTEGER)")
                db.execute("INSERT INTO samples VALUES(1,'13',299,1001,'Road',1840,100)")
            self.assertIsNone(schedule.rating_history(folder,{})[0][5])
            info=self.session()
            for lic in ("A 3.11","A 3,21","A 3.21",""):
                info["drivers"][1]["lic"]=lic
                self.assertTrue(schedule.save_rating(folder,sdk.ir_profile(info),101))
            rows=schedule.rating_history(folder,{})
            self.assertEqual([r[5] for r in rows],["A 3.21","A 3.11",None])
            self.assertEqual(rows[0][3],0)

    def test_nav(self):
        self.assertNotIn("radio_enabled",[k for _,group in l.PAGE_GROUPS for k in group])
        self.assertIn("radio_enabled",dict(l.ELEMENTS))

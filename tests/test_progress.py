import unittest

import yassno_debrief as db


def entry(game="iracing",**kwargs):
    data=dict(game=game,kind="PRACTICE",track="Daytona",track_len=5687,driver="Pilot",model="GT",
              started="2026-01-03 14:02:00",laps=[dict(lap=i,time=t,s1=30,s2=30,s3=t-60)
              for i,t in enumerate((70,90,91,92),1)])
    return dict(data,**kwargs)


class ProgressTests(unittest.TestCase):
    def test_grouping(self):
        for sim in ("rf2","lmu","iracing"):
            a=("a",entry(sim,kind="TEST",started="2026-01-01 10:00:00"))
            b=("b",entry(sim))
            other=[("skip",entry(sim,**extra)) for extra in (
                dict(kind="QUALIFYING"),dict(kind="RACE"),dict(driver="Someone"),
                dict(track_len=4000),dict(track="Other"),dict(model="GT2"),
                dict(started="2027-01-01 10:00:00"))]
            other.append(("skip",entry("rf2" if sim=="lmu" else "lmu")))
            self.assertEqual([x["path"] for x in db.progress([b,*other,a],b)],["a","b"])
            self.assertEqual([x["path"] for x in db.progress([b,a],a)],["a"])

    def test_sector_quality(self):
        data=entry()
        for i,k in enumerate(("off","pit","partial","yellow","invalid"),5):
            data["laps"].append(dict(lap=i,time=50,**{k:True}))
        data["laps"][1]["s1"]=5
        row=db.session_progress(data)
        self.assertEqual((row["count"],row["best"],row["pace"]),(3,90,91))
        self.assertEqual(row["sectors"],(30,30,31))
        self.assertAlmostEqual(row["spread"],(2/3)**.5)
        self.assertIsNone(db.session_progress(entry(laps=[])))
        self.assertIsNone(db.session_progress(entry(laps=[dict(lap=2,time=92)]))["pace"])

    def test_layout_and_model(self):
        a=("a",entry(track_config="A"))
        b=("b",entry(track_config="B"))
        c=("c",entry())
        self.assertEqual([r["path"] for r in db.progress([a,b,c],b)],["b"])
        self.assertEqual(len(db.progress([a,c],a)),2)
        self.assertNotEqual(db.series_key(entry("rf2",model="",car="#27",cls="F")),
                            db.series_key(entry("rf2",model="",car="#28",cls="F")))

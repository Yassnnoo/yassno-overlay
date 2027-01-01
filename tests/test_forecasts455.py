import unittest
from types import SimpleNamespace
import yassno_debrief as db
import yassno_intel as intel
import yassno_radio as radio
import yassno_strategy as strategy


def record(game,stamp,loss=25):
    return dict(game=game,started=stamp,kind="RACE",model="GT",track="Test",track_len=4000,
                driver="Pilot",finish_code=1,track_config="full",
                laps=[dict(lap=i,time=90.,fuel_used=2.) for i in range(2,7)],
                forecast=dict(pits=[dict(actual=loss,pred=24,rank=3,position=4)],
                              fuel=dict(actual=2.,base=2.4,pred=2.1,left=4,burn=2.),
                              tyres=[dict(pred=80,actual=79,distance=5,compound="Soft")]),
                drivers={"5":dict(driver_id="1789",laps=[[i,90+i/10,0,0,0,0,None,None,"","",i==2] for i in range(2,7)])})


class Forecasts(unittest.TestCase):
    def test_real_time(self):
        for game in ("iracing","rf2","lmu"):
            a=db.ForecastAudit()
            data={}
            frame=dict(game=game,kind="RACE",track_len=4000)
            me=dict(laps=4,place=4)
            values=dict(exit_position=3,audit_loss=9,n=4,fuel=12,avg=2,left=4)
            def tick(t,d,pit,v):
                frame.update(elapsed=t)
                me.update(in_pits=pit,lap_dist=d,speed=v)
                values.update(audit_time=t)
                a.update(frame,me,data,values)
            for i in range(420):
                tick(1+i*.25,(3900+i*10)%4000,False,40)
            values.update(exit_position=8,audit_loss=40)
            for i in range(60):
                tick(106+i*.25,100+i*3,True,0 if 10<i<26 else 15)
            tick(121,300,False,24)
            pit=data["forecast"]["pits"][0]
            self.assertEqual((pit["pred"],pit["rank"],pit["position"]),(9,3,4))
            self.assertAlmostEqual(pit["actual"],10,delta=.3)
            for i in range(1,10):
                values.update(fuel=10,avg=2.2)
                tick(121+i*.25,300+i*10,False,40)
            me.update(finish=1,fuel=3.5)
            tick(124,0,False,40)
            self.assertEqual(data["forecast"]["fuel"]["pred"],4)
            self.assertIn("P3 → P4",str(db.forecast_rows(data)))

    def test_profile(self):
        for g in ("lmu","rf2","iracing"):
            races=[record(g,str(i)) for i in range(6)]
            current=dict(races[0],started="today",compound="Soft")
            races.append(record(g,"outlier",80))
            races.append(dict(record(g,"other",9),track_config="short"))
            p=db.pilot_memory(races,current)
            m=p["calibration"]
            self.assertEqual((m["loss"],m["loss_n"],m["loss_grade"]),(25,6,"высокая"))
            self.assertEqual(p["rivals"]["1789"]["errors"],7)
            f=dict(avg=2,n=4)
            rates=db.apply_calibration(m,current,{},f,[2]*4)
            self.assertAlmostEqual(f["avg"],2.1)
            self.assertEqual(db.apply_calibration(m,current,dict(front="Hard"),{},[2]*4),[2]*4)
            self.assertAlmostEqual(rates[0],2 if g=="iracing" else 2.2)
            self.assertIn("calibrated",radio.briefing(p,{},None)[1])
            self.assertIn("Прогноз → факт",dict(db.report(races[0])))
            self.assertFalse(db.calibration(races[:1]))
            self.assertFalse(db.pilot_memory(races,dict(current,driver="Other")))
            self.assertFalse(db.pilot_memory(races,dict(current,model="Other")))

    def test_ambiguous(self):
        d=record("lmu","1")
        for value in (None,0,"0","-1","unknown"):
            d["drivers"]["5"]["driver_id"]=value
            self.assertFalse(db.rival_history([d]))
        d=record("rf2","1")
        d["drivers"]["5"]["shared"]=True
        self.assertFalse(db.rival_history([d]))
        d=record("iracing","1")
        d["drivers"]["6"]=d["drivers"]["5"]
        self.assertFalse(db.rival_history([d]))

    def test_incomplete(self):
        a=db.ForecastAudit()
        frame=dict(kind="RACE",track_len=4000,elapsed=10)
        data={}
        me=dict(laps=5,lap_dist=500,place=2)
        a.update(frame,me,data,dict(audit_time=10,n=4,avg=2,left=4,fuel=12))
        self.assertIsNotNone(a.finish)
        a.update(frame|dict(elapsed=10.4,safety_flag=True),me,data,{})
        self.assertIsNone(a.finish)
        self.assertFalse(db.forecast_rows(data))
        self.assertFalse(db.forecast_rows(dict(forecast=None)))

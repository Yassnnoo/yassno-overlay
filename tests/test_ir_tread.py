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

    def tearDown(self):
        for worker in (self.model.reader,getattr(self.model,"writer",None)):
            if worker:
                worker.join()

    def drive(self, laps):
        for i in range(1,laps*10+1):
            self.me.update(laps=i//10,lap_dist=(i%10)*568.7)
            self.model.update(self.frame,self.me)

    def wheels(self):
        self.me.update(player=True,wheels=[dict(wear=v,wear_known=True,temp=70,temps=(69,70,71),brake=0,press=180)
                                           for v in self.me["tyre_wear"]])
        self.frame["cars"]=[self.me]

    def test_tyre_views(self):
        self.drive(10)
        self.wheels()
        panel=object.__new__(overlay.TyresWindow)
        panel.main=SimpleNamespace(_m=SimpleNamespace(ir_tread=self.model),locked=True,small="s",bold="b")
        panel.canvas=overlay._PanelRec()
        panel.width,panel.height,panel.rh,panel.cw,panel.R=520,350,28,12,0
        panel.f_mid="m"
        for view,_ in panel.VIEWS:
            panel._view=view
            panel.draw(self.frame)
            texts=[kw["text"] for op,_,kw in panel.canvas.ops if op=="create_text"]
            self.assertEqual(len([s for s in texts if "≈" in s]),4,view)
            self.assertTrue(any("≈93" in s for s in texts),view)
            self.assertFalse(any("°" in s for s in texts),view)
            if view=="table":
                self.assertIn("≈93%",texts)
                self.assertNotIn("ШИНЫ И ТОРМОЗА",texts)
            if view=="wear":
                self.assertIn("0.7",texts)
        self.assertEqual(self.me["wheels"][0]["wear"],1)
        self.me.update(in_pits=True)
        self.model.update(self.frame,self.me)
        self.assertTrue(self.model.panel_data(self.frame,self.me)[0][0]["wear_estimated"])
        self.me.update(tyre_wear=(.92,)*4)
        self.wheels()
        self.model.update(self.frame,self.me)
        wheels,rates=self.model.panel_data(self.frame,self.me)
        self.assertEqual([overlay.tread_label(w) for w in wheels],["92%"]*4)

    def test_panel_partial_change_and_fallback(self):
        self.drive(10)
        self.wheels()
        self.me.update(in_pits=True,ir_sets=(2,1,1,1))
        self.model.update(self.frame,self.me)
        wheels,rates=self.model.panel_data(self.frame,self.me)
        self.assertEqual([overlay.tread_label(w) for w in wheels],["100%","≈95%","≈94%","≈93%"])
        self.assertIsNone(self.model.panel_data(dict(self.frame,teammate_driving=True),self.me)[1])
        self.assertIsNone(self.model.panel_data(dict(self.frame,track_id=1),self.me)[1])
        self.model.table=[]
        self.assertEqual(self.model.panel_data(self.frame,self.me),(self.me["wheels"],None))
        self.assertEqual(overlay.tread_label(dict(wear=1.,wear_known=False)),"—")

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

    def test_testdrive_constant_sets(self):
        self.drive(5)
        self.me.update(in_pits=True,ir_tyre_m=(34100,)*4,tyre_wear=(.97,)*4)
        self.wheels()
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"],[97]*4)
        self.me["ir_tyre_m"]=(0,0,34100,34100)
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"],[100,100,97,97])
        self.me.update(ir_tyre_m=(0,)*4,lap_dist=.0001)
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"],[100]*4)
        self.model.table=[]
        self.model.local=[]
        self.assertEqual([overlay.tread_label(w) for w in self.model.panel_data(self.frame,self.me)[0]],["100%"]*4)
        self.me.update(in_pits=False,lap_dist=400,ir_tyre_m=(400,)*4)
        self.model.update(self.frame,self.me)
        self.assertTrue(all(not w["wear_known"] for w in self.model.panel_data(self.frame,self.me)[0]))

    def test_reconnect_after_service(self):
        self.frame.update(kind="TEST")
        self.me.update(laps=10,ir_tyre_m=(400,400,28400,28400),tyre_wear=(.97,)*4)
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.model.table=[(.005,)*4]
        self.assertEqual([round(x,1) for x in self.model.estimate()["pct"]],[100.,100.,97.5,97.5])

    def test_new_car_without_history(self):
        for model,compound,meters in (("Spec Racer Ford",0,(400,)*4),("Other",None,None)):
            self.me.update(model=model,ir_tyre_m=meters,ir_sets=(1,)*4,laps=0,lap_dist=0,
                           ir_compound=compound,in_pits=True,tyre_wear=(.96,)*4)
            self.wheels()
            self.model.update(self.frame,self.me)
            self.model.reader.join()
            self.me.update(ir_sets=(2,)*4,ir_tyre_m=(0,)*4 if meters else None)
            self.model.update(self.frame,self.me)
            self.me.update(in_pits=False,lap_dist=400,ir_tyre_m=meters)
            self.model.update(self.frame,self.me)
            wheels,rates=self.model.panel_data(self.frame,self.me)
            self.assertIsNone(rates)
            self.assertIsNone(self.model.estimate())
            self.assertEqual([overlay.tread_label(w) for w in wheels],["100%"]*4)
            self.assertEqual([w["wear_start_km"] for w in wheels],[.4]*4)
            self.assertEqual(self.me["wheels"][0]["wear"],.96)
            self.model.table=[(.005,)*4]
            wheels,_=self.model.panel_data(self.frame,self.me)
            self.assertTrue(all(overlay.tread_label(w).startswith("≈") for w in wheels))
            self.assertFalse(any("wear_start_km" in w for w in wheels))

    def test_slide_and_axle_loads(self):
        def simulate(forward=35,side=0,yaw=0,steer=0,lat=0,long=0,speed=35,seconds=1,**kwargs):
            load=st.IrTyreLoad()
            for step in range(round(20*seconds)+1):
                f=dict(elapsed=step/20,motion=dict(forward=forward,side=side,yaw=yaw),
                       inputs=dict(gear=3,steer=steer,range=900,**kwargs),bobble_accel=(lat,long,9.81))
                load.update(f,dict(speed=speed),5687)
            return load.extra
        self.assertEqual(simulate(),[0]*4)
        self.assertEqual(simulate(brk=.75,abs=True),[0]*4)
        front=simulate(lat=8,yaw=.2,steer=-.23)
        self.assertGreater(min(front[:2]),max(front[2:]))
        self.assertGreater(front[1],front[0])
        rear=simulate(side=-7,yaw=.55)
        self.assertGreater(min(rear[2:]),max(rear[:2]))
        spin=simulate(forward=1,side=34,yaw=2)
        self.assertGreater(min(spin),max(rear))
        self.assertGreater(min(spin),max(simulate(forward=1,side=34,yaw=2,seconds=.5)))
        self.assertGreater(min(spin),max(simulate(forward=1,side=16,yaw=2,speed=16)))
        self.assertGreater(min(simulate(long=-19,brk=1)),0)
        self.assertEqual(simulate(long=-19,seconds=.1),[0]*4)

    def test_per_wheel_slip(self):
        for brk,thr,velocities,index in ((.8,0,(1,25,25,25),0),(0,1,(25,25,25,38),3)):
            load=st.IrTyreLoad()
            for step in range(20):
                load.update(dict(elapsed=step/20,inputs=dict(brk=brk,thr=thr)),
                            dict(speed=25,ir_wheel_speed=velocities),5000)
            self.assertEqual([i for i,x in enumerate(load.extra) if x>0],[index])

    def test_driveline_requires_stable_gear(self):
        def run(rpm,gear,clu,duration,brk=0):
            load=st.IrTyreLoad()
            for step in range(30+duration):
                inp=dict(gear=2,rpm=4000,clu=0,thr=.8)
                if step>=30:
                    inp.update(gear=gear,rpm=rpm,clu=clu,brk=brk)
                load.update(dict(elapsed=step/20,inputs=inp),dict(speed=30,model="Ferrari 296 GT3"),5000)
            return load.extra
        for args in [(5600,2,0,6),(5600,1,0,15),(5600,2,1,20)]:
            self.assertEqual(run(*args),[0]*4)
        for args in [(5600,2,0,20),(1800,2,0,20,.8)]:
            a=run(*args)
            self.assertEqual(a[:2],[0,0])
            self.assertGreater(min(a[2:]),0)

    def test_no_load_in_pits_or_gaps(self):
        load=st.IrTyreLoad()
        for tm,pit in [(1,False),(1,False),(2,False),(2.1,True),(2.3,False)]:
            load.update(dict(elapsed=tm,inputs=dict(gear=3),motion=dict(forward=0,side=40,yaw=2)),
                        dict(speed=40,in_pits=pit),5000)
        self.assertEqual(load.extra,[0]*4)

    def test_pit_calibrates_weighted_distance(self):
        self.drive(5)
        self.model.load.extra=[1.,0.,0.,0.]
        self.wheels()
        wheels,_=self.model.panel_data(self.frame,self.me)
        self.assertAlmostEqual(wheels[0]["wear"],.976)
        self.assertAlmostEqual(self.model.estimate()["pct"][0],97.6)
        self.me.update(in_pits=True,tyre_wear=(.964,.97,.97,.97))
        self.model.update(self.frame,self.me)
        self.model.writer.join()
        for x in self.model.local[-1]:
            self.assertAlmostEqual(x,.006)
        self.assertEqual(self.model.load.extra,[0.]*4)
        self.assertAlmostEqual(self.model.estimate()["pct"][0],96.4)
        self.frame.update(session_start=2)
        self.model.update(self.frame,self.me)
        self.model.reader.join()
        self.assertAlmostEqual(self.model.estimate()["rates"][0],.6)
        self.model.load.extra=[.3]*4
        self.me.update(ir_sets=(2,1,2,1))
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.load.extra,[0.,.3,0.,.3])

    def test_delayed_snapshot(self):
        self.me.update(in_pits=True,ir_sets=(2,1,1,1))
        self.model.update(self.frame,self.me)
        self.me.update(tyre_wear=(.94,)*4)
        self.model.update(self.frame,self.me)
        self.assertEqual(self.model.estimate()["pct"],[100,94,94,94])

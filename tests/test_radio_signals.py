import struct
import unittest
from unittest.mock import patch
import yassno_readers as readers
import yassno_radio as radio
from yassno_radio_events import DrivingEvents, Detector, PitComparison

class SignalTests(unittest.TestCase):
    def setUp(self):
        self.d=DrivingEvents()
        self.me=dict(place=5,player=True,key=1,driver="A",speed=35,laps=1,lap_dist=100,front="Soft",rear="Soft")
        self.frame=dict(kind="RACE",game="rf2",game_phase=5,track_len=4000,cars=[self.me],elapsed=1.)
        self.cfg=dict(radio.DEFAULTS,radio_mode=4,radio_text=True,radio_enabled=True)

    def sample(self,t,v=30,side=0,yaw=0,gear=2,wheels=(),thr=0,brk=0,impact=0):
        self.frame.update(motion=dict(time=t,forward=v,side=side,yaw=yaw,wheels=wheels,
                                      impact=impact,magnitude=300),inputs=dict(gear=gear,thr=thr,brk=brk))
        return self.d.update(self.frame,self.me)

    def test_motion_fields(self):
        buf=bytearray(1888)
        struct.pack_into('<d',buf,12,10)
        struct.pack_into('<3d',buf,184,8,0,-36)
        struct.pack_into('<d',buf,312,2.)
        struct.pack_into('<dd',buf,552,9.9,220.)
        struct.pack_into('<5d',buf,888,100.,0.,4.,0.,-33.)
        buf[1024]=4
        with patch.dict(readers._WHEEL_STATE,base=848):
            m=readers.radio_motion(buf,0)
        self.assertEqual((m['forward'],m['side'],m['yaw'],m['impact'],m['magnitude']),(36,8,2,9.9,220))
        self.assertEqual(m['wheels'][0],(100.,4.,-33.,4))

    def test_iracing_sustained_slide(self):
        self.frame["game"]="iracing"
        for i in range(25):
            self.assertNotIn("damage.spin",self.sample(i*.125,23-i*.9,-15,.82))
        self.assertIn("damage.spin",self.sample(3.125,-4,-10,.7))

    def test_spin_and_no_false_positives(self):
        for i in range(18):
            self.assertFalse(self.sample(i*.15,18,2,1.7))
        self.assertFalse(self.sample(2.7,8,16,2.4))
        self.assertIn('damage.spin',self.sample(2.85,-8,9,2.5))
        self.assertFalse(self.sample(3.,-9,3,2.2))
        for kw in [dict(gear=-1),dict(gear=1)]:
            self.sample(10)
            self.sample(10.2,8,15,2.)
            self.assertFalse(self.sample(11 if kw['gear']==1 else 10.4,-8,9,2.5,**kw))
        self.me['in_pits']=True
        self.assertFalse(self.sample(11.1,-15,4,2.5))

    def test_impact_not_stale(self):
        self.assertFalse(self.sample(10,impact=9.9))
        self.assertIn('damage.collision',self.sample(10.15,impact=10.1))
        self.assertFalse(self.sample(10.3,impact=10.1))
        self.assertFalse(self.sample(10.45,impact=10.4))

    def test_gravel_lock_spin(self):
        for k,w,gas,brake in [('tyres.spin',(165.,18.,-30.,0),.9,0),
                              ('tyres.lock',(0.,-29.,-30.,0),0,.8),
                              ('damage.gravel',(90.,0.,-30.,4),0,0)]:
            result=[]
            for i in range(8):
                result+=self.sample(i*.15,wheels=[w]*4,thr=gas,brk=brake)
            self.assertEqual(result,[k])
        self.assertFalse(self.sample(1.2,wheels=[(0.,0.,0.,0)]*4,brk=.99))

    def test_cut_needs_invalidation(self):
        for invalid in [False,True]:
            for i in range(5):
                self.me.update(off_track=True,lap_invalid=False,lap_dist=100+5*i)
                self.sample(1+i*.15)
            self.me.update(off_track=False,lap_invalid=invalid,lap_dist=130)
            self.assertEqual(self.sample(1.75),['damage.cut'] if invalid else [])

    def test_pit_segment(self):
        for target,expected in [(10,'pit.good'),(4,'pit.bad'),(0,None)]:
            p=PitComparison()
            def tick(t,d,pit,v):
                self.me.update(in_pits=pit,lap_dist=d,speed=v)
                self.frame.update(elapsed=t)
                return p.update(self.frame,self.me,dict(st_pit_loss=target),{})
            for i in range(420):
                tick(1+i*.25,(3900+i*10)%4000,False,40)
            for i in range(60):
                tick(106+i*.25,(100+i*3)%4000,True,0 if 10<i<26 else 15)
            self.assertEqual(tick(121,300,False,24),expected)

    def test_heat_and_weather(self):
        d=Detector()
        self.me.update(wheels=[{'temp':v} for v in (124,110,92,95)])
        self.frame.update(wet=.2,rain=.25)
        d.detect(self.frame,self.me,self.cfg,0)
        self.assertIn('tyres.front_hot',d.detect(self.frame,self.me,self.cfg,2.1))
        self.assertIn('weather.compound',d.detect(self.frame,self.me,self.cfg,6.1))
        self.me.update(front="Wet",rear="Wet")
        d.detect(self.frame,self.me,self.cfg,7.)
        self.assertNotIn('weather.compound',d.conditions)

    def test_spin_reaches_dispatch(self):
        r=radio.TeamRadio()
        r.gate=40
        for t,v,s,y in [(1.,30,0,0),(1.2,10,20,2),(1.4,-10,8,2)]:
            self.sample(t,v,s,y)
            events=r.detector.detect(self.frame,self.me,self.cfg,t)
            r.enqueue(events,self.cfg,t)
            r.dispatch(self.cfg,t)
        self.assertEqual(r.caption[1],'damage.spin')

    def test_start_and_closing(self):
        d=Detector()
        self.me.update(laps=0,place=7,last=100.)
        self.frame.update(game_phase=4)
        d.detect(self.frame,self.me,self.cfg,0)
        self.frame.update(game_phase=5)
        d.detect(self.frame,self.me,self.cfg,1)
        self.me.update(place=5)
        self.assertIn('race.good_start',d.detect(self.frame,self.me,self.cfg,6))
        other=dict(self.me,place=4,key=2,player=False,lap_dist=220)
        self.frame["cars"].append(other)
        d.detect(self.frame,self.me,self.cfg,7)
        other.update(lap_dist=196)
        self.assertIn("rivals.catching",d.detect(self.frame,self.me,self.cfg,12.1))

    def test_safety_requires_car(self):
        d=Detector()
        self.frame.update(game_phase=6)
        self.assertNotIn('flags.safety',d.detect(self.frame,self.me,self.cfg,1))
        self.frame["cars"].append(dict(key=3,cls="PACE",place=0,speed=24))
        self.assertIn('flags.safety',d.detect(self.frame,self.me,self.cfg,2))

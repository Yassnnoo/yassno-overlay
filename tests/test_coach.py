import unittest
from yassno_coach import Practice, Trace, zones, compare


class Coaching(unittest.TestCase):
    def setUp(self):
        self.frame = dict(kind="PRACTICE",track_len=1500,inputs=dict(thr=1,brk=0))
        self.car = dict(laps=1,lap_dist=300,speed=50)
        self.c = Practice()

    def armed(self):
        self.c.ready = True
        self.c.number = self.car["laps"]
        self.c.focus = ((500,700,860),"gas",10)

    def test_adjacent_requires_new_confirmed_loss(self):
        self.armed()
        a = self.c.focus[:2]
        b = ((1000,1110,1250),"brake")
        self.assertEqual(self.c.tick(self.frame,self.car,0,True),"coach.gas")
        self.c.losses = [{a:.4,b:.25}]
        self.assertEqual(self.c.choose({a:.4,b:.25}),b)
        self.car.update(laps=2,lap_dist=800)
        self.armed()
        self.c.samples = []
        self.c.focus = (*b,8.)
        self.c.deltas[b] = (.25,None)
        self.assertIsNone(self.c.tick(self.frame,self.car,29.6,True))
        self.c.deltas[b] = (.19,None)
        self.assertIsNone(self.c.tick(self.frame,self.car,30,True))
        self.c.deltas[b] = (.25,None)
        self.assertIsNone(self.c.tick(self.frame,self.car,30,False))
        self.assertEqual(self.c.tick(self.frame,self.car,30.2,True),"coach.brake")
        self.assertFalse(self.c.extra_tip(a,.4,3))
        self.assertFalse(self.c.extra_tip(b,.4,3))

    def test_reaction_yields_to_corner_and_tip(self):
        self.armed()
        self.assertFalse(self.c.room_for_reaction(self.frame,self.car))
        self.c.zones = [self.c.focus[0]]
        self.c.focus = None
        self.assertFalse(self.c.room_for_reaction(self.frame,self.car))
        self.car["lap_dist"] = 900
        self.assertTrue(self.c.room_for_reaction(self.frame,self.car))

    def test_out_lap_and_pit_return(self):
        for sim in ("rf2","lmu","iracing"):
            self.frame["game"] = sim
            self.assertIsNone(self.c.tick(self.frame,self.car,0,True))
            self.armed()
            self.assertIsNone(self.c.tick(self.frame,dict(self.car,in_pits=True),1,True))
            self.assertIsNone(self.c.tick(self.frame,self.car,2,True))
            self.assertFalse(self.c.ready)
            self.assertIsNone(self.c.focus)

    def test_iracing_test_drive(self):
        self.frame.update(game="iracing",kind="TEST")
        self.assertIsNone(self.c.tick(self.frame,self.car,0,True))
        self.armed()
        self.assertIsNone(self.c.tick(self.frame,dict(self.car,in_pits=True),1,True))
        self.assertIsNone(self.c.tick(self.frame,self.car,2,True))
        self.assertFalse(self.c.ready)
        self.test_limits_apply_to_praise()

    def test_practice_only(self):
        for kind in ("TEST","WARMUP","RACE","QUALIFYING",""):
            self.armed()
            self.assertIsNone(self.c.tick(dict(self.frame,kind=kind),self.car,300,True))

    def test_limits_apply_to_praise(self):
        self.armed()
        self.assertEqual(self.c.tick(self.frame,self.car,1,True),"coach.gas")
        for lap,now in [(2,201),(3,202),(4,245)]:
            self.car["laps"]=lap
            self.c.samples=[]
            self.armed()
            self.c.focus = None
            self.c.praise = ((100,200,300),4.4,.35)
            self.c.samples = [(100+i*25,now-4+i*.5,180,1,0) for i in range(8)]
            self.assertEqual(self.c.tick(self.frame,self.car,now,True),"coach.done" if lap==3 else None)

    @staticmethod
    def samples(early):
        return [(d,d/50+(.32*min(1,max(0,(d-500)/220)) if early else 0),
                 min(240,90+abs(d-700)),float(d>750),float((540 if early else 590)<d<700))
                for d in range(0,1500,5)]

    def test_three_simulators(self):
        for game,kind in (("rf2","PRACTICE"),("lmu","PRACTICE"),("iracing","PRACTICE"),("iracing","TEST")):
            c = Practice()
            tips=[]
            for n in range(6):
                for d,t,v,g,b in self.samples(n>=2):
                    frame=dict(self.frame,game=game,kind=kind,inputs=dict(thr=g,brk=b))
                    car=dict(laps=n,lap_dist=d,speed=v/3.6)
                    key=c.tick(frame,car,n*31+t,True)
                    if key:
                        tips.append((n,key))
            self.assertEqual(tips,[(4,"coach.brake")])

    def test_prior_clean_reference(self):
        self.c.reference = Trace(self.samples(False))
        self.c.samples = self.samples(True)
        self.c.ready = True
        self.c.finish(1500)
        self.assertEqual(self.c.focus[1],"brake")

    def test_repeat_with_clean_lap_between(self):
        for early in (False,True,False,True):
            self.c.ready = True
            self.c.samples = self.samples(early)
            self.c.finish(1500)
        self.assertEqual(self.c.focus[1],"brake")

    def test_praise_without_prior_advice(self):
        for early in (True,False):
            self.c.ready = True
            self.c.samples = self.samples(early)
            self.c.finish(1500)
        self.assertIsNotNone(self.c.praise)
        self.assertIsNone(self.c.focus)
        self.c.number = 1
        self.c.samples = []
        calls = []
        for d,t,v,g,b in self.samples(False):
            k = self.c.tick(self.frame,dict(self.car,lap_dist=d),t,True)
            if k:
                calls.append((k,d))
        self.assertEqual(calls,[("coach.done",840)])
        self.assertAlmostEqual(self.c.card[2],.32)

    def test_no_praise_after_slow_exit(self):
        for early in (True,False):
            self.c.ready = True
            self.c.samples = self.samples(early)
            self.c.finish(1500)
        self.c.number = 1
        self.c.samples = []
        for d,t,v,g,b in self.samples(True):
            self.assertIsNone(self.c.tick(self.frame,dict(self.car,lap_dist=d),t,True))

    def test_turn_card_all_games(self):
        for game in ("iracing","lmu","rf2"):
            self.c = Practice()
            self.armed()
            zone = self.c.focus[0]
            self.c.deltas[zone,"gas"] = (.115,5)
            self.c.resolve_turn = lambda *_: "T3"
            self.assertEqual(self.c.tick(dict(self.frame,game=game),self.car,1,True),"coach.gas")
            self.assertEqual(self.c.card[0],"T3")
            self.assertIn("5 м",self.c.card[1])
            self.assertEqual(self.c.card[2],.115)

    def test_intervening_corner(self):
        self.armed()
        self.c.resolve_turn = lambda *_: None
        self.assertIsNone(self.c.tick(self.frame,self.car,1,True))
        self.assertIsNone(self.c.card)

    def test_distance_delta(self):
        a,b = Trace(self.samples(True)),Trace(self.samples(False))
        z, = zones(b)
        loss,cue,_ = compare(a,b,z)
        self.assertAlmostEqual(loss,.32)
        self.assertEqual(cue,"brake")

    def test_late_braking_and_speed_loss(self):
        ref = Trace(self.samples(False))
        z, = zones(ref)
        for expected in ("earlier","light","carry"):
            points = []
            for d,t,v,g,b in self.samples(False):
                t += .12*min(1,max(0,(d-500)/220))
                if 680<d<720:
                    v -= 10
                if expected=="earlier" and d<=605:
                    b = 0
                if expected=="light" and 640<=d<700:
                    b += .2
                points.append((d,t,v,g,b))
            self.assertEqual(compare(Trace(points),ref,z)[1],expected)

    def test_line_advice_requires_geometry(self):
        import math
        from yassno_coach import line_cue
        def arc(kind):
            rows = []
            for d in range(500,901):
                theta = (d-700)/80
                radius = 80
                if kind=="wide" and d<660:
                    radius-=2
                if kind=="apex":
                    radius += -2 if 660<d<700 else 2 if d>=700 else 0
                rows.append((d,d/40,144,0,0,radius*math.cos(theta),radius*math.sin(theta)))
            return Trace(rows)
        z = (500,700,840)
        self.assertIsNone(line_cue(Trace(self.samples(False)),arc(""),z))
        for kind in ("wide","apex"):
            self.assertEqual(line_cue(arc(kind),arc(""),z),kind)

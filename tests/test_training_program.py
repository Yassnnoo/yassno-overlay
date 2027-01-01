import yassno_radio as radio
import test_coach,unittest
import yassno_coach as coach
from unittest.mock import Mock
def run(game,kind,pack):
 r=radio.TeamRadio()
 r.player.play=Mock()
 cfg=dict(radio.DEFAULTS,radio_enabled=True,radio_mode=2,radio_cat_fuel=False,radio_pack=pack)
 me=dict(player=True,key=1,driver="A",speed=0,in_pits=False,best=30)
 f=dict(game=game,kind=kind,cars=[me],track="Test",session_start=1,game_phase=5,track_len=1500)
 for n,error in enumerate([False,False,True,True,False,False,False,False]):
  for d,t,v,g,b in test_coach.Coaching.samples(error):
   now=10+n*31+t
   me.update(laps=n,lap_dist=d,speed=v/3.6)
   f.update(inputs=dict(thr=g,brk=b),elapsed=now)
   r.tick(cfg,f,None,now)
 return r,[args[0][1] for args in r.player.play.call_args_list if args[0][1].startswith('coach.')]

class TrainingTests(unittest.TestCase):
    def test_all_voices(self):
        for game,kind in [("iracing","TEST"),("iracing","PRACTICE"),("lmu","PRACTICE"),("rf2","PRACTICE")]:
            for pack in ["katya","pro","pizdabol"]:
                with self.subTest(game=game,kind=kind,pack=pack):
                    r,calls = run(game,kind,pack)
                    self.assertEqual(calls,["coach.brake","coach.triple"])
                    tasks = r.coach.result_rows()
                    self.assertEqual(tasks[0]["attempts"],3)
                    self.assertAlmostEqual(tasks[0]["gain"],.32)
                    self.assertTrue(coach.summary_rows(dict(kind=kind,game=game,training_tasks=tasks))[0][-1])

    def test_silence(self):
        for kind in ("QUALIFYING","WARMUP","RACE"):
            r,calls = run("rf2",kind,"pro")
            self.assertFalse(calls)
            self.assertFalse(r.coach.program)

    def test_plan_and_queue(self):
        c = coach.Practice()
        c.incoming = {(n,"gas"):dict(count=n,status="open") for n in (100,450,700,1100)}
        self.assertEqual(len(c.brief()),3)
        lap = coach.Trace(test_coach.Coaching.samples(False))
        c.zones = [(d-70,d,d+70) for d in (100,450,700,1100)]
        c.refs = dict.fromkeys(c.zones,lap)
        c.attach_memory()
        c.assign({(z,"gas"):.22 for z in c.zones},lap)
        self.assertEqual(len(c.program),3)
        first = c.focus[0]
        c.program[first]["done"]=True
        c.focus=None
        c.assign({},lap)
        self.assertNotEqual(c.focus[0],first)

    def test_interruption(self):
        c=coach.Practice()
        for bad in (False,True,True,False,False,True,False):
            c.ready=True
            c.samples=test_coach.Coaching.samples(bad)
            c.finish(1500)
        self.assertEqual(c.streak,1)
        self.assertFalse(c.result_rows()[0]["done"])
        c.reset_run()
        self.assertEqual(c.result_rows()[0]["streak"],0)

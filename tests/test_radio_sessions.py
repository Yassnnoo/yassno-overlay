import unittest
from unittest.mock import Mock
import yassno_radio as radio


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.me = dict(player=True, key=1, driver="A", in_pits=True, speed=0, laps=0)
        self.frame = dict(game="rf2", track="test", session_start=1, kind="QUALIFYING",
                          elapsed=1, cars=[self.me], game_phase=5)
        self.cfg = dict(radio.DEFAULTS, radio_enabled=True, radio_mode=4)
        self.r = radio.TeamRadio()
        self.r.player.play = Mock()

    def tick(self, t):
        self.r.tick(self.cfg, self.frame, Mock(), t)

    def test_practice_slump(self):
        for game,kind in (("lmu","PRACTICE"),("rf2","PRACTICE"),("iracing","PRACTICE"),("iracing","TEST")):
            self.setUp()
            self.frame.update(game=game,kind=kind,inputs=dict(thr=1,steer=0,brk=0))
            self.me.update(best=80,in_pits=False,speed=50)
            self.cfg["radio_cat_fuel"] = False
            calls = []
            for n,last in enumerate((83,83,83,83,83,83,83,82,83,83,83)):
                self.me.update(laps=n,last=last)
                self.tick(85*n+1)
                if self.r.current=="practice.slump":
                    calls.append(n)
            self.assertEqual(calls,[4,10])

    def test_testdrive_record_waits_for_straight(self):
        self.frame.update(kind="TEST",game="iracing",game_phase=4,inputs=dict(thr=1,steer=0))
        self.cfg["radio_cat_fuel"] = False
        self.me.update(best=80,in_pits=False,speed=50)
        self.tick(1)
        self.me.update(laps=1,last=81)
        self.tick(81)
        self.me.update(laps=2,last=79,best=79)
        self.frame["inputs"]["brk"] = .6
        self.tick(160)
        self.assertNotEqual(self.r.current,"lap.personal_best")
        self.frame["inputs"]["brk"] = 0
        self.tick(162)
        self.assertEqual(self.r.current,"lap.personal_best")

    def test_slump_interrupted(self):
        for change in (dict(in_pits=True),dict(off_track=True),dict(local_yellow=True),dict(lap_invalid=True),dict(last=None)):
            self.setUp()
            self.frame.update(kind="PRACTICE",inputs=dict(thr=1,steer=0))
            self.me.update(best=75,in_pits=False,speed=50)
            for n in range(6):
                car=dict(self.me,laps=n,last=78)
                if n==3:
                    car.update(change)
                events=self.r.detector.detect(self.frame,car,self.cfg,n*78)
                self.assertNotIn("practice.slump",events)

    def test_quali(self):
        for pack in ("pizdabol", "katya"):
            self.cfg["radio_pack"] = pack
            self.r = radio.TeamRadio()
            self.r.player.play = Mock()
            self.me.update(in_pits=True, speed=0, finish=0)
            self.frame["in_realtime"] = False
            self.tick(1)
            self.assertEqual(self.r.player.play.call_args.args[1], "qual.start")
            self.frame["in_realtime"] = True
            self.me.update(in_pits=False, speed=20)
            self.tick(2)
            self.me.update(off_track=True, local_yellow=True, in_pits=True)
            self.tick(7)
            self.frame["in_realtime"] = False
            self.tick(8)
            self.frame["in_realtime"] = True
            self.me.update(in_pits=False)
            self.tick(10)
            self.frame["in_realtime"] = False
            self.me.update(finish=1)
            self.tick(20)
            self.tick(25)
            self.assertEqual([a.args[1] for a in self.r.player.play.call_args_list],
                             ["qual.start", "qual.end"])

    def test_iracing_test_drive(self):
        c = self.r.calls
        self.frame.update(game="iracing",kind="TEST")
        self.me.update(in_pits=False,speed=30)
        c.update(self.frame,self.me)
        self.assertEqual([i for i in range(1,8) if c.practice(["damage.spin"],None)], [1,4,7])
        self.me["wheels"] = [dict(temp=34,live_surface=False)]*4
        for now in range(10):
            self.assertNotIn("tyres.cold",self.r.detector.detect(self.frame,self.me,self.cfg,now))

    def test_practice(self):
        c = self.r.calls
        self.frame["kind"] = "PRACTICE"
        def detect(*events):
            return c.practice(events, c.update(self.frame, self.me))
        self.assertEqual(detect("reactions.hello"), [])
        self.me.update(in_pits=False, speed=30)
        self.assertEqual(detect("pit.exit"), ["practice.hello"])
        for i in range(1, 7):
            for key in ("damage.collision", "damage.off", "damage.spin", "tyres.lock"):
                self.assertEqual(detect(key), [key] if i % 3 == 0 else [])
            self.me["in_pits"] = True
            detect()
            self.r.reset()
            self.me["in_pits"] = False
            self.assertEqual(detect("pit.exit", "reactions.hello", "jokes.straight"), [])
        self.frame["session_start"] += 1
        self.assertEqual(detect(), ["practice.hello"])
        self.assertFalse(c.counts)

    def test_practice_greets_once_in_pit_box(self):
        for pack in ("katya", "pizdabol"):
            self.r = radio.TeamRadio()
            self.r.player.play = Mock()
            self.cfg.update(radio_pack=pack, radio_cat_fuel=False)
            self.me.update(garage=True, pit_state=4, in_pits=True, speed=0)
            self.frame.update(kind="PRACTICE", in_realtime=False)
            self.tick(1)
            self.r.player.play.assert_not_called()
            for t in (2, 10):
                self.frame.update(in_realtime=True)
                self.tick(t)
                self.frame.update(in_realtime=False)
                self.tick(t+1)
            self.assertEqual([a.args[1] for a in self.r.player.play.call_args_list], ["practice.hello"])

    def test_gate_and_urgent(self):
        self.r.enqueue(["lap.personal_best"], self.cfg, 1)
        self.r.dispatch(self.cfg, 1)
        self.assertEqual(self.r.gate, 13)
        self.r.enqueue(["flags.red"], self.cfg, 2)
        self.r.dispatch(self.cfg, 2)
        self.assertEqual(self.r.current, "flags.red")
        self.assertEqual(self.r.gate, 13)

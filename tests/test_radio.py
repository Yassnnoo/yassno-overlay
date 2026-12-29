"""Radio behaviour on telemetry snapshots. Never use live profiles, devices or packs."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import json
import wave
import zipfile

import yassno_overlay as overlay
import yassno_radio as radio
import yassno_radio_packs as packs
from yassno_radio_events import Detector


class RadioTests(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(radio.DEFAULTS, radio_enabled=True, radio_text=True, bobble=False)
        self.frame = overlay.make_demo_source()()
        self.me = next(c for c in self.frame["cars"] if c.get("player"))
        self.me.update(laps=1, best=100., last=100., place=4, garage=False, in_pits=False,
                       pit_state=0, speed=62., wheels=[], finish=0, pitstops=0, penalties=0, lap_invalid=False)
        self.frame.update(game_phase=5, kind="RACE", max_laps=69, game="rf2", rain=0., yellow=0,
                          cars=[self.me], elapsed=10, session_start=8, inputs={"steer":0,"brk":0},aero={})
        self.detector = Detector()

    def detect(self, now, fuel=None, plan=None):
        return self.detector.detect(self.frame, self.me, self.cfg, now, fuel, plan)

    def test_sims(self):
        for game in ("rf2", "lmu", "iracing"):
            r = radio.TeamRadio()
            self.frame.update(game=game, kind="PRACTICE",rain=0.)
            r.tick(self.cfg, self.frame, overlay.fuel_calc, 1)
            self.frame.update(rain=.15)
            r.tick(self.cfg, self.frame, overlay.fuel_calc, 2)
            self.assertEqual(r.caption[1],"weather.rain_start",game)
            r.tick(self.cfg,self.frame,overlay.fuel_calc,3)
            self.assertFalse(r.pending)
            self.assertFalse(r.player.busy)
            self.frame.update(session_start=9,rain=0.)
            r.tick(self.cfg,self.frame,overlay.fuel_calc,3.2)
            self.assertFalse(r.pending)
            self.assertFalse(r.caption)
            self.frame["session_start"]=8
            r.tick(self.cfg,None,overlay.fuel_calc,4)
            self.assertIsNone(r.session)

    def test_strategy_and_measured_channels(self):
        from types import SimpleNamespace
        plan = SimpleNamespace(plan={"stops":[[5,20.]]})
        self.assertIn("strategy.window", self.detect(1,plan=plan))
        self.assertFalse(self.detect(2,{"n":1,"laps_fuel":.2}))
        self.me.update(laps=2)
        events = self.detect(3,{"n":3,"laps_fuel":.2},plan)
        self.assertIn("fuel.critical",events)
        self.assertIn("strategy.reminder",events)
        self.me.update(laps=4,lap_dist=self.frame["track_len"]*.8)
        self.assertIn("pit.box",self.detect(5,plan=plan))
        self.frame.update(aero={"puncture":True})
        self.me.update(local_yellow=True)
        events=self.detect(6)
        self.assertIn("flags.yellow",events)
        self.assertIn("tyres.puncture",events)
        self.assertNotIn("tyres.puncture",self.detect(7))
        self.me.update(in_pits=True,speed=27)
        self.assertNotIn("pit.speed",self.detect(8))
        self.frame["pit_limit"]=20
        self.assertIn("pit.speed",self.detect(9))

    def test_demo_best_lap_and_session_edges(self):
        self.detect(0.)
        self.me.update(laps=2)
        self.detect(2.)
        self.me.update(laps=3,best=99,last=99)
        self.assertIn("lap.personal_best", self.detect(4.))
        self.assertNotIn("lap.personal_best", self.detect(5.))
        self.me.update(garage=True, in_pits=True)
        self.detect(6.)
        self.me.update(laps=4,best=95,last=95)
        self.assertNotIn("lap.personal_best",self.detect(7.))

    def test_queue_and_controls(self):
        r = radio.TeamRadio()
        cfg = {**self.cfg,"radio_mode":4}
        r.detector.quiet = True
        r.enqueue(["jokes.straight"],cfg,10.)
        r.dispatch(cfg,10.)
        self.assertEqual(r.current,"jokes.straight")
        r.player.busy=True
        r.enqueue(["fuel.critical","lap.personal_best"],cfg,11.)
        r.dispatch(cfg,11.)
        self.assertTrue(r.player.cancel.is_set())
        r.player.busy=False
        r.dispatch(cfg,11.1)
        self.assertEqual(r.current,"fuel.critical")
        r.enqueue(["fuel.critical"],cfg,12.)
        self.assertNotIn("fuel.critical",r.pending)
        r.dispatch(cfg,55.)
        self.assertFalse(r.pending)
        r.control("mute")
        self.assertTrue(r.muted)
        r.control("mute")
        self.assertFalse(r.muted)
        r.last=r.current
        r.player.last=object()
        r.control("repeat")
        self.assertIn("repeat",r.pending)
        r.reset()
        self.assertIsNone(r.player.last)
        self.assertFalse(r.pending)
        self.assertEqual(radio.button("1:4"),(1,4))
        self.assertIsNone(radio.button("1:45"))
        self.assertIsNone(radio.button(""))

    def test_modes_categories_and_independent_captions(self):
        r=radio.TeamRadio()
        r.enqueue(list(radio.EVENTS),{**self.cfg,"radio_mode":0,"radio_cat_tyres":False},2.)
        self.assertTrue(r.pending)
        self.assertTrue(all(radio.EVENTS[k].priority==1 and not k.startswith("tyres.") for k in r.pending))
        self.assertEqual(set(range(5)),{evt.mode for evt in radio.EVENTS.values()})
        r.dispatch(self.cfg, 2.)
        self.assertIsNotNone(r.caption)
        self.assertFalse(r.player.busy)
        r.reset()
        self.assertIsNone(r.caption)

    def test_local_zip_and_audio(self):
        with tempfile.TemporaryDirectory() as work, patch.object(packs,"voices_dir",return_value=Path(work)/"voices"):
            root=Path(work)
            pack_id="test-radio"
            labels=["weather/rain_01.wav","weather/rain_02.wav"]
            for name in labels:
                path=root/name
                path.parent.mkdir(exist_ok=True)
                with wave.open(str(path),"wb") as w:
                    w.setparams((1,2,48000,0,"NONE",""))
                    w.writeframes(bytes(3200))
            manifest=dict(id=pack_id,name="test",language="ru",description="test",author="test",
                          version="1",explicit=True,radio_processed=True,preview=labels[0],
                          events={"weather.rain_start":labels})
            archive=root/"voice.zip"
            with zipfile.ZipFile(archive,"w") as z:
                z.writestr("a/manifest.json",json.dumps(manifest))
                for filename in labels:
                    z.write(root/filename,"a/"+filename)
            self.assertEqual(packs.import_pack(archive),pack_id)
            with self.assertRaises(ValueError):
                packs.import_pack(archive)
            with zipfile.ZipFile(archive,"a") as z:
                z.writestr("a/../outside.wav",b"bad")
            with self.assertRaises(ValueError):
                packs.import_pack(archive)
            lib=packs.Library()
            self.cfg["radio_pack"]=pack_id
            key="weather.rain_start"
            self.assertIsNone(lib.choose(self.cfg,key))
            self.cfg["radio_explicit"]=True
            first=lib.choose(self.cfg,key)
            second=lib.choose(self.cfg,key)
            self.assertNotEqual(first,second)
            self.assertTrue(first.processed)
            first.path.unlink()
            self.assertEqual(lib.choose(self.cfg,key),second)
            self.assertIsNone(lib.choose(self.cfg,"lap.sector"))
            with patch.object(radio.audio,"play_pcm") as play, patch.object(radio.audio,"prepare",return_value=bytes(256)) as fx:
                radio.audio.listen(second.path,{**self.cfg,"radio_fx":True},threading.Event(),second.processed)
                self.assertFalse(fx.call_args.args[3])
                play.assert_called_once()
            self.assertTrue(packs.inspect_pack(packs.read_pack(packs.voices_dir()/pack_id),True)[1])

import unittest
from unittest.mock import patch, Mock

import yassno_debrief as db
import yassno_radio as radio
import yassno_launcher as launcher


class Ready(unittest.TestCase):
    def test_session_votes_and_progress(self):
        def sample(t):
            return dict(kind="PRACTICE",pilot_turns=[[100,"gas"],[300,"gas"]],
                        laps=[dict(time=t,lap=i) for i in range(1,5)]+[dict(time=180,lap=5,pit=True)])
        a,b = sample(88),sample(90)
        self.assertNotIn("word",db.training_trend([a],500))
        trend = db.training_trend([a,b],500)
        self.assertEqual((trend["word"],trend["delta"]),("traingas",-2))
        a.update(kind="QUALIFYING")
        self.assertNotIn("word",db.training_trend([a,b],500))
        a.update(kind="TEST",game="iracing")
        fixed = dict(kind="PRACTICE",pilot_turns=[[d,"gas","done",d-20,d+20,5,.3] for d in (100,300)])
        self.assertNotIn("word",db.training_trend([fixed,a,b],500))

    def test_opening(self):
        for game in launcher.GAMES:
            for voice in ("katya","pro","pizdabol"):
                team = radio.TeamRadio()
                team.player.play = Mock()
                cfg = dict(radio.DEFAULTS,radio_enabled=True,radio_mode=4,radio_pack=voice)
                me = dict(player=True,key=1,driver="A",speed=15,laps=0,in_pits=True)
                frame = dict(game=game,kind="PRACTICE",track="Test",session_start=1,elapsed=1,
                             cars=[me],game_phase=5,in_realtime=True)
                def load(coach,*args):
                    coach.trend = dict(word="trainline",label="Повороты",count=2,cue="wide")
                with patch.object(radio.coach.Practice,"load_memory",load):
                    for t in (1,2,3):
                        team.tick(cfg,frame,Mock(**{"compute.return_value":None}),t)
                team.player.play.assert_called_once_with(cfg,"practice.hello",words=("trainline",))

    def test_startup(self):
        with patch("yassno_ets2.wheel_connected",return_value=False), patch("yassno_radio_audio.outputs",return_value=[]), \
             patch("yassno_radio_packs.ensure_voice",side_effect=OSError()), patch.object(launcher,"rf2_plugin_state",return_value=(False,False)):
            cfg = dict(radio_enabled=True,radio_device="Lost",radio_contact="1:2")
            for game in launcher.GAMES:
                msg = launcher.startup_checks(game,cfg,"test")
                for word in ("руль","звук","голоса"):
                    self.assertIn(word,msg)
                self.assertEqual("плагин" in msg,game=="rf2")
            self.assertFalse(launcher.startup_checks("lmu",{}))

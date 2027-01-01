import unittest
from unittest.mock import Mock,patch
import yassno_readers as readers
import yassno_intel as intel
import yassno_radio as radio


class Weather(unittest.TestCase):
    def setUp(self):
        self.me=dict(player=True,key=1,driver="Pilot",laps=5,speed=40,front="Soft",rear="Soft",lap_dist=0)
        self.f=dict(kind="RACE",game_phase=5,elapsed=0,wet=.65,rain=.33,track_temp=31.,cars=[self.me],track_len=4000)
        self.fuel=dict(n=5,avg=2.,fuel=21.,cap=32.,left=8)
        self.w=intel.WeatherWindow()

    def run_for(self,n):
        for i in range(n):
            self.w.update(self.f,self.me)
            self.f["elapsed"]+=1

    def plan(self,**kwargs):
        return intel.auto_plan(self.f,self.me,dict(self.fuel,weather=self.w.current,**kwargs),None)

    def test_dry_wet(self):
        for g in ("lmu","rf2","iracing"):
            self.setUp()
            self.f.update(game=g)
            if g=="iracing":
                self.me.update(front="",rear="",ir_tyre_name="Hard",ir_has_wet=True)
            self.run_for(30)
            self.assertIsNone(self.plan()["target"])
            self.run_for(1)
            p=self.plan()
            self.assertEqual((p["target"],p["switch"]),(6,"wettyres"))
            self.assertIsNone(self.plan(left=2)["target"])
            self.f["aero"]=dict(puncture=True)
            self.assertEqual(self.plan()["reason"],"Прокол")
            self.f.pop("aero")
            self.me.update(front="Wet",rear="Wet")
            if g=="iracing":
                self.me.update(ir_tyre_name="Wet")
            self.run_for(2)
            self.assertNotIn("switch",self.w.current)
            self.f.update(wet=.02,rain=0,track_temp=35)
            self.run_for(60)
            self.assertNotIn("switch",self.w.current)
            self.assertAlmostEqual(self.w.current["temp_delta"],4)
            self.run_for(1)
            self.assertEqual(self.plan(fuel=7)["switch"],"drytyres")
            self.f["safety_flag"]=True
            self.run_for(1)
            self.assertNotIn("switch",self.w.current)

    def test_invalid(self):
        for field in [dict(weather_valid=False),dict(rain=None),dict(wet=float("nan")),dict(game_phase=6)]:
            self.setUp()
            self.f.update(field)
            self.run_for(100)
            self.assertNotIn("switch",self.w.current)
        self.setUp()
        self.me.update(front="unknown",rear="")
        self.run_for(50)
        self.assertIn("note",self.w.current)
        self.assertIsNone(self.plan()["switch"])
        self.me.update(front="dry",rear="dry")
        self.f["elapsed"]=500
        self.run_for(1)
        self.assertNotIn("switch",self.w.current)

    def test_ir(self):
        yaml='DriverInfo:\n DriverTires:\n - TireIndex: 2\n   TireCompoundType: "Hard"\n - TireIndex: 4\n   TireCompoundType: "Wet"\n Drivers:\n'
        self.assertEqual(readers.parse_ir_session(yaml)["tyre_names"],{2:"Hard",4:"Wet"})

    def test_fade(self):
        self.f.update(rain=0,wet=0)
        report=dict(grade="высокая",fade=.9)
        self.assertEqual(self.plan(fuel=7,tyre_report=report)["target"],7)
        self.assertEqual(self.plan(fuel=7,tyre_report=report,left=18)["target"],8)
        report["grade"]="низкая"
        self.assertEqual(self.plan(fuel=7,tyre_report=report)["target"],8)

    def test_calls(self):
        for game in ("iracing","rf2","lmu"):
            for pack in radio.WEATHER_LINES:
                for dry in (False,True):
                    self.setUp()
                    self.f.update(game=game)
                    if dry:
                        self.f.update(rain=0,wet=0)
                        self.me.update(front="Wet",rear="Wet")
                    self.run_for(65)
                    r=radio.TeamRadio()
                    r.weather=self.w
                    r.player=Mock(busy=False,last=None)
                    r.detector.detect=Mock(return_value=[])
                    r.plan.refresh=Mock()
                    r.session=intel.session_key(self.f)+(1,"Pilot")
                    cfg=dict(radio.DEFAULTS,radio_pack=pack,radio_enabled=True,radio_cat_pit=False,radio_cat_fuel=False)
                    with patch("pathlib.Path.is_file",return_value=True):
                        r.tick(cfg,self.f,None,100)
                        self.assertEqual(r.caption[2],radio.WEATHER_LINES[pack][int(dry)])
                        r.player.play.assert_called_once()
                        r.caption=None
                        self.assertFalse(r.weather_event(cfg,self.f,self.me,300))

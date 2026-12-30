import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import yassno_debrief as db
import yassno_overlay as overlay
import yassno_radio as radio


def record(game,kind="PRACTICE",pace=90,**changes):
    data=dict(game=game,kind=kind,track="Road",track_len=4000,driver="Pilot",model="GT",
              laps=[dict(lap=i,time=pace,fuel_used=2,tyre_used=[.03,.02,.01,.01]) for i in range(1,9)])
    data.update(changes)
    return data


class Pilot(unittest.TestCase):
    def test_isolation(self):
        for game in ("rf2","lmu","iracing"):
            data=record(game,track_config="A")
            sessions=[data,record(game,"QUALIFYING",70),record(game,"RACE",78,driver="Other"),
                      record(game,"RACE",65,model="GT2"),record(game,"RACE",65,track_config="B"),
                      record(game,"RACE",65,track_len=4100),record("lmu" if game!="lmu" else "rf2","RACE",65)]
            p=db.pilot_memory(sessions,data)
            self.assertEqual((p["pace"],p["sessions"],p["longest"]),(90,1,7))
            self.assertEqual("wear" in p,game!="iracing")
            sessions.append(record(game,"RACE",95,track_config="A"))
            self.assertEqual(db.pilot_memory(sessions,data)["pace"],95)

    def test_exclusions(self):
        d=record("rf2",pilot_turns=[[517,"gas"]])
        for r,k in zip(d["laps"][1:],("off","pit","invalid","yellow","partial","close")):
            r[k]=8
        profile=db.pilot_memory([d],d)
        self.assertNotIn("pace",profile)
        self.assertEqual(profile["turn"],((500,"gas"),1))
        self.assertEqual(db.pilot_memory([],d),{})

    def test_grid(self):
        for game in ("rf2","lmu","iracing"):
            me=dict(player=True,key=1,driver="Pilot",fuel=32,laps=0,speed=0)
            frame=dict(game=game,kind="RACE",game_phase=2,cars=[me])
            r=radio.TeamRadio()
            r.session=(1,)
            win=object.__new__(overlay.EngineerWindow)
            live=NS(pilot=dict(source="practice",count=4,pace=104.8,burn=2),
                    snapshot=lambda *args: ({},{},{}))
            m=NS(cfg=dict(radio_text=True),radio=r,live_engineer=live,hid=lambda k:False)
            win.main=NS(_m=m)
            with patch.object(r.player,"play") as play:
                win.update_contact(frame,1)
                self.assertEqual(r.contact.mode,"grid")
                self.assertEqual(win.detail(r.contact,frame,me)[1],"БРИФИНГ")
                win.update_contact(frame,12)
                self.assertNotEqual(r.contact.mode,"grid")
                play.assert_not_called()
            for flag in (dict(game_phase=4),dict(game_phase=5),dict(kind="TEST"),dict(start_light=1)):
                self.assertFalse(radio.grid_open(dict(frame,**flag),me))
            self.assertFalse(radio.grid_open(frame,dict(me,speed=25)))
            self.assertEqual(radio.briefing(live.pilot,me,{})[1],("pace1","40","5","|","fuel","16","laps5"))
            self.assertEqual(radio.briefing(live.pilot,me,dict(stops=[[23,21]]))[1][-3:],("offer","20","3"))

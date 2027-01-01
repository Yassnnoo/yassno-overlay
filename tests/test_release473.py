import unittest
from unittest.mock import Mock, patch

import yassno_debrief as db
import yassno_intel as intel
import yassno_launcher as l
import yassno_overlay as o


class Release473(unittest.TestCase):
    def outing(self,game):
        return dict(game=game, kind="PRACTICE", driver="Me", model="GT", track="A",track_len=4000,
                    laps=[dict(lap=i,time=90.,fuel_used=2.) for i in range(1,6)])

    def test_brief(self):
        for game in l.GAMES:
            d=self.outing(game)
            with patch.object(intel,"active_plan",return_value={}):
                self.assertIn("2.00",l.race_brief(d)[1][1])
                current=dict(d,laps=[dict(lap=2,time=89.,pit=True,fuel_used=50)])
                self.assertIn("2.00",l.race_brief(current,[d])[1][1])
                for other in (dict(d,model="Different"),dict(d,track_config="short"),dict(d,driver="Other")):
                    self.assertIn("Нужны",l.race_brief(current,[other])[1][1])
            with patch.object(intel,"active_plan",return_value=dict(stops=[[15,25]],laps=30,reserve=3)):
                self.assertIn("15",l.race_brief(d)[1][1])

    def test_layout(self):
        for game in l.GAMES:
            ov=o.Overlay.__new__(o.Overlay)
            ov.cfg=dict(layout_mode="car",x=55,y=20,tyres=True,radio_enabled=True)
            ov.root=Mock()
            ov.root.winfo_x.return_value=55
            ov.root.winfo_y.return_value=20
            ov.subs=[]
            ov.sync_ui=Mock()
            me=dict(player=True,model="First")
            frame=dict(game=game,cars=[me])
            def switch(model):
                me["model"]=model
                ov._next_car_layout=0
                ov.check_layout(frame)
            switch("First")
            switch("Second")
            ov.cfg.update(tyres=False,radio_enabled=False)
            switch("First")
            self.assertTrue(ov.cfg["tyres"])
            self.assertFalse(ov.cfg["radio_enabled"])
            switch("Second")
            self.assertFalse(ov.cfg["tyres"])
            self.assertEqual(len(list(l.editable_layouts(ov.cfg,"car"))),1)
            self.assertFalse(list(l.editable_layouts(ov.cfg,"off")))
            self.assertIsNone(ov.layout_cat(dict(frame,teammate_driving=True)))
        self.assertEqual(intel.car_layout("rf2",dict(vehicle="#27 Pilot",driver="Pilot",cls="Ferrari")),"car:rf2:ferrari #27")

    def test_rivals(self):
        for game in l.GAMES:
            current=self.outing(game)
            car=dict(driver="Someone",cls="GT",driver_id="" if game=="rf2" else "456",
                     laps=[[i,89,29,30,30,False] for i in range(2,7)])
            uid=intel.rival_key(car,game)
            fight={"uid":uid,"lap":3,"side":"attack","pass":True}
            races=[dict(current,track="B",kind="RACE",started=str(i),drivers={"2":car},duels=[fight]) for i in range(2)]
            profile=db.pilot_memory([current,*races,*races],current)
            prior=profile["familiar"][uid]
            self.assertEqual(prior["races"],2)
            self.assertEqual(intel.duel_tip(prior,"attack"),"rematch")
            self.assertNotIn("Темп",db.familiar_rows(profile)[0][1])
            self.assertFalse(db.pilot_memory([current,dict(races[0],driver="Other")],current)["familiar"])
            self.assertFalse(db.familiar_rivals([("1","B",{"2":car,"3":car},[fight])],game))
            local=db.pilot_memory([current,dict(races[0],track="A")],current)
            self.assertIn("1:29",db.familiar_rows(local)[0][1])

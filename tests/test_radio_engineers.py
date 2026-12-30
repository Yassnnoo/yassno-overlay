import sys,unittest,tkinter as tk
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import yassno_overlay as ov
import yassno_radio as radio
import yassno_radio_ui as ui
import yassno_launcher as launcher

class Engineers(unittest.TestCase):
    def test_portraits(self):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        c=tk.Canvas(root)
        panel=SimpleNamespace(canvas=c,PW=520,PH=320,v={"radio_enabled":tk.BooleanVar(root)})
        self.assertEqual(len(ui.CREW),7)
        for i in range(len(ui.CREW)):
            c.delete("all")
            panel._crew_index=i
            ui.preview_crew(panel,"white","grey","orange")
            self.assertEqual(len(c._crew_images),len(ui.CREW)+1)
            self.assertTrue(any(c.itemcget(o,'text').split()==ui.CREW[i][1].split() for o in c.find_all() if c.type(o)=='text'))
        self.assertIn("radio_enabled",launcher.ProfilePanel.ELEM_POS)
        self.assertIn("radio_enabled",ov.ELEMENTS)

    def test_pro(self):
        self.assertEqual(ui.crew_name("pro"),"Профессионал")
        self.assertIn("pro",ui.packs.CATALOG)
        folder=Path("pro/numbers415")
        for words, expected in [
            ("tank 30 2 liters2 | fuel 12 laps5","litreLabel 30 2 | fuel 12"),
            ("ahead 20 one sec1","front 20 1"),
            ("rear2 two sec2","rear 2"),
            ("wearEstimate 90 percent5","wearEstimate 90"),
            ("box 3 laps2 | fill 40 liters5","until 3 | fill 40"),
            ("position 1 | racegain","position 1 | racegain")]:
            self.assertEqual(radio.recorded_answer(folder,words.split()),tuple(expected.split()))
        player=radio.Player()
        player.last_pack="katya"
        player.last=object()
        player.play(dict(radio_pack="pro"),"race.win",repeat=True)
        self.assertIsNone(player.last)

    def test_caption(self):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        ov.ScaledMain._cache.clear()
        self.addCleanup(ov.ScaledMain._cache.clear)
        m=SimpleNamespace(root=root,locked=True,rounded=False,family="Segoe UI",
            cfg=dict(font=13,alpha=0.94,radio_x=0,radio_y=0,bobble=False,radio_enabled=True),
            radio=radio.TeamRadio(),hid=lambda key:False,op=lambda key,val:val)
        m.apply_op=lambda top,canvas,hidden,alpha:ov.Overlay.apply_op(m,top,canvas,hidden,alpha)
        w=ov.EngineerWindow(m)
        w.tick({},1)
        self.assertFalse(w.canvas.back_want)
        m.radio.caption=(2,"pit.box","В боксы!")
        w.tick({},2)
        self.assertTrue(w.canvas.back_want)
        self.assertTrue(any(w.canvas.itemcget(o,'text')=="В боксы!" for o in w.canvas.find_all() if w.canvas.type(o)=='text'))
        m.radio.caption=None
        w.tick({},3)
        self.assertFalse(w.canvas.back_want)

import hashlib
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

import yassno_native_map as native
import yassno_overlay as overlay


class NativePanels(unittest.TestCase):
    @patch.object(overlay, "screen_bounds", return_value=(0,-1440,3440,2880))
    def test_tyres_restore_stretched_position(self, bounds):
        cfg = dict(tyres_x=1110, tyres_y=1250, sx_tyres=.749, sy_tyres=.4)
        panel = object.__new__(overlay.TyresWindow)
        panel.main = Mock(cfg=cfg)
        panel.top, panel.canvas = Mock(), Mock()
        panel.width, panel.height = 342, 420
        size = dict(width=342,height=420)
        panel.canvas.cget.side_effect = size.get
        panel.canvas.config.side_effect = lambda **kw: size.update(kw)
        overlay.stretch_apply(panel.canvas,cfg,"tyres",342,420,False)
        panel.fit_on_screen()
        panel.top.geometry.assert_not_called()
        self.assertEqual(cfg["tyres_y"],1250)
        cfg.update(tyres_x=3350,tyres_y=1320)
        panel.fit_on_screen()
        panel.top.geometry.assert_called_once_with("+3184+1272")
        cfg.update(sx_tyres=2,sy_tyres=1.5)
        overlay.stretch_apply(panel.canvas,cfg,"tyres",342,420,False)
        panel.fit_on_screen()
        panel.top.geometry.assert_called_with("+2756+810")

    def test_renderer_matches(self):
        path = Path(native.__file__).parent/native.RENDERER_FILE
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),native._RENDERER_SHA256)

    def test_scaled_pedals_packet(self):
        rec = overlay._PanelRec()
        rec.scale = (1,.747)
        hist = [(10.,1.,0.,.25,False,0),(11.,0.,1.,0.,True,0)]
        rec.create_graph(4,110,60,45,20,10,hist,colors=("#00ff00","#ff0000","#ff9900","#0000ff"))
        host = native.NativeMap.__new__(native.NativeMap)
        host._queue = Mock()
        host.submit_panel(overlay.PedalsWindow.NATIVE_PANEL,(30,30),(250,75),255,rec,(),255)
        _,_,packed,_,_,frame = host._queue.call_args.args[0]
        self.assertEqual(packed,250|(75<<16)|(8<<27))
        self.assertEqual(frame[:9],struct.pack("<Bff",12,1,.747))
        self.assertEqual(frame[9],10)
        self.assertEqual(frame[-17:],struct.pack("<4f?",1.,0.,1.,0.,True))

    def test_arc_and_light(self):
        rec = overlay._PanelRec()
        rec.create_arc(0,0,50,50,start=225,extent=-170,style="arc",outline="#ffffff",width=3)
        rec.create_glow(10,12,"#ff0000",bytes([0,255]),bytes([255,0]))
        host = native.NativeMap.__new__(native.NativeMap)
        frame = host.encode(rec.ops,strict=True)
        self.assertEqual(frame[0],7)
        self.assertEqual(struct.unpack_from("<ff",frame,31),(225.,-170.))
        self.assertEqual(frame[39],11)
        self.assertEqual(frame[-4:],bytes([0,255,255,0]))

    def test_new_channels(self):
        classes = (overlay.PedalsWindow,overlay.SpeedoWindow,overlay.DeltaWindow,overlay.RadarWindow)
        self.assertEqual([w.NATIVE_PANEL for w in classes],[8,9,10,11])

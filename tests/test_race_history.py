import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

import yassno_strategy as sim
import yassno_intel as intel


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.me = dict(model="GT",laps=0,lap_dist=0)
        self.frame = dict(track="Ring",track_len=4000,kind="RACE",max_laps=20)
        self.data = dict(fuel=13,cap=30,n=0)
        for i,game in enumerate(sim.GAMES):
            rows = [dict(lap=j,time=90,fuel_used=i+2) for j in range(1,6)]
            (self.root/(game+".json")).write_text(json.dumps(dict(self.frame,game=game,model="GT",laps=rows)))

    def test_scoped_start_and_handoff(self):
        for i,game in enumerate(sim.GAMES):
            frame = dict(self.frame,game=game)
            key = intel.identity(frame,self.me)
            history = sim.race_history(self.root,key,self.root)
            data = self.data.copy()
            sim.seed_history(frame,self.me,data,None,history)
            self.assertEqual(data["avg"],i+2)
            plan = intel.auto_plan(frame,self.me,data,None)
            self.assertEqual(plan["history"],5)
            self.assertEqual(plan["target"],int(13/(i+2)-.5))
            live = dict(self.data,n=3,avg=1.5)
            sim.seed_history(frame,self.me,live,None,history)
            self.assertEqual(live["avg"],1.5)
            self.assertNotIn("history",live)
            self.assertFalse(sim.race_history(self.root,(game,"GT","Ring · 4300 м"),self.root))

    def test_ibt(self):
        path = self.root/"test.ibt"
        fields = ["Lap","LapDistPct","SessionTime","FuelLevel","OnPitRoad","PlayerCarMyIncidentCount"]
        base = 144+144*len(fields)+16
        buf = bytearray(base)
        struct.pack_into("<10i",buf,0,2,1,10,0,16,base-16,len(fields),144,1,32)
        struct.pack_into("<i",buf,52,base)
        struct.pack_into("<i",buf,140,902)
        for j,k in enumerate(fields):
            struct.pack_into("<iii4x32s",buf,144+144*j,2 if j in (0,4,5) else 4,j*4,1,k.encode())
        for i in range(-1,901):
            buf.extend(struct.pack("<ifffii8x",2+i//300,(i%300)/300,10+i/10,50-i/100,0,int(i>450)))
        path.write_bytes(buf)
        info = dict(track="Ring",track_len=4000,me=0,drivers={0:dict(short="GT")})
        with patch("yassno_readers.parse_ir_session",return_value=info):
            data = sim.ibt_record(path)
            clean = sim.stats_session(data).laps
            self.assertEqual([x.lap for x in clean],[2,4])
            self.assertAlmostEqual(clean[0].burn,3)
            self.assertAlmostEqual(clean[0].pace,30)
            self.assertEqual(len(sim.with_ibt([("saved",data)],self.root)),1)
            path.write_bytes(buf[:-100])
            self.assertIsNone(sim.ibt_record(path))

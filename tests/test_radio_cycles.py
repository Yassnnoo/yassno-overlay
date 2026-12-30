import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import yassno_radio_packs as packs


class CycleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        mock = patch.object(packs,'voices_dir',return_value=root)
        mock.start()
        self.addCleanup(mock.stop)
        self.cfg = dict(radio_pack='test',radio_explicit=True)
        self.key = 'rivals.pass'
        folder = root/'test'
        folder.mkdir()
        entries = [dict(file=f'{i}.wav',explicit=i==3) for i in range(4)]
        for row in entries:
            (folder/row['file']).touch()
        meta = dict(id='test',name='Test',language='ru',version='1',description='Test',
                    author='test',explicit=False,radio_processed=True,preview='0.wav',
                    events={self.key:entries})
        (folder/'manifest.json').write_text(json.dumps(meta))
        self.pack = packs.read_pack(folder)
        self.file = root/'test.history.json'

    def test_cycles_across_restarts(self):
        packs.save_preferences(self.pack,{'1.wav':'star'})
        last = None
        for _ in range(10):
            batch = [packs.Library().choose(self.cfg,self.key).path for i in range(4)]
            self.assertNotEqual(batch[0],last)
            self.assertEqual(len(set(batch)),4)
            last = batch[-1]

    def test_filters_and_cancellation(self):
        lib = packs.Library()
        lib.choose(self.cfg,self.key,preview=True)
        lib.choose(self.cfg,self.key,defer=True)
        self.assertFalse(self.file.exists())
        packs.save_preferences(self.pack,{'1.wav':'off'})
        self.cfg['radio_explicit']=False
        seq = [lib.choose(self.cfg,self.key).path.name for _ in range(4)]
        self.assertEqual(set(seq),{'0.wav','2.wav'})
        self.assertEqual(seq[:2],seq[2:])
        before = self.file.read_bytes()
        lib.choose(self.cfg,self.key,preview=True)
        self.assertEqual(before,self.file.read_bytes())

    def test_tactical_variants(self):
        folder = self.pack.root/"numbers415"
        folder.mkdir()
        options = ["raceoff","raceoffv3","raceoffv4"]
        for name in options:
            (folder/(name+".mp3")).touch()
        meta = self.pack.meta
        meta["variants"] = {"raceoff": options}
        (self.pack.root/"manifest.json").write_text(json.dumps(meta))
        words = ("position","20","2","|","raceoff")
        lib = packs.Library()
        lib.variation("test",words)
        self.assertFalse(self.file.exists())
        played = []
        for i in range(9):
            lib = packs.Library()
            selected = lib.variation("test",words)
            self.assertEqual(selected[:-1],words[:-1])
            lib.played()
            played.append(selected[-1])
        for i in (0,3,6):
            self.assertEqual(set(played[i:i+3]),set(options))
        self.assertTrue(all(a!=b for a,b in zip(played,played[1:])))
        self.assertEqual(lib.variation("test",("raceunknown",)),("raceunknown",))

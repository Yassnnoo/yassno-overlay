import tempfile,unittest,time
from pathlib import Path
from unittest.mock import patch
import yassno_team as g
import yassno_endurance as e
from test_endurance_live import drive

SID='example_Yassno-Team-1234567890'
URL='https://docs.google.com/spreadsheets/d/'+SID+'/edit?gid=1#gid=1'

class ReadOnly:
    def __init__(self,p,game):
        self.p=p
        self.game=game
    def call(self,path):
        assert path.startswith('/'+SID+'/values:batchGet?')
        data=g.tables(self.p,{},self.game)
        return {'valueRanges':[{'values':data[i]} for i in [0,1,3,4]]}

class Joining(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        priv=patch.object(g,'PRIVATE',self.root/'private')
        priv.start()
        self.addCleanup(priv.stop)

    def test_links(self):
        self.assertEqual(g.sheet_id(URL),SID)
        for link in ['http://example.org','https://docs.google.com.evil.invalid/spreadsheets/d/'+SID,URL.replace('https','http'),URL.replace(SID,'..'),URL.replace('docs.google.com','docs.google.com@localhost')]:
            with self.assertRaises(g.Issue):g.sheet_id(link)

    def test_read_only(self):
        for game in ('rf2','lmu','iracing'):
            p,sync,me,frame,t=drive(self.root,game)
            f=self.root/(game+'.json')
            old=f.read_bytes()
            team=g.Team(f)
            p['names'][1]='Другой'
            team.reader=ReadOnly(p,game)
            with patch.object(team,'start'):
                team.join(SID)
                for _ in range(100):
                    if not team.joining:break
                    time.sleep(.01)
            self.assertEqual(team.guest,SID,team.join_status)
            fresh=g.Team(f)
            self.assertEqual(fresh.guest,SID)
            fresh.reader=team.reader
            fresh.cycle()
            t(3000)
            self.assertEqual(sync.notice[2],'Другой')
            p['names'][1]='Обновление'
            fresh.cycle()
            self.assertEqual(e.read_plan(e.active_plan(f))['names'][1],'Обновление')
            with patch.object(fresh.reader,'call',side_effect=OSError):
                with self.assertRaises(OSError):fresh.cycle()
            self.assertTrue(fresh.guest_path.exists())
            fresh.leave()
            self.assertEqual(e.active_plan(f),f)
            self.assertEqual(old,f.read_bytes())

    def test_bad_schedule(self):
        p=e.default_plan()
        a=ReadOnly(p,'lmu')
        with self.assertRaises(g.Issue):g.fetch_plan(a,SID,'rf2')
        p['names'][1]=p['names'][0]
        with self.assertRaises(g.Issue):g.fetch_plan(a,SID,'lmu')

    def test_year(self):
        p=e.default_plan()
        p['start']=int(g.datetime(2027,12,31,20).timestamp())
        d=g.tables(p,{},'iracing')
        d[4]=[x[:4] for x in d[4]]
        new=g.decode_schedule([d[i] for i in (0,1,3,4)],'iracing','Yassno · iracing · 31.12.2027 20:00')
        self.assertEqual(new['start'],p['start'])
        self.assertEqual(e.schedule(p),e.schedule(new))

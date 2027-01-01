import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import yassno_endurance as e
import yassno_team as g
import yassno_endurance_report as report
from test_endurance_live import drive
from test_endurance_relay import Sheets,SID


def race(root,game):
    p,s,me,f,t=drive(root,game,int(time.time())-1455)
    p.update(minutes=24,stint=12,pit=60)
    e.save_plan(root/(game+'.json'),p)
    f.update(track_len=7004,end_et=1440)
    me.update(laps=0,place=9,fuel=80,ir_team_incidents=0)
    t(0)
    for n in range(1,9):
        t(n*90,laps=n,last=89+(n%3)*.25,fuel=80-n*3,place=9-n,ir_team_incidents=int(n>=3))
    t(721,in_pits=True,speed=0)
    for i in range(722,733):
        t(i)
    t(733,in_pits=False,driver="Владимир",speed=35)
    f['rain']=.18
    for n in range(9,17):
        t(n*90+15,laps=n,last=88+(n%2)*.2,fuel=120-n*2.7,place=2,finish=int(n==16))
    return p,s.data


class Results(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        priv=patch.object(g,'PRIVATE',self.root/'private')
        priv.start()
        self.addCleanup(priv.stop)

    def test_auto(self):
        for game in g.GAMES:
            p,d=race(self.root,game)
            r=report.analyze(d)
            self.assertEqual(len(r['drivers']),2)
            self.assertEqual([x[1] for x in r['drivers']],[8,8])
            self.assertEqual(r['drivers'][0][2],7)
            self.assertEqual(len(r['stints']),2)
            self.assertEqual(r['summary'][0][1],'P9 → P2')
            self.assertEqual(r['summary'][1][1],16)
            self.assertEqual(len(r['stops']),1)
            self.assertEqual(len(r['points']),17)
            self.assertTrue(any('Дождь' in s for s in r['info']))
            self.assertIn('Владимир',r['discord'])
            self.assertEqual(len(list((self.root/'reports').glob(game+'*.html'))),1)
            self.assertEqual(report.unpack([[s] for s in report.chunks(d['book'])]),d['book'])

    def test_incomplete(self):
        p,s,m,f,t=drive(self.root,'iracing')
        t(1200)
        t(1300,laps=28,last=100,finish=1)
        r=report.analyze(s.data)
        self.assertIn('неполная',r['discord'])
        self.assertEqual(r['summary'][0][1],'— → P4')
        self.assertFalse(r['awards'])
        self.assertEqual(r['summary'][-1][-1],'—')

    def test_relay(self):
        for game in g.GAMES:
            p,d=race(self.root,game)
            db={}
            team=g.Team(self.root/(game+'.json'))
            team.api=Sheets(db)
            team.cycle()
            g.save_results(team)
            self.assertEqual(db['Итоги'][0][0],'Yassno Endurance · Итоги')
            reader=Sheets(db,False)
            g.fetch_plan(reader,SID,game)
            self.assertEqual(reader.remote['book'],d['book'])
            guest=g.Team(self.root/'guest'/(game+'.json'))
            guest.reader=reader
            guest.guest=SID
            guest.shared=reader.remote
            g.save_results(guest)
            self.assertEqual(len(list((guest.path.parent/'reports').glob(game+'*.html'))),1)
            db['Итоги']=[['Моя таблица']]
            team.reported=None
            g.save_results(team)
            self.assertEqual(db['Итоги'],[['Моя таблица']])

    def test_multi_driver(self):
        p,d=race(self.root,'rf2')
        book=d['book']
        earlier=dict(book,laps={k:v for k,v in book['laps'].items() if int(k)<=9})
        later=dict(book,first=700,laps={k:v for k,v in book['laps'].items() if int(k)>=9})
        self.assertEqual(report.merge(later,earlier),book)
        self.assertEqual(report.merge(book,book),book)
        self.assertIsNone(report.unpack([['bad data']]))
        r=report.analyze(dict(d,key=['rf2','<script>alert(1)</script>']))
        self.assertNotIn('<script>',report.html(r))

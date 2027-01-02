import copy, tempfile, time, unittest, threading, re, json
from urllib.parse import parse_qs, unquote
from pathlib import Path
from unittest.mock import patch
import yassno_team as g
import yassno_endurance as e
from test_endurance_live import drive

SID="team1234567890abcdefghijk"

class Sheets(g.Google):
    """In-memory Google Sheets with separate guest and owner credentials."""
    def __init__(self,db,editor=True):
        super().__init__(Path("unused"),threading.Event())
        self.db=db
        self.added={}
        self.editor=editor

    def call(self,path,body=None):
        db=self.db
        if body is not None and not self.editor:
            raise AssertionError("viewer wrote")
        if not path:
            for name,tab in zip(g.TABS,body['sheets']):
                db[name]=[['']*tab['properties']['gridProperties']['columnCount']]
            return dict(spreadsheetId=SID)
        if 'fields=sheets' in path:
            return dict(sheets=[dict(properties=dict(title=name,sheetId=i,
                gridProperties=dict(rowCount=3000,columnCount=max((len(r) for r in rows),default=10))))
                for i,(name,rows) in enumerate(db.items(),1)])
        if 'values:batchGet?' in path:
            return dict(valueRanges=[dict(values=self.read(r)) for r in parse_qs(path.split('?')[1])['ranges']])
        if ':append?' in path:
            rows=db['Экипаж']
            i=next((k for k,r in enumerate(rows) if not r or not r[0]),len(rows))
            self.write("'Экипаж'!A"+str(i+1),body['values'])
        elif 'values:batchUpdate' in path:
            for rg in body['data']:
                self.write(rg['range'],rg['values'])
        elif ':batchUpdate' in path:
            for rq in body['requests']:
                if 'addSheet' in rq:
                    props=rq['addSheet']['properties']
                    self.added[props['sheetId']]=props['title']
                    db[props['title']]=[]
                if 'appendDimension' in rq:
                    item=rq['appendDimension']
                    for r in list(db.values())[item['sheetId']-1]:
                        r.extend(['']*item['length'])
                if 'updateCells' in rq:
                    item=rq['updateCells']
                    start=item['start']
                    title=self.added.get(start['sheetId']) or list(db)[start['sheetId']-1]
                    self.write(f"'{title}'!{chr(65+start['columnIndex'])}1",
                               [[v['userEnteredValue']['stringValue'] for v in item['rows'][0]['values']]])
                if 'repeatCell' in rq and 'userEnteredValue'==rq['repeatCell']['fields']:
                    item=rq['repeatCell']
                    target=item['range']
                    for row in range(target['startRowIndex'],target['endRowIndex']):
                        values=[f"='Экипаж'!{col}{row+1}" for col in 'VWXYZ'] if item['cell'] else ['']*5
                        self.write("'Расписание'!K"+str(row+1),[values])
        else:
            return dict(values=self.read(unquote(path.split('/values/')[1].split('?')[0])))
        return {}

    def read(self,rg):
        name,start,col,end=re.fullmatch("'(.+)'!([A-Z])([0-9]+):([A-Z])[0-9]+",rg).groups()
        values=[]
        for r in self.db[name][int(col)-1:int(re.search(r'[0-9]+$',rg)[0])]:
            a=r[ord(start)-65:ord(end)-64]
            while a and a[-1]=='':
                a.pop()
            values.append(a)
        while values and not values[-1]:
            values.pop()
        return values

    def write(self,rg,rows):
        name,start,col=re.match("'(.+)'!([A-Z])([0-9]+)",rg).groups()
        db=self.db[name]
        for j,r in enumerate(rows,int(col)-1):
            while len(db)<=j:
                db.append(['']*21)
            k=ord(start)-65
            db[j][k:k+len(r)]=r

class Relay(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        priv=patch.object(g,'PRIVATE',self.root/'private')
        priv.start()
        self.addCleanup(priv.stop)

    def test_solo_writer_and_reconnect(self):
        for game in g.GAMES:
            with self.subTest(game=game):
                db={}
                start=int(time.time())-10
                p,s,m,f,t=drive(self.root/'guest',game,start)
                owner=g.Team(self.root/'host'/(game+'.json'))
                e.save_plan(owner.path,p)
                owner.api=Sheets(db)
                owner.cycle()
                guest=g.Team(self.root/'guest'/(game+'.json'))
                guest.reader=api=Sheets(db)
                guest.guest=SID
                guest.prefs={'share':SID}
                guest.follow(SID)
                first=g.editable_row(api.snapshot,SID,0)
                second=g.editable_row(api.snapshot,SID,1)
                guest.alias='Антон'
                result=guest.submit_stint(0,first,(second[0],*first[1:3]),
                    (1,second,(first[0],*second[1:3])))
                for _ in range(100):
                    if not guest.joining:
                        break
                    time.sleep(.01)
                self.assertEqual(result,[''])
                # The editor must see both changes before the next background poll.
                saved=e.read_plan(guest.guest_path)
                self.assertEqual(g.settings(saved,0)[0],second[0])
                self.assertEqual(g.settings(saved,1)[0],first[0])
                self.assertFalse(guest.pending)
                guest.follow(SID)
                self.assertFalse(guest.pending)
                reader=Sheets(db,False)
                swapped=g.fetch_plan(reader,SID,game)
                self.assertEqual(g.settings(swapped,0)[0],second[0])
                self.assertEqual(g.settings(swapped,1)[0],first[0])
                t(0)
                guest.follow(SID)
                self.assertEqual(len(api.history),2)
                f['rain']=.45
                f['aero']={'damage':True}
                t(1,in_pits=True,speed=0)
                for n in range(2,7):
                    t(n)
                t(7,in_pits=False,speed=20)
                guest.follow(SID)
                guest.follow(SID)
                fresh=g.fetch_plan(reader,SID,game)
                self.assertEqual(g.settings(fresh,0)[0],second[0])
                self.assertEqual(len(reader.remote['pits']),1)
                pit=reader.remote['pits'][0]
                self.assertTrue(pit['unplanned'] and pit['extra'])
                self.assertIn('дождь',pit['reason'])
                self.assertIn('повреждения',pit['reason'])
                self.assertEqual(e.adjusted(fresh,reader.remote)[0][2],3300)
                self.assertEqual(len([r for r in reader.history if r[2].startswith('Пит')]),1)
                self.assertEqual(db['Расписание'][0][10:15],g.STAT_HEADERS)
                self.assertEqual(db['Расписание'][1][10],"='Экипаж'!V2")
                self.assertEqual(db['Экипаж'][1][22:25],['Дождь',22,29])
                self.assertEqual(db['Расписание'][1][7],second[0])
                owner.cycle()
                self.assertEqual(g.settings(e.read_plan(owner.path),0)[0],second[0])
                self.assertEqual(len(owner.shared['pits']),1)
                self.assertEqual(len(g.fetch_plan(reader,SID,game)['edits']),len(e.schedule(p)))

    def test_false_start_and_pit(self):
        for game in g.GAMES:
            p,s,m,f,t=drive(self.root,game)
            f['kind']='PRACTICE'
            t(0)
            self.assertFalse(s.data)
            f['kind']='RACE'
            t(1)
            t(2,in_pits=True,speed=20)
            t(3)
            t(4,in_pits=False)
            self.assertFalse(s.data['pits'])
            t(8)
            t(9,in_pits=True,speed=0)
            t(10)
            t(11)
            t(12,in_pits=False,driver='Максим')
            self.assertEqual(e.completed_stints(s.data),1)
            self.assertEqual(e.adjusted(p,s.data)[1][1],12)

    def test_grid_clock_and_rejoin(self):
        for game in g.GAMES:
            p,s,m,f,t=drive(self.root,game)
            f['game_phase']=3
            f['end_et']=22020
            t(419)
            self.assertFalse(s.data)
            f['game_phase']=5
            t(420)
            self.assertEqual(s.data['elapsed'],0)
            self.assertEqual(s.data['start'],p['start']+420)
            self.assertEqual(s.data['length'],21600)
            self.assertTrue(s.data['linked'])
            t(421)
            remote=copy.deepcopy(s.data)
            remote['pits']=[dict(entry=1,exit=7)]
            local=dict(s.data,elapsed=30,updated=remote['updated']+29,pits=[dict(entry=20,exit=25)])
            shared=g.combine_live(local,remote)
            self.assertEqual(len(shared['pits']),2)
            self.assertEqual(g.combine_live(dict(local,observer=True),remote),remote)

    def test_foreign_tab_not_overwritten(self):
        api=Sheets({'Экипаж':[['other']]})
        with self.assertRaises(g.Issue):
            g.crew_sheet(api,SID,True)
        self.assertEqual(api.db['Экипаж'],[['other']])

    def test_driver_handover_during_pit(self):
        for game in g.GAMES:
            p,s,m,f,t=drive(self.root,game)
            t(3219)
            t(3220,in_pits=True,speed=0)
            t(3221)
            t(3222)
            remote=copy.deepcopy(s.data)
            local=dict(remote,driver='Владимир',visit=None,updated=remote['updated']+30,
                       lane=False,elapsed=3252,sample=dict(remote['sample'],driver='Владимир'))
            result=g.combine_live(local,remote,p)
            self.assertEqual(len(result['pits']),1)
            self.assertTrue(result['pits'][0]['estimated_exit'])
            self.assertEqual(e.adjusted(p,result)[1][1],3252)
            self.assertEqual(len(g.combine_live(local,result,p)['pits']),1)
            self.assertEqual(len(g.combine_live(dict(local,garage=True),remote,p)['pits']),0)

    def test_first_editor_on_legacy_workbook(self):
        for game in g.GAMES:
            p=e.default_plan()
            db=dict(zip(g.TABS,g.tables(p,{},game)))
            for rows in db.values():
                for r in rows:
                    r.extend(['']*(21-len(r)))
            guest=g.Team(self.root/(game+'.json'))
            api=guest.reader=Sheets(db)
            guest.guest=SID
            g.fetch_plan(api,SID,game)
            self.assertNotIn(g.CREW,db)
            base=g.editable_row(api.snapshot,SID,1)
            g.send_stint(api,SID,game,1,base,(base[0],42,28),team=guest)
            self.assertIn(g.CREW,db)
            new=g.fetch_plan(Sheets(db,False),SID,game)
            self.assertEqual(g.settings(new,1)[1:],[42,28])
            self.assertEqual(db['Экипаж'][2][10],28)
            self.assertEqual(db['Расписание'][2][4],55)

    def test_pit_columns(self):
        for game in g.GAMES:
            p,s,m,f,t=drive(self.root,game)
            f.update(rain=0,skies=0,air=0,track_temp=28.6)
            if game=='iracing':
                m.update(ir_team_incidents=3,ir_sets=[1]*4,ir_tyre_m=[8200]*4)
            t(0)
            if game=='iracing':
                m.update(ir_team_incidents=7)
            t(1,in_pits=True,speed=0)
            t(2)
            t(3)
            if game=='iracing':
                m.update(ir_sets=[2,2,1,1],ir_tyre_m=[10,10,8300,8300])
            else:
                for w in m['wheels'][:2]:
                    w['wear']=1
            t(4,in_pits=False,speed=35)
            row=g.tables(p,s.data,game)[2][1]
            self.assertIn("Передние",row[1])
            self.assertIn("≈63 / ≈65 / ≈68 / ≈72 %" if game=='iracing' else "64 / 67 / 70 / 73 %",row[1])
            self.assertEqual(row[2:],['Ясно',0,28.6,4 if game=='iracing' else '—'])
            f.update(fog=.3)
            if game=='iracing':
                m.update(ir_team_incidents=8,ir_tyre_m=[800,800,9100,9100])
            t(5,in_pits=True,speed=0)
            t(6)
            t(7)
            t(8,in_pits=False,speed=50)
            row=g.tables(p,s.data,game)[2][2]
            self.assertEqual(row[2],'Туман')
            self.assertEqual(row[5],1 if game=='iracing' else '—')
            if game=='iracing':
                self.assertIn("Без замены",row[1])

    def test_unknown_data(self):
        self.assertEqual(e.weather_text({'rain':0,'rain_known':False}),'—')
        self.assertEqual(e.weather_text({'rain':0}),'Без осадков')
        self.assertEqual(e.weather_text({'rain':.1}),'Дождь')
        self.assertEqual(e.incident_counter(dict(ir_incidents=0,ir_incidents_known=False)),None)
        self.assertIn('Смена ?',e.tyre_report(dict(before={},after={'ir':True})))

    def test_schedule_stats(self):
        self.assertEqual(e.schedule_stats({}),{})
        v=dict(lap=8,before=dict(weather='Дождь',air=18,track=21),incidents=2,extra=True)
        d=dict(missed=1,pits=[v],visit=dict(v,incidents=3))
        self.assertEqual(e.schedule_stats(d)[1][1:],['Дождь',18,21,5])
        d['pits'].extend([dict(v,extra=False,incidents=1)])
        self.assertEqual(e.schedule_stats(d)[1][-1],3)
        self.assertEqual(e.schedule_stats(d)[2][-1],3)

    def test_schedule_migration_and_reopen(self):
        original=['Пилот 2',45,30]
        db={'Расписание':[['']*10,['']*7+original],g.CREW:[g.CREW_HEADER+['']*17]}
        for _ in range(2):
            api=Sheets(db)
            g.ensure_stats(api,SID)
            g.link_stats(api,SID,26)
            self.assertEqual(db['Расписание'][1][7:10],original)
            self.assertEqual(db['Расписание'][26][14],"='Экипаж'!Z27")
            self.assertEqual(db[g.CREW][0][21:],g.STAT_HEADERS)
        g.link_stats(api,SID,10)
        self.assertEqual(db['Расписание'][11][10:15],['']*5)
        db['Расписание'][1][10]='Своя запись'
        with self.assertRaises(g.Issue):
            g.ensure_stats(Sheets(db),SID)
        self.assertEqual(db['Расписание'][1][10],'Своя запись')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import yassno_endurance as e
import yassno_team as g
from test_endurance_live import drive


class Fake:
    rows = []
    def call(self, path, body=None):
        if not path:
            assert len(body["sheets"]) == 5
            return {"spreadsheetId":"test"}
        if body is None:
            return {"values":self.rows}
        if 'valueInputOption' in body:
            self.data = body['data']
            assert body['valueInputOption']=='RAW'
            assert len(self.data[1]['values'][0])==7
            assert self.data[0]['range'].endswith('H1:J1')
        return {}


class TeamTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        priv=patch.object(g,'PRIVATE',self.root/'private')
        priv.start()
        self.addCleanup(priv.stop)

    def setup_game(self,game):
        p,s,m,f,t=drive(self.root,game)
        obj=g.Team(self.root/(game+'.json'))
        obj.api=Fake()
        obj.cycle()
        return p,obj,t

    def test_roundtrip(self):
        for game in ('iracing','rf2','lmu'):
            p,obj,t=self.setup_game(game)
            t(1)
            t(3,laps=28,last=86)
            obj.api.rows=[[],['Максим',50,35]]
            obj.cycle()
            self.assertEqual(g.settings(e.read_plan(obj.path),1),['Максим',50,35])
            self.assertIn(['Артём','00:00:02',1,86],obj.api.data[4]['values'])
            t(4,in_pits=True,speed=0)
            for i in range(5,12):t(i)
            t(12,in_pits=False)
            obj.cycle()
            self.assertTrue(len(obj.api.data[3]['values'])>10)
            obj.api.rows=[['Владимир']]
            with self.assertRaises(g.Issue):obj.cycle()

    def test_conflict_after_restart(self):
        p,obj,t=self.setup_game('rf2')
        p['edits']['1']=dict(pilot=0)
        e.save_plan(obj.path,p)
        obj=g.Team(obj.path)
        obj.api=Fake()
        obj.api.rows=[[],['Максим']]
        with self.assertRaisesRegex(g.Issue,'Конфликт'):obj.cycle()
        self.assertEqual(e.read_plan(obj.path),p)
        obj.accept=True
        obj.cycle()
        self.assertEqual(g.settings(e.read_plan(obj.path),1)[0],'Максим')
        e.save_plan(obj.path,p)
        obj.cycle()
        self.assertEqual(e.read_plan(obj.path),p)

    def test_reject_bad_edit_and_other_race(self):
        p,obj,t=self.setup_game('iracing')
        for row in (['=TEST'],['',0],['','',-1],['',1.2]):
            obj.api.rows=[row]
            with self.assertRaises((ValueError,g.Issue)):obj.cycle()
            self.assertEqual(e.read_plan(obj.path),p)
        e.save_plan(obj.path,dict(p,start=p['start']+3600))
        with self.assertRaisesRegex(g.Issue,'Старт'):obj.cycle()

    def test_client(self):
        path=self.root/'test.json'
        path.write_text('{}')
        with self.assertRaises(g.Issue):g.client_file(path)
        path.write_text('{"installed":{"client_id":"test.apps.googleusercontent.com","client_secret":"abc","token_uri":"fake"}}')
        self.assertNotIn('token_uri',g.client_file(path))


class ScheduleColors(unittest.TestCase):
    def test_theme_is_format_only_and_idempotent(self):
        sheets=[dict(properties=dict(title=name,sheetId=i,gridProperties=dict(rowCount=3000)))
                for i,name in enumerate(g.TABS+[g.CREW],1)]
        changes=g.schedule_style(sheets)
        for change in changes:
            self.assertIn(next(iter(change)),('repeatCell','updateDimensionProperties','addConditionalFormatRule','updateSheetProperties'))
            if 'repeatCell' in change:
                self.assertEqual(list(change['repeatCell']['cell']),['userEnteredFormat'])
            if 'addConditionalFormatRule' in change:
                rule=change['addConditionalFormatRule']['rule']
                sid=rule['ranges'][0]['sheetId']
                sheets[sid-1].setdefault('conditionalFormats',[]).append(rule)
        for i,col in [(1,1),(4,0),(6,6)]:
            colors=[r['booleanRule']['format']['backgroundColor'] for r in sheets[i-1]['conditionalFormats']
                    if r['ranges'][0]['startColumnIndex']==col and r['ranges'][0]['endColumnIndex']==col+1]
            self.assertEqual(len(colors),len(e.COLORS))
            self.assertEqual(round(colors[0]['red']*255),int(e.COLORS[0][1:3],16))
        self.assertEqual(g.schedule_style(sheets),[])

    def test_overview_never_replaces_existing_tabs(self):
        sheets=[dict(properties=dict(title=name,sheetId=i)) for i,name in enumerate(g.TABS,1)]
        for game in g.GAMES:
            changes=g.race_cover(sheets,game,'demo')
            props=changes[0]['addSheet']['properties']
            self.assertEqual(props['index'],0)
            self.assertEqual(props['gridProperties']['frozenRowCount'],5)
            self.assertEqual(g.race_cover(sheets+[dict(properties=props)],game,'demo'),[])
            for change in changes[1:]:
                self.assertNotIn('deleteSheet',change)
                if 'repeatCell' in change:
                    self.assertEqual(change['repeatCell']['range']['sheetId'],props['sheetId'])
            self.assertIn('A2:G2881',str(changes))
            self.assertIn('L2:L2881',str(changes))

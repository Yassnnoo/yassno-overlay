import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import yassno_team as g
from test_endurance_join import SID,ReadOnly


class PilotLogin(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        local=patch.object(g,'PILOT_SERVICE','')
        local.start()
        self.addCleanup(local.stop)
        priv=patch.object(g,'PRIVATE',self.root/'private')
        priv.start()
        self.addCleanup(priv.stop)

    def test_guest_login(self):
        for game in g.GAMES:
            team=g.Team(self.root/(game+'.json'))
            state={'logged':False}
            def read(api,sid,which):
                self.assertIs(api,team.reader)
                if not state['logged']:
                    raise g.LoginRequired()
                return g.e.default_plan()
            def authorize(client,readonly):
                self.assertTrue(readonly)
                state['logged']=True
            with patch.object(g,'fetch_plan',read),patch.object(g,'pilot_client',return_value={'client_id':'demo'}),patch.object(team.reader,'authorize',side_effect=authorize) as auth,patch.object(g,'client_file',side_effect=AssertionError):
                for force in [False,False,True]:
                    preview=[]
                    team.join(SID,force,preview)
                    for _ in range(150):
                        if not team.joining:break
                        time.sleep(.01)
                    self.assertEqual(preview[0][0],SID)
                self.assertEqual(auth.call_count,2)
                self.assertFalse(team.guest_path.exists())

    def test_cancel(self):
        team=g.Team(self.root/'rf2.json')
        with patch.object(g,'pilot_client',return_value={'client_id':'demo'}),patch.object(g,'login',side_effect=g.Issue('Отмена')):
            team.join(SID,preview=[])
            for _ in range(150):
                if not team.joining:break
                time.sleep(.01)
            self.assertEqual(team.join_status,'Отмена')
            self.assertFalse(team.reader.path.exists())
            self.assertFalse(team.guest_path.exists())
    def test_isolated_guest(self):
        import io
        import yassno_pilot_service as server
        fake={'client_id':'demo.apps.googleusercontent.com','client_secret':'demo_data'}
        original=g.PRIVATE
        def oauth(url,data,timeout):
            form=g.parse.parse_qs(data.decode())
            self.assertEqual(form['client_secret'],[fake['client_secret']])
            return io.BytesIO(json.dumps(dict(scope=server.SCOPE,access_token='at',refresh_token='rt',expires_in=3600)).encode())
        def browser(url):
            q=g.parse.parse_qs(g.parse.urlsplit(url).query)
            self.assertNotIn('client_secret',q)
            self.assertEqual(q['scope'],[server.SCOPE])
            self.assertEqual(q['code_challenge_method'],['S256'])
            def done():
                with g.request.build_opener(g.request.ProxyHandler({})).open(q['redirect_uri'][0]+'?code=ok&state='+q['state'][0],timeout=5) as r:
                    self.assertEqual(r.status,200)
            threading.Thread(target=done,daemon=True).start()
        with patch.object(g,'saved_client',return_value=fake),patch.object(server.request,'urlopen',side_effect=oauth),patch.object(g.webbrowser,'open',browser):
            api=g.Google(original/'guest.bin',threading.Event())
            api.authorize(g.pilot_client(),readonly=True)
            data=json.loads(g.protect(api.path.read_bytes(),True))
            self.assertNotIn('client_secret',data)
            self.assertEqual(g.token(dict(data,grant_type='refresh_token'))['access_token'],'at')
            self.assertNotIn(b'"rt"',api.path.read_bytes())

    def test_wrong_scope_and_host(self):
        import io
        fake={'client_id':'demo.apps.googleusercontent.com','client_secret':'demo_data'}
        with patch.object(g,'saved_client',return_value=fake),patch.object(g.request,'urlopen',return_value=io.BytesIO(b'{"scope":"admin"}')):
            with self.assertRaises(g.Issue):
                g.token(dict(g.pilot_client(),grant_type='refresh_token',refresh_token='rt'))
        with patch.object(g,'PILOT_SERVICE','http://example.org'):
            with self.assertRaises(g.Issue):
                g.pilot_client()

    def test_driver_to_team_view(self):
        from test_endurance_live import drive
        class MemorySheets:
            data=None
            def call(self,path,body=None):
                if not path:
                    return {'spreadsheetId':SID}
                if '/values:batchGet?' in path:
                    return {'valueRanges':[{'values':self.data[i]} for i in [0,1,3,4,2]]}
                if path.endswith('/values:batchUpdate'):
                    self.data=[r['values'] for r in body['data'][1:]]
                return {}
        for game in g.GAMES:
            db=MemorySheets()
            now=int(time.time())
            p,sync,me,frame,t=drive(self.root,game,now-3008)
            host=g.Team(self.root/(game+'.json'))
            host.api=db
            follower=g.Team(self.root/'pilot'/(game+'.json'))
            follower.reader=db
            follower.guest=SID
            t(3000)
            host.cycle()
            follower.cycle()
            first=db.snapshot[1]
            self.assertEqual(first[1][7][1],8.2)
            self.assertEqual(len(first[2]),1)
            t(3001,in_pits=True,speed=0)
            for i in range(3002,3008):
                t(i,fuel=55)
            t(3008,speed=22,in_pits=False,place=3)
            host.cycle()
            follower.cycle()
            after=db.snapshot[1]
            self.assertEqual(after[1][0][1],'На трассе')
            self.assertEqual(after[1][4][1],3)
            self.assertEqual(after[1][7][1],55)
            self.assertEqual(after[0][1][6],'Завершён')
            self.assertNotEqual(first[0][2][2],after[0][2][2])
            self.assertGreater(len(after[2]),5)
            self.assertEqual(len(after),5)

    def test_worker_isolated_from_owner(self):
        import io
        from unittest.mock import Mock
        service='https://example.org/v1/pilot'
        opener=Mock()
        opener.open.return_value=io.BytesIO(b'{"client_id":"demo.apps.googleusercontent.com"}')
        with patch.object(g,'PILOT_SERVICE',service),patch.object(g.request,'build_opener',return_value=opener),patch.object(g,'saved_client',side_effect=AssertionError):
            client=g.pilot_client()
            self.assertTrue(client['pilot_service'])
            self.assertNotIn('client_secret',client)
            req=opener.open.call_args.args[0]
            self.assertEqual(req.full_url,service)
            self.assertEqual(json.loads(req.data),{'action':'config'})
            with self.assertRaises(g.Issue):
                g.token(dict(client,client_secret='must-never-send',grant_type='refresh_token'))
            opener.open.assert_called_once()

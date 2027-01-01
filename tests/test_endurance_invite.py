import os
import tempfile
import unittest
from unittest.mock import patch,Mock
from pathlib import Path
import yassno_team as g
from test_endurance_join import SID,ReadOnly

class Invitations(unittest.TestCase):
    def test_roundtrip(self):
        for game in g.GAMES:
            uri=g.invite_url(game,SID)
            self.assertEqual(g.parse_invite(uri),(game,SID))
            self.assertEqual(g.parse_invite(uri+'/'),(game,SID))
            for bad in (uri+'?url=https://example.com',uri+'#foo',uri.replace(game,'ets2'),uri+'%22',uri+' & calc',uri+'/..',uri+'\n',uri.replace(SID,'abc')):
                with self.assertRaises(g.Issue):g.parse_invite(bad)

    @unittest.skipUnless(os.name=='nt','Windows URL scheme')
    def test_forward(self):
        with tempfile.TemporaryDirectory() as tmp:
            one=g.Invitations(Path(tmp))
            try:
                other=g.Invitations(Path(tmp))
                self.assertTrue(other.handle.closed)
                app=Mock(intro=None)
                app.root.grab_current.return_value=None
                with patch.object(g,'show_invite') as show:
                    for game in g.GAMES:
                        other.send(g.invite_url(game,SID))
                        one.poll(app)
                        show.assert_called_once_with(app,game,SID)
                        show.reset_mock()
                        one.poll(app)
                        show.assert_not_called()
            finally:
                one.handle.close()

    def test_preview_guest(self):
        import time
        with tempfile.TemporaryDirectory() as tmp,patch.object(g,'PRIVATE',Path(tmp)/'private'):
            for game in g.GAMES:
                team=g.Team(Path(tmp)/(game+'.json'))
                team.reader=ReadOnly(g.e.default_plan(),game)
                preview=[]
                team.join(SID,preview=preview)
                for _ in range(100):
                    if not team.joining:break
                    time.sleep(.01)
                self.assertEqual(preview[0][0],SID)
                self.assertFalse(team.guest_path.exists())
                with patch.object(team,'start'):
                    team.activate(*preview[0])
                self.assertEqual(team.guest,SID)
                self.assertFalse(team.path.exists())

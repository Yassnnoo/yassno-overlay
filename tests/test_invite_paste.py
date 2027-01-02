import unittest
from unittest.mock import patch
import tkinter as tk
import yassno_team as team


class InvitePaste(unittest.TestCase):
    def test_paste_methods(self):
        try:
            root=tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        field=team.invite_field(root,'black','old')
        button=field.master.winfo_children()[1]
        menu=field.winfo_children()[0]
        for game in ('lmu','rf2','iracing'):
            url=team.invite_url(game,'A'*40)
            self.assertTrue(url)
            for action in (button.invoke,lambda:menu.invoke(0),lambda:field.event_generate('<<Paste>>')):
                with patch.object(field,'clipboard_get',return_value='  '+url+'\n') as get:
                    action()
                    get.assert_called_once()
                    self.assertEqual(field.get(),url)
        with patch.object(field,'clipboard_get',side_effect=tk.TclError),patch('tkinter.messagebox.showwarning') as warn:
            button.invoke()
            warn.assert_called_once()
            self.assertEqual(field.get(),url)

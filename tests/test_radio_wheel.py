import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import tkinter as tk
from tkinter import ttk
import yassno_launcher as launcher

class WheelTest(unittest.TestCase):
    def test_modal_list(self):
        root=tk.Tk()
        self.addCleanup(root.destroy)
        root.attributes('-alpha',0.01)
        root.attributes('-topmost',True)
        root.geometry('470x360+10+10')
        old=launcher._WHEEL
        self.addCleanup(setattr,launcher,'_WHEEL',old)
        launcher._WHEEL={'areas':[], 'root':None}
        holder=ttk.Frame(root)
        holder.pack(fill='both',expand=True)
        page=tk.Canvas(holder,scrollregion=(0,0,500,5000))
        page.pack(fill='both',expand=True)
        launcher.enable_wheel(page,holder)
        root.update()
        page.yview_moveto(0)
        def wheel(widget):
            widget.event_generate('<MouseWheel>',x=15,y=62,delta=-120)
            root.update()
        wheel(page)
        self.assertGreater(page.yview()[0],0)
        before=page.yview()
        win=tk.Toplevel(holder)
        tree=ttk.Treeview(win, height=8)
        tree.pack(fill="both", expand=True)
        for i in range(90):
            tree.insert("", "end",text=str(i))
        win.transient(root)
        win.grab_set()
        win.attributes('-alpha',0.01)
        win.geometry('760x440+230+90')
        root.update()
        wheel(tree)
        self.assertGreater(tree.yview()[0],0)
        self.assertEqual(page.yview(),before)
        tree.yview_moveto(1)
        wheel(tree)
        self.assertEqual(page.yview(),before)
        wheel(page)
        self.assertEqual(page.yview(),before)
        win.grab_release()
        win.destroy()
        root.update()
        wheel(page)
        self.assertGreater(page.yview()[0],before[0])

if __name__=='__main__':
    unittest.main()

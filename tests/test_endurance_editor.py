import yassno_team as g
import yassno_endurance as e
import copy
from unittest.mock import Mock
sid='a'*32
import unittest

class Editor(unittest.TestCase):
 def test_future_cells(self):
  for game in g.GAMES:
   p=e.default_plan()
   data=g.tables(p,{},game)
   api=Mock(editor=True)
   def get(url,body=None):
      if body is not None:
          writes.append(body)
          return {}
      return {'valueRanges':[{'values':copy.deepcopy(data[i])} for i in [0,1,3,4,2]]}
   api.call.side_effect=get
   writes=[]
   g.fetch_plan(api,sid,game)
   base=g.editable_row(api.snapshot,sid,1)
   data[0][2].extend(['','',75])
   changes=('Пилот 3',45,60)
   g.send_stint(api,sid,game,1,base,changes)
   assert writes==[dict(valueInputOption='RAW',data=[dict(range="'Расписание'!H3",values=[['Пилот 3']]),dict(range="'Расписание'!I3",values=[[45]])])]
   plan,inputs=g.merge(p,{},[[],['Пилот 3',45,75]],0,len(e.schedule(p)))
   assert g.settings(plan,1)==['Пилот 3',45,75]
   for status,editor,cell in [('План',False,''),('На трассе',True,''),('Завершён',True,''),('План',True,'Пилот 2')]:
      api.editor=editor
      data[0][2][6:8]=[status,cell]
      try:g.send_stint(api,sid,game,1,base,changes)
      except g.Issue:pass
      else:raise AssertionError(status)
   assert len(writes)==1

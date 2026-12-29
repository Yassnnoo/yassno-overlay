import unittest
from yassno_radio import Contact


class ContactTests(unittest.TestCase):
    def setUp(self):
        self.q = Contact()
        self.q.poll(0,False)

    def tap(self, t):
        self.q.poll(t,True)
        self.q.poll(t+.07,False)

    def test_summary(self):
        self.tap(1)
        self.q.poll(1.5,False)
        self.assertEqual(self.q.voice,"brief")
        self.q.poll(6.1,False)
        self.assertFalse(self.q.mode)

    def test_menu(self):
        self.tap(1)
        self.tap(1.2)
        self.assertEqual(self.q.mode,"menu")
        self.tap(2)
        self.q.poll(3,True)
        self.q.poll(3.7,True)
        self.q.poll(4,False)
        self.assertEqual((self.q.mode,self.q.index),("answer",1))

    def test_keep(self):
        self.q.show("offer",0,9)
        self.q.poll(10,False)
        self.assertEqual(self.q.voice,"keep")
        self.assertIsNone(self.q.accepted)

    def test_confirm(self):
        q = self.q
        plan = {"stops":[[24,25],[42,25]]}
        q.offered = q.key(plan,{}),22,1.3
        q.show("offer",0,9)
        q.poll(1,True)
        q.poll(2,True)
        self.assertIsNone(q.accepted)
        q.poll(2.3,True)
        q.poll(2.4,False)
        self.assertEqual(q.voice,"accept")
        self.assertEqual(q.apply(plan,{})["stops"][0][0],22)
        self.assertEqual(q.apply(plan,{"pitstops":1})["stops"][0][0],24)
        self.assertEqual(plan["stops"][0][0],24)

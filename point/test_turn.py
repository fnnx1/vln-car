from unittest.mock import patch
from collections import deque
import unittest,io,zipfile,json
import server as s
from ground import cv,np
from survey import Survey

class Turn(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.multiple(s,live=True,fixed=False,child=None,goal=None,
            ground=None,turn=None,lease=0,stationary_after=0,history=deque(),survey=Survey()))
        self.clock=self.enterContext(patch('server.now',return_value=10.))
        s.history.append((77,s.now(),None,None))

    @patch('server.subprocess.Popen')
    def test_turn(self,spawn):
        s.goal=np.array([0.,40.])
        s.command(dict(op='turn',dir='l',id=s.goal_id))
        self.assertIsNone(s.goal)
        s.update(None,s.now())
        spawn.assert_not_called()
        hold=dict(op='hold',id=s.goal_id,tick=77)
        s.command(hold)
        s.update(None,s.now())
        spawn.return_value.stdin.write.assert_called_once_with(b'l')
        spawn.return_value.poll.return_value=None
        with self.assertRaises(ValueError): s.command(dict(op='turn',dir='r',id=s.goal_id))
        with self.assertRaises(ValueError): s.command(dict(op='view'))
        s.command(dict(op='stop'))
        spawn.return_value.terminate.assert_called_once()
        self.assertIsNone(s.turn)
        with self.assertRaises(ValueError): s.command(hold)
        with self.assertRaises(ValueError): s.command(dict(op='view'))
        self.clock.return_value=10.6
        s.history.append((78,10.45,None,None))
        with self.assertRaises(ValueError): s.command(dict(op='view'))
        s.history.append((79,10.55,None,None))
        s.command(dict(op='view'))
        self.assertEqual(s.survey.shots[0][0],79)
        s.command(dict(op='clear'))
        self.assertFalse(s.survey.shots)

    @patch('server.subprocess.Popen')
    def test_turn_timeout(self,spawn):
        spawn.return_value.poll.return_value=None
        for elapsed,age in [(.49,0),(.4,.36)]:
            with self.subTest(elapsed=elapsed,age=age):
                self.clock.return_value+=1.
                s.history.append((78,s.now(),None,None))
                s.command(dict(op='turn',dir='r',id=s.goal_id))
                s.command(dict(op='hold',id=s.goal_id,tick=78))
                s.update(None,s.now())
                spawn.return_value.stdin.write.assert_called_once_with(b'r')
                self.clock.return_value+=elapsed
                s.update(None,s.now()-age)
                spawn.return_value.terminate.assert_called_once()
                self.assertIsNone(s.turn)
                self.assertFalse(s.lease)
                spawn.reset_mock()

    @patch('server.subprocess.Popen')
    def test_selection_guards(self,spawn):
        for live,direction,id_ in [(False,'r',s.goal_id),(True,'a',s.goal_id),(True,'l',-1)]:
            s.live=live
            with self.assertRaises(ValueError): s.command(dict(op='turn',dir=direction,id=id_))
        s.command(dict(op='turn',dir='l',id=s.goal_id))
        with self.assertRaises(ValueError): s.command(dict(op='target',seq=77,p=[305,411]))
        s.update(None,s.now())
        spawn.assert_not_called()

    def test_view_limits(self):
        s.command(dict(op='view'))
        with self.assertRaises(ValueError): s.command(dict(op='view'))
        self.clock.return_value+=1
        with self.assertRaises(ValueError): s.command(dict(op='view'))
        for i in range(1,24): s.survey.capture((77+i,10+i,None,None))
        with self.assertRaises(ValueError): s.survey.capture((101,34,None,None))
        self.assertEqual(len(s.survey.shots),24)

    def test_views(self):
        a=np.zeros((48,64,3),np.uint8)
        a[:24]=255
        survey=Survey()
        survey.capture((10,1,None,cv.imencode('.jpg',a)[1].tobytes()))
        with zipfile.ZipFile(io.BytesIO(survey.archive())) as z:
            self.assertEqual(json.loads(z.read('views.json')),
                [dict(file='view-01.jpg',seq=10,monotonic_s=1,yaw_deg=None)])
            b=cv.imdecode(np.frombuffer(z.read('view-01.jpg'),np.uint8),1)
            self.assertTrue(b[-1].mean()>240)

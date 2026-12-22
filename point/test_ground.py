import unittest
import json
from pathlib import Path
from collections import deque
from ground import Ground,project,cv,np
import server as s
from unittest.mock import patch
from time import monotonic

class Test(unittest.TestCase):
    def setUp(self):
        self.g=Ground([[80,420],[560,420],[560,100],[80,100],[320,260]],60,40,10)
        self.im=np.random.default_rng(0).integers(0,256,(240,320),np.uint8)

    def test_wide(self):
        self.g.allow_wide()
        self.g.mask.fill(0)
        q,n=self.g.track(self.im,self.im,np.array([0.,40.]))
        self.assertEqual(self.g.mode,"扩区")
        np.testing.assert_allclose(q,[0,40],atol=.1)
        with self.assertRaises(ValueError):
            self.g.track(self.im*0,self.im*0,q)

    def test_metric(self):
        np.testing.assert_allclose(self.g.xy([400,180]),[10,40])
        self.assertFalse(self.g.inside([0,0]))
        with self.assertRaises(ValueError):
            Ground([[80,420],[560,420],[560,100],[80,100],[320,160]],60,40,10)

    @patch('server.subprocess.Popen')
    def test_floor_selection(self,motor):
        g=Ground(**json.loads(Path(__file__).with_name('ipad-35cm.json').read_text()))
        g.drive_ok=True
        g.poly=np.float32([[110,475],[510,475],[470,345],[140,345]])
        guides=s.floor_guides(g)
        with patch.multiple(s,ground=g,live=True,fixed=True,lease=0,child=None,
                            goal=None,stationary_after=0,history=deque([(1,monotonic(),self.im,None)])):
            for p in ([0,300],[639,300],[10,479],[638,479],[304,290],[305,411]):
                with self.subTest(p=p):
                    s.command(dict(op='target',seq=1,p=p))
                    np.testing.assert_allclose(s.goal,g.xy(p),atol=.001)
                    self.assertGreaterEqual(cv.pointPolygonTest(np.float32(guides['zone']),tuple(p),False),0)
                    self.assertEqual(s.lease,0)
            for p in ([305,280],[400,100],[-1,350],[640,400],[200,480],[np.nan,400]):
                with self.assertRaises(ValueError):
                    s.command(dict(op='target',seq=1,p=p))
                self.assertIsNone(s.goal)
            motor.assert_not_called()

    def test_flow(self):
        shifted=np.roll(self.im,(4,-4),(0,1))
        q,n=self.g.track(self.im,shifted,np.array([10,35]))
        np.testing.assert_allclose(q,[9,34],atol=.1)
        self.assertGreater(n,10)
        with self.assertRaises(ValueError):
            self.g.track(self.im*0,self.im*0,q)

    @patch('server.subprocess.Popen')
    def test_guard(self,motor):
        self.enterContext(patch.object(s,'live',True))
        s.ground=self.g
        s.goal=np.array([0,30])
        s.lease=monotonic()-1
        s.update(self.im,monotonic())
        self.assertIsNone(s.goal)
        motor.assert_not_called()
        s.prev=self.im
        s.goal=np.array([0,30])
        s.prior=(s.goal.copy(),1,1,3)
        s.lease=monotonic()+.38
        s.update(self.im,monotonic())
        self.assertIsNone(s.goal)
        motor.assert_not_called()

if __name__=='__main__':unittest.main()

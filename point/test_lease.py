import unittest
from unittest.mock import patch
import server as s
from ground import np

class Lease(unittest.TestCase):
    @patch('server.subprocess.Popen')
    def test_independent_heartbeat(self, motor):
        s.live=True
        s.ground=unittest.mock.Mock(drive_ok=True)
        s.goal=np.array([0.,45.])
        s.valid=12
        s.lease=0
        t=s.now()
        s.history.extend([(1,t-1,None,None),(2,t-.215,None,None)])
        req=dict(op='hold',id=s.goal_id,seq=1,tick=2)
        for invalid in [dict(tick=1),dict(id=-1),dict(tick=None)]:
            with self.assertRaises(ValueError):
                s.command({**req,**invalid})
        s.command(req)
        self.assertGreater(s.lease,t)
        s.update(None,t-.42)
        self.assertIsNotNone(s.goal)
        motor.assert_not_called()
        s.command(dict(op='stop'))
        with self.assertRaises(ValueError):s.command(req)
        self.assertEqual(s.lease,0)
        motor.assert_not_called()

if __name__=='__main__':unittest.main()

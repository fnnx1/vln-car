import unittest
from unittest.mock import patch,Mock
import numpy as np
import server as s

class Progress(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(s,'live',True))
        self.enterContext(patch.object(s,'fixed',False))
        self.enterContext(patch.object(s,'turn',None))
        # Simulate a future calibrated chassis for the original planner tests.
        self.enterContext(patch.object(s,'STRAFE_VERIFIED',True))
        s.transition.reset()
        s.ground=Mock(drive_ok=True)
        s.ground.track.side_effect=lambda p,g,t:(t-[0,g],20)
        s.goal=np.array([0.,45.])
        s.steps=s.misses=0
        s.child=s.prior=None
        s.lease=15
        self.clock=patch('server.now',return_value=10.)
        self.t=self.clock.start()
        self.spawn=patch('server.subprocess.Popen')
        self.motor=self.spawn.start()
        self.motor.return_value.poll.return_value=None
        self.motor.return_value.returncode=0
        self.addCleanup(patch.stopall)

    def step(self,dy):
        self.t.return_value+=.4
        s.update(dy,self.t.return_value-.1)

    def test_continuous_until_arrival(self):
        for fixed in (True, False):
            with self.subTest(fixed=fixed), patch.object(s,'fixed',fixed), patch.object(s,'live',True):
                self.motor.reset_mock()
                s.goal=np.array([0.,45.])
                s.steps=s.next_step=0
                s.prior=None
                for _ in range(40):
                    s.lease=self.t.return_value+.48
                    self.step(1)
                self.assertEqual(self.motor.return_value.stdin.write.call_count,39)
                self.assertEqual(s.steps,39)
                self.assertIsNone(s.goal)
                self.assertIn('5 cm',s.msg)

    def test_slow(self):
        for d in [0,.1,.12,.15]: self.step(d)
        self.assertEqual(self.motor.return_value.stdin.write.call_count,4)
        self.assertIsNotNone(s.goal)

    def test_unverified_strafe_never_drives(self):
        for fixed in (True,False):
            for xy in ([[5.,3.]] if fixed else [[6.,45.],[-7.,45.],[5.,3.]]):
                with self.subTest(fixed=fixed,xy=xy), patch.object(s,'fixed',fixed), patch.object(s,'STRAFE_VERIFIED',False):
                    s.goal=np.array(xy)
                    s.lease=self.t.return_value+.48
                    self.step(0)
                    self.assertIsNone(s.goal)
                    self.assertIn('横移待标定',s.msg)
                    self.motor.assert_not_called()

    def floor_pose(self,x,y=85.):
        s.fixed=True
        s.STRAFE_VERIFIED=False
        s.ground.track.side_effect=lambda p,g,t:(np.array(g),20)
        self.t.return_value+=.12
        s.lease=self.t.return_value+.48
        s.update([x,y],self.t.return_value-.1)

    def test_floor_turn_then_straight(self):
        for sign,key in [(1,b'r'),(-1,b'l')]:
            with self.subTest(sign=sign):
                s.stop('reset')
                self.motor.reset_mock()
                s.goal=np.array([sign*25.,85.])
                for x in (25,22,18,13,7,3):
                    self.floor_pose(sign*x)
                self.assertIsNotNone(s.transition.braked)
                self.assertIsNone(s.child)
                writes=self.motor.return_value.stdin.write
                self.assertEqual({c.args[0] for c in writes.call_args_list},{key})
                for _ in range(3): self.floor_pose(-sign*2.)
                self.assertIsNone(s.child)
                self.floor_pose(-sign*2.)
                self.assertEqual(writes.call_args.args[0],b'w')
                self.motor.return_value.terminate.assert_called_once()

    def test_floor_turn_overshoot(self):
        for x in (18,10,4,-9,-9,-9,-9):
            self.floor_pose(x)
        self.assertIsNone(s.goal)
        self.assertIn('越过',s.msg)
        self.assertEqual({c.args[0] for c in self.motor.return_value.stdin.write.call_args_list},{b'r'})

    def test_floor_turn_wrong_way(self):
        self.floor_pose(-20)
        self.floor_pose(-21)
        self.assertIsNone(s.goal)
        self.assertIn('方向相反',s.msg)
        self.motor.return_value.terminate.assert_called_once()

    def test_floor_turn_slow_frame(self):
        self.floor_pose(15)
        s.update(None,self.t.return_value-.4)
        self.floor_pose(2)
        self.assertIsNone(s.child)
        self.assertEqual(s.msg,'等待停稳')

    def test_stall(self):
        for _ in range(5): self.step(0)
        self.assertEqual(self.motor.return_value.stdin.write.call_count,4)
        self.assertIsNone(s.goal)

    def test_reverse(self):
        self.step(0)
        self.step(-1)
        self.assertIsNone(s.goal)
        self.assertEqual(self.motor.return_value.stdin.write.call_count,1)

    def test_coast_before_switch(self):
        s.goal=np.array([6.,45.])
        s.ground.track.side_effect=lambda p,g,t:(np.array(g),20)
        def pose(x,y=45.):
            self.t.return_value+=.12
            s.update([x,y],self.t.return_value-.1)
        pose(6)
        pose(1.4)
        pose(-2.36,50)
        self.assertEqual(s.msg,'等待停稳')
        self.assertEqual(self.motor.return_value.stdin.write.call_count,1)
        for _ in range(4): pose(-2.36,50)
        self.assertEqual(self.motor.return_value.stdin.write.call_args.args[0],b'w')

    def test_no_hunting(self):
        s.ground.track.side_effect=lambda p,g,t:(np.array(g),20)
        def pose(x,y):
            self.t.return_value+=.12
            s.update([x,y],self.t.return_value-.1)
        pose(9,45)
        pose(1,45)
        for _ in range(6): pose(-7,45)
        for i,x in enumerate([-6,-4,3,5,-5,4]): pose(x,44-i)
        keys=[c.args[0].lower() for c in self.motor.return_value.stdin.write.call_args_list]
        self.assertEqual(keys[0],b'd')
        self.assertGreater(len(keys),5)
        self.assertEqual(set(keys[1:]),{b'w'})

    def test_straight_then_trim(self):
        s.ground.track.side_effect=lambda p,g,t:(np.array(g),20)
        for y in [10,7,3,3,3,3,3,3]:
            self.t.return_value+=.12
            s.update([5,y],self.t.return_value-.1)
        keys=[c.args[0].lower() for c in self.motor.return_value.stdin.write.call_args_list]
        self.assertEqual(keys[0],b'w')
        self.assertEqual(keys[-1],b'd')

    def test_retry(self):
        s.ground.track.side_effect=[ValueError(),ValueError(),(s.goal,20)]
        self.step(0)
        self.step(0)
        self.motor.assert_not_called()
        self.step(0)
        self.assertEqual(self.motor.return_value.stdin.write.call_count,1)

if __name__=='__main__':unittest.main()

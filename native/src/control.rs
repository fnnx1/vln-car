// All inputs are monotonic seconds and centimetres. No direct I/O here.
pub const ALIGN_CM: f64 = 2.5;
pub type Pos = [f64; 2];
#[derive(Default)]
pub struct Planner {
    last: Option<(f64, Pos)>,
    speed: Pos,
    still: u32,
    brake: Option<f64>,
    direction: Option<f64>,
    prior: Option<(Pos, usize, f64, f64)>,
}
#[derive(Debug, PartialEq)]
pub enum Action {
    Drive(u8),
    Brake(&'static str),
    Stop(&'static str),
    Wait(&'static str),
    Idle,
}
use Action::*;
impl Planner {
    // A search hint only. Never advance the goal on a prediction.
    pub fn forward_hint(&self, dt: f64) -> f64 {
        if self.direction == Some(0.) && (0.015..=0.35).contains(&dt) {
            (self.speed[1] * dt).clamp(0., 6.)
        } else {
            0.
        }
    }
    pub fn pause(&mut self, now: f64) {
        self.brake = Some(now);
        self.still = 0;
    }
    pub fn step(
        &mut self,
        p: Pos,
        ts: f64,
        now: f64,
        armed: bool,
        moving: bool,
        steps: u32,
    ) -> Action {
        if let Some((t, old)) = self.last {
            let dt = ts - t;
            if (0.015..=0.45).contains(&dt) {
                let v = [(old[0] - p[0]) / dt, (old[1] - p[1]) / dt];
                for (s, u) in self.speed.iter_mut().zip(v) {
                    *s = 0.45 * *s + 0.55 * u;
                }
                self.still = if v[0].hypot(v[1]) < 2. {
                    self.still + 1
                } else {
                    0
                };
            } else {
                self.speed = [0.; 2];
                self.still = 0;
            }
        }
        self.last = Some((ts, p));
        let [x, y] = p;
        let d = x.hypot(y);
        // Leave 1 cm for projection/flow error. Never creep past the
        // existing longitudinal stop line to chase a lateral residual.
        if d <= 4. || (y <= 3.5 && d <= 5.) {
            return Stop("Within 5 cm of the selected floor point");
        }
        if !d.is_finite() || y < 0. || d > 120. {
            return Stop("Exceeded local navigation range");
        }
        if !armed {
            return Idle;
        }
        if let Some(b) = self.brake {
            if now - b > 1.8 {
                return Stop("Stable stop was not confirmed");
            }
            if ts - b < 0.28 || self.still < 3 {
                return Wait("Waiting for the robot to settle");
            }
            self.brake = None;
            self.speed = [0.; 2];
            self.prior = None;
        }
        let dir =
            self.direction
                .get_or_insert_with(|| if x.abs() >= ALIGN_CM { x.signum() } else { 0. });
        if *dir != 0. && !moving {
            if x.abs() < ALIGN_CM {
                *dir = 0.
            } else if x * *dir < 0. {
                return Stop("Turn passed the target; select a new point");
            }
        }
        let yaw = *dir != 0.;
        if !yaw && x.abs() > 12. {
            return Stop("Lateral deviation is too large; select a new point");
        }
        if !yaw && y <= 3.5 {
            return if moving {
                Brake("Straight segment ended; waiting for the robot to settle")
            } else {
                Stop("Lateral motion is uncalibrated; select a point straight ahead")
            };
        }
        let (axis, sign) = if yaw { (0, *dir) } else { (1, 1.) };
        let speed = (self.speed[axis] * sign).max(0.);
        let lead = (speed * ((now - ts).max(0.) + 0.18)).min(if yaw { 10. } else { 5. });
        if yaw && moving && x * sign <= 1. + lead {
            return Brake("Braking from a turn; waiting for the robot to settle");
        }
        if let Some((old, i, s, start)) = self.prior {
            if !yaw && speed > 3. && y <= 3.5 + lead {
                return Brake("Braking early during straight motion");
            }
            let progress = if ts >= start { (old[i] - p[i]) * s } else { 0. };
            if progress < -0.6 {
                return Stop("Motion direction was opposite to the target");
            }
            if progress >= 0.35 {
                self.prior = None
            } else if ts - start >= if steps <= 10 { 1.25 } else { 0.85 } {
                return Stop("Insufficient cumulative progress");
            }
        }
        if !(0.0..=0.35).contains(&(now - ts)) {
            return if moving {
                Brake("Skipping a slow frame; waiting for a new frame")
            } else {
                Wait("Waiting for a new frame")
            };
        }
        self.prior.get_or_insert((p, axis, sign, now));
        Drive(if yaw {
            if sign > 0. {
                b'r'
            } else {
                b'l'
            }
        } else if y < 14. + lead {
            b'W'
        } else {
            b'w'
        })
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn turn_and_settle() {
        for sign in [-1., 1.] {
            let mut p = Planner::default();
            for (i, x) in [25., 22., 18., 13., 7.].into_iter().enumerate() {
                let t = 1. + i as f64 * 0.12;
                let a = p.step([x * sign, 85.], t - 0.1, t, true, i > 0, i as u32);
                if matches!(a, Brake(_)) {
                    p.pause(t);
                    break;
                }
                assert_eq!(a, Drive(if sign > 0. { b'r' } else { b'l' }));
            }
            assert!(p.brake.is_some());
            for i in 1..=4 {
                let t = 1.48 + i as f64 * 0.12;
                let a = p.step([-sign * 2., 85.], t - 0.1, t, true, false, 4);
                if i < 4 {
                    assert!(matches!(a, Wait(_)))
                } else {
                    assert_eq!(a, Drive(b'w'))
                }
            }
        }
    }
    #[test]
    fn wrong_way_timeout_and_arrival() {
        for (x, y, t) in [
            (0., 46., 1.2),
            (0., 45., 2.5),
            (0., 4., 1.2),
            (13., 44., 1.2),
        ] {
            let mut p = Planner::default();
            assert_eq!(p.step([0., 45.], 0.9, 1., true, false, 0), Drive(b'w'));
            assert!(matches!(p.step([x, y], t - 0.1, t, true, true, 1), Stop(_)));
        }
    }
    #[test]
    fn small_offset_and_arrival_margin() {
        let mut p = Planner::default();
        assert_eq!(p.step([3., 60.], 1., 1., true, false, 0), Drive(b'r'));
        let mut p = Planner::default();
        assert_eq!(p.step([1., 4.6], 1., 1., true, false, 0), Drive(b'W'));
        assert!(matches!(
            p.step([1., 3.6], 1.1, 1.1, true, true, 1),
            Stop(_)
        ));
        assert!(matches!(
            p.step([3., 3.5], 1.2, 1.2, true, false, 2),
            Stop(_)
        ));
    }
    #[test]
    fn no_reversal() {
        let mut p = Planner::default();
        assert_eq!(p.step([18., 85.], 0.9, 1., true, false, 0), Drive(b'r'));
        assert!(matches!(
            p.step([4., 85.], 1., 1.1, true, true, 1),
            Brake(_)
        ));
        p.pause(1.1);
        for i in 1..=4 {
            let t = 1.1 + i as f64 * 0.13;
            let a = p.step([-9., 85.], t - 0.1, t, true, false, 1);
            if i == 4 {
                assert!(matches!(a, Stop(_)))
            } else {
                assert!(matches!(a, Wait(_)))
            }
        }
    }
}

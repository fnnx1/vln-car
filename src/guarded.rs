// Floor-only driver. One direction and one scalar magnitude per motor process.
// All timeouts and pipe closures bypass the ramp and request neutral immediately.
use super::{Bus, QUIT, STOP};
use std::{
    io,
    sync::atomic::Ordering,
    time::{Duration, Instant},
};
use vln_car::{drive, Wheels};

const TICK: Duration = Duration::from_millis(30);
const LEASE: Duration = Duration::from_millis(240);
#[derive(Clone, Copy, PartialEq, Debug)]
enum Dir {
    Forward,
    Left,
    Right,
}
impl Dir {
    fn parse(k: u8) -> Option<(Self, i16)> {
        match k {
            b'w' => Some((Self::Forward, 48)),
            b'W' => Some((Self::Forward, 38)),
            b'l' => Some((Self::Left, 32)),
            b'r' => Some((Self::Right, 32)),
            _ => None,
        }
    }
    fn wheels(self, v: i16) -> io::Result<Wheels> {
        let (w, expected, cap) = match self {
            Self::Forward => (drive(v, 0), [v, -v, v, -v], 48),
            Self::Left => (drive(0, -v), [-v; 4], 32),
            Self::Right => (drive(0, v), [v; 4], 32),
        };
        if !(0..=cap).contains(&v) || w != expected {
            return Err(io::Error::other("invalid wheel demand"));
        }
        Ok(w)
    }
}

#[derive(Default)]
struct Ramp {
    v: i16,
    step: i16,
}
impl Ramp {
    fn tick(&mut self, goal: i16, fresh: bool) -> i16 {
        let distance = goal - self.v;
        // Discrete ease-in/out: change slope by at most one unit per tick.
        // A delayed pose must never cause continued acceleration.
        let wanted = if distance > 0 && !fresh {
            0
        } else if distance.abs() <= 2 {
            distance.signum()
        } else {
            2 * distance.signum()
        };
        self.step += (wanted - self.step).clamp(-1, 1);
        if !fresh && self.step > 0 || self.step.signum() != distance.signum() {
            self.step = 0;
        }
        self.v += self.step;
        self.v
    }
}

pub fn run(path: &str) -> io::Result<()> {
    let mut bus = Bus::open(path)?;
    let mut p = libc::pollfd {
        fd: 0,
        events: libc::POLLIN,
        revents: 0,
    };
    let start = Instant::now();
    let mut last = start;
    let mut next = start;
    let mut refresh = start;
    let mut dir = None;
    let mut goal = 0;
    let mut ramp = Ramp::default();
    // Keep bounded TX history in RAM. No log I/O in the motion loop.
    let mut trace = std::collections::VecDeque::with_capacity(128);
    let mut send = |w| -> io::Result<()> {
        // Force each neutral copy through the legacy duplicate-stop filter.
        bus.stop_needed = true;
        let result = bus.send(w);
        if trace.len() == 128 {
            trace.pop_front();
        }
        trace.push_back((start.elapsed().as_millis(), w, result.is_ok()));
        result
    };
    let result = (|| -> io::Result<&str> {
        loop {
            let n = unsafe { libc::poll(&mut p, 1, 5) };
            let now = Instant::now();
            if QUIT.load(Ordering::Relaxed) {
                return Ok("signal");
            }
            if now.duration_since(last) >= LEASE {
                return Ok("timeout");
            }
            if n < 0 || n > 0 && p.revents != libc::POLLIN {
                return Ok("pipe");
            }
            if n > 0 {
                let mut buf = [0u8; 16];
                let len = unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) };
                if len <= 0 {
                    return Ok("closed");
                }
                for &k in &buf[..len as usize] {
                    let Some((d, v)) = Dir::parse(k) else {
                        return Ok("invalid");
                    };
                    if dir.is_some_and(|prev| prev != d) {
                        return Ok("direction change");
                    }
                    dir = Some(d);
                    goal = v;
                }
                last = now;
            }
            let Some(d) = dir else { continue };
            if now < next {
                continue;
            }
            next = now + TICK;
            let old = ramp.v;
            let fresh = now.duration_since(last) < Duration::from_millis(110);
            let v = ramp.tick(goal, fresh);
            if v != old || (fresh && now >= refresh) {
                if (v - old).abs() > 2 {
                    return Err(io::Error::other("wheel step"));
                }
                send(d.wheels(v)?)?;
                refresh = now + Duration::from_millis(90);
            }
        }
    })();
    let mut failed = false;
    for i in 0..3 {
        if i != 0 {
            std::thread::sleep(Duration::from_millis(15));
        }
        failed |= send(STOP).is_err();
    }
    drop(bus);
    eprintln!(
        "floor TX pid={} elapsed_ms,006..009,write_ok {:?} {:?}",
        std::process::id(),
        result,
        trace
    );
    result?;
    if failed {
        return Err(io::Error::other("neutral write failed"));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_ramp() {
        for k in b"lrwW" {
            let (d, target) = Dir::parse(*k).unwrap();
            let mut r = Ramp::default();
            for _ in 0..40 {
                let (old, s) = (r.v, r.step);
                let v = r.tick(target, true);
                assert!((0..=2).contains(&(v - old)) && (s - r.step).abs() <= 1);
                assert!(d.wheels(v).unwrap().iter().all(|x| x.abs() == v));
            }
            assert_eq!(r.v, target);
            assert!(d.wheels(60).is_err());
        }
        let mut r = Ramp::default();
        for _ in 0..5 {
            r.tick(32, true);
        }
        let old = r.v;
        assert_eq!(r.tick(32, false), old);
    }
}

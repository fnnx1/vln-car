// One byte per fresh pose. Never coast on an old command after pipe loss.
use super::{Bus, QUIT, STOP};
use std::{
    io,
    sync::atomic::Ordering,
    time::{Duration, Instant},
};
use vln_car::{drive, Wheels};

fn demand(k: u8) -> Option<Wheels> {
    Some(match k {
        b'l' => drive(0, -40),
        b'r' => drive(0, 40),
        b'w' => drive(60, 0),
        b'W' => drive(42, 0),
        _ => return None,
    })
}

pub fn run(path: &str) -> io::Result<()> {
    let mut bus = Bus::open(path)?;
    let mut p = libc::pollfd {
        fd: 0,
        events: libc::POLLIN,
        revents: 0,
    };
    let mut wheels = STOP;
    let mut target = STOP;
    let mut next = Instant::now();
    let mut deadline = next + Duration::from_millis(240);
    'control: while !QUIT.load(Ordering::Relaxed) && Instant::now() < deadline {
        let n = unsafe { libc::poll(&mut p, 1, 5) };
        if n < 0 || (n > 0 && p.revents != libc::POLLIN) {
            break;
        }
        let now = Instant::now();
        if now >= deadline || QUIT.load(Ordering::Relaxed) {
            break;
        }
        if n > 0 {
            let mut buf = [0u8; 16];
            let len = unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) };
            if len <= 0 {
                break;
            }
            for &k in &buf[..len as usize] {
                let Some(cmd) = demand(k) else {
                    break 'control;
                };
                target = cmd;
            }
            deadline = now + Duration::from_millis(240);
        }
        if now >= next && wheels != target {
            for (v, t) in wheels.iter_mut().zip(target) {
                let limit = if t.abs() < v.abs() { 7 } else { 3 };
                *v += (t - *v).clamp(-limit, limit);
            }
            bus.send(wheels)?;
            next = now + Duration::from_millis(30);
        }
    }
    bus.send(STOP)
}

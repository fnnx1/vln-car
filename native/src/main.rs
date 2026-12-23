mod control;
mod flow;
mod http;
#[cfg(not(target_arch = "arm"))]
mod sim;
mod survey;
mod vision;
use control::{Action, Planner, Pos};
use serde_json::{json, Value};
use std::{
    collections::VecDeque,
    io::{self, Write},
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::Duration,
};
fn now() -> f64 {
    let mut ts = libc::timespec {
        tv_sec: 0,
        tv_nsec: 0,
    };
    assert_eq!(
        unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut ts) },
        0
    );
    ts.tv_sec as f64 + ts.tv_nsec as f64 * 1e-9
}
struct Frame {
    seq: u32,
    ts: f64,
    gray: Vec<u8>,
    jpg: Vec<u8>,
}
#[derive(Default)]
struct State {
    history: VecDeque<Arc<Frame>>,
    shots: Vec<Arc<Frame>>,
    prev: Option<Arc<Frame>>,
    goal: Option<Pos>,
    turn: Option<u8>,
    id: u64,
    valid: i32,
    wide: bool,
    misses: u32,
    rejected: Option<Arc<Frame>>,
    steps: u32,
    lease: f64,
    stationary_after: f64,
    msg: String,
    planner: Planner,
    flow: Option<flow::Flow>,
    motor: Option<Child>,
    port: String,
}
type Shared = Arc<Mutex<State>>;
impl State {
    fn halt(&mut self) {
        if let Some(mut c) = self.motor.take() {
            self.stationary_after = now() + 0.5;
            // Closing the pipe triggers the motor's STOP even on parent exit.
            drop(c.stdin.take());
            thread::spawn(move || {
                let _ = c.wait();
            });
        }
    }
    fn stop(&mut self, msg: &str) {
        let active = self.motor.is_some();
        self.halt();
        if active {
            eprintln!(
                "floor stop t={:.3} steps={} reason={msg}",
                now(),
                self.steps
            );
        }
        self.lease = 0.;
        self.turn = None;
        self.goal = None;
        self.prev = None;
        self.rejected = None;
        self.planner = Planner::default();
        self.id += 1;
        self.msg = msg.into();
    }
    fn command(&mut self, d: &Value) -> Result<(), &'static str> {
        let op = d["op"].as_str().ok_or("请求无效")?;
        if op == "stop" {
            if self.goal.is_some() || self.turn.is_some() {
                self.stop("已取消")
            }
            return Ok(());
        }
        let latest = self.history.back().ok_or("等待画面")?.clone();
        let frame = |k: &str| {
            self.history
                .iter()
                .rev()
                .find(|f| Some(f.seq as u64) == d[k].as_u64())
                .cloned()
                .ok_or("画面过期")
        };
        let t = now();
        let current = d["id"].as_u64() == Some(self.id);
        match op {
            "hold" => {
                if !current
                    || !(self.turn.is_some()
                        || self.goal.is_some()
                            && (self.valid >= 8 || self.lease > 0. && self.misses > 0))
                {
                    return Err("目标或跟踪已失效");
                }
                if self.lease > 0. && t > self.lease {
                    self.stop("按住授权已超时");
                    return Err("按住授权已超时");
                }
                if !(0.0..=0.65).contains(&(t - frame("tick")?.ts)) {
                    return Err("控制链路超时");
                }
                self.lease = t + 0.48;
            }
            _ if self.lease > 0. || self.motor.is_some() || latest.ts < self.stationary_after => {
                return Err("先停车并等待半秒")
            }
            "clear" => self.shots.clear(),
            "view" => {
                if self.shots.len() >= 24 {
                    return Err("已保存 24 张，请先下载并清空");
                }
                if !(0.0..=0.35).contains(&(t - latest.ts))
                    || self
                        .shots
                        .last()
                        .is_some_and(|s| s.seq == latest.seq || s.ts >= latest.ts)
                {
                    return Err("请等待新画面");
                }
                self.shots.push(latest);
            }
            "turn" if current => {
                let k = match d["dir"].as_str() {
                    Some("l") => b'l',
                    Some("r") => b'r',
                    _ => return Err("方向无效"),
                };
                self.stop(if k == b'l' {
                    "已选择左转"
                } else {
                    "已选择右转"
                });
                self.turn = Some(k);
                self.flow = None;
                self.steps = 0;
                self.valid = 0;
            }
            "target" => {
                let f = frame("seq")?;
                if f.ts < self.stationary_after || !(0.0..=0.45).contains(&(t - f.ts)) {
                    return Err("画面过期，请重新选择");
                }
                self.stop("目标未选定");
                self.flow = None;
                let pixel: Pos = serde_json::from_value(d["p"].clone()).map_err(|_| "目标无效")?;
                let p = vision::target(pixel)?;
                self.goal = Some(p);
                self.flow = Some(flow::Flow::new(f.seq, pixel, p));
                self.prev = Some(f);
                self.valid = 0;
                self.misses = 0;
                self.steps = 0;
                self.msg = if p[0].abs() < control::ALIGN_CM {
                    "跟踪中"
                } else if p[0] < 0. {
                    "按住后先向左转，再直行"
                } else {
                    "按住后先向右转，再直行"
                }
                .into();
            }
            _ => return Err("目标已失效"),
        }
        Ok(())
    }
    fn drive(&mut self, k: u8, ts: f64) -> io::Result<()> {
        if self.motor.is_none() {
            self.motor = Some(
                Command::new("./motor")
                    .args(["--floor-guarded", &self.port])
                    .stdin(Stdio::piped())
                    .spawn()?,
            );
        }
        let t = now();
        if self.lease < t || !(0.0..=0.35).contains(&(t - ts)) {
            self.stop("授权或画面超时");
            return Ok(());
        }
        self.motor
            .as_mut()
            .unwrap()
            .stdin
            .as_mut()
            .unwrap()
            .write_all(&[k])?;
        self.steps += 1;
        self.msg = match (k, self.turn.is_some()) {
            (b'l', true) => "左转中",
            (b'r', true) => "右转中",
            (b'l', _) => "左转对准",
            (b'r', _) => "右转对准",
            (b'W', _) => "分段直行 w · 减速",
            _ => "分段直行 w",
        }
        .into();
        Ok(())
    }
    fn check(&mut self, t: f64) {
        if self.lease > 0. && t > self.lease {
            self.stop("按住授权已超时")
        } else if self
            .motor
            .as_mut()
            .is_some_and(|c| !matches!(c.try_wait(), Ok(None)))
        {
            self.stop("控制进程停止或跟踪更新超时")
        }
    }
    fn brake(&mut self) {
        self.halt();
        self.planner.pause(now());
        eprintln!(
            "floor brake t={:.3} steps={} inliers={} xy={:?}",
            now(),
            self.steps,
            self.valid,
            self.goal
        );
    }
    fn apply(&mut self, f: Arc<Frame>, (p, n, wide): (Pos, i32, bool)) {
        let t = now();
        self.check(t);
        if self.goal.is_none() {
            return;
        }
        self.wide = wide;
        if n <= 0 {
            self.valid = 0;
            if self.motor.is_some() {
                self.brake()
            }
            self.rejected = Some(f);
            self.misses += 1;
            if self.misses > 6 {
                self.stop("重匹配失败")
            } else {
                self.msg = format!("暂停重匹配 {}/6", self.misses)
            }
            return;
        }
        if self.misses > 0 {
            self.msg = "已恢复跟踪".into()
        }
        self.misses = 0;
        self.rejected = None;
        self.valid = n;
        self.goal = Some(p);
        let ts = f.ts;
        self.prev = Some(f);
        match self
            .planner
            .step(p, ts, t, self.lease > 0., self.motor.is_some(), self.steps)
        {
            Action::Drive(k) => {
                if self.drive(k, ts).is_err() {
                    self.stop("电机通信异常")
                }
            }
            Action::Brake(msg) => {
                self.brake();
                self.msg = msg.into()
            }
            Action::Stop(msg) => self.stop(msg),
            Action::Wait(msg) => self.msg = msg.into(),
            Action::Idle => {}
        }
    }
}
fn update(shared: &Shared, f: Arc<Frame>, backend: i32) {
    let mut s = shared.lock().unwrap();
    if s.history.len() == 25 {
        s.history.pop_front();
    }
    s.history.push_back(f.clone());
    let t = now();
    s.check(t);
    if !(0.0..=0.35).contains(&(t - f.ts)) {
        if s.turn.is_some() && s.lease > 0. {
            s.stop("旋转授权或画面超时")
        } else if s.goal.is_some() {
            if s.motor.is_some() {
                s.brake()
            }
            s.msg = "等待新帧".into()
        }
        return;
    }
    if let Some(k) = s.turn {
        if s.lease > 0. && s.drive(k, f.ts).is_err() {
            s.stop("电机通信异常")
        }
    } else if let (Some(p), Some(a)) = (s.goal, s.prev.clone()) {
        let id = s.id;
        let hint = s.planner.forward_hint(f.ts - a.ts);
        let rejected = s.rejected.clone();
        drop(s);
        // Same target and reference, same pixels: count the miss without
        // running identical flow searches again. New frames still retry.
        let result = if rejected.is_some_and(|last| last.gray == f.gray) {
            (p, 0, true, [0.; 4])
        } else {
            vision::estimate(&a, &f, p, backend, hint)
        };
        let mut s = shared.lock().unwrap();
        if result.1 < 0 {
            s.stop("视觉硬件异常");
            panic!("vision failure")
        }
        // A concurrent release or new selection invalidates the in-flight estimate.
        if s.id == id {
            let (point, n, wide, transform) = result;
            if let Some(flow) = &mut s.flow {
                flow.record(f.seq, n, transform);
            }
            s.apply(f, (point, n, wide))
        }
    }
}
#[cfg(not(target_arch = "arm"))]
fn source() -> (String, i32, impl FnMut() -> Frame) {
    let args: Vec<_> = std::env::args().collect();
    assert_eq!(args[1], "--simulate");
    assert!(args[2].starts_with("/dev/pts/") && args[2][9..].parse::<u32>().is_ok());
    let jpg = std::fs::read(&args[3]).unwrap();
    let mut seq = 0;
    (args[2].clone(), 1, move || {
        thread::sleep(Duration::from_millis(50));
        seq += 1;
        Frame {
            seq,
            ts: now(),
            gray: vision::image(&jpg),
            jpg: jpg.clone(),
        }
    })
}
#[cfg(target_arch = "arm")]
fn source() -> (String, i32, impl FnMut() -> Frame) {
    use std::os::fd::AsRawFd;
    assert_eq!(std::env::args().nth(1).as_deref(), Some("--floor-pl"));
    extern "C" {
        fn dma_init() -> i32;
    }
    assert_eq!(unsafe { dma_init() }, 0);
    // Discard elevated privileges before opening the camera, HTTP or motor.
    let uid: u32 = std::env::var("SUDO_UID").unwrap().parse().unwrap();
    let gid: u32 = std::env::var("SUDO_GID").unwrap().parse().unwrap();
    assert_ne!(uid, 0);
    unsafe {
        let name = libc::getpwuid(uid);
        assert!(!name.is_null());
        let video = libc::getgrnam(c"video".as_ptr());
        assert!(!video.is_null());
        let group = (*video).gr_gid;
        assert_eq!(libc::initgroups((*name).pw_name, gid), 0);
        assert_eq!(libc::setgid(group), 0);
        assert_eq!(libc::setuid(uid), 0);
    }
    let port = "/dev/ttyUSB0";
    let file = std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(port)
        .unwrap();
    assert_eq!(
        unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) },
        0
    );
    (port.into(), 2, vision::camera())
}
fn main() {
    #[cfg(not(target_arch = "arm"))]
    if std::env::args().nth(1).as_deref() == Some("--room") {
        vision::init();
        return sim::run();
    }
    vision::init();
    let (port, backend, mut grab) = source();
    let shared = Arc::new(Mutex::new(State {
        port,
        msg: "实车待命 · 点选前方地面".into(),
        ..State::default()
    }));
    let first = Arc::new(grab());
    let check = vision::estimate(
        &first,
        &first,
        [0., 45.],
        if backend == 2 { 3 } else { 1 },
        0.,
    );
    assert!(check.1 >= 0);
    http::serve(shared.clone());
    loop {
        update(&shared, Arc::new(grab()), backend)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn frame(seq: u32, age: f64) -> Arc<Frame> {
        Arc::new(Frame {
            seq,
            ts: now() - age,
            gray: vec![],
            jpg: vec![],
        })
    }
    #[test]
    fn loss_retry_and_reacquisition() {
        let p = [0., 40.];
        let mut s = State {
            goal: Some(p),
            ..State::default()
        };
        for i in 1..=6 {
            s.apply(frame(i, 0.05), (p, 0, true));
            assert!(s.goal.is_some());
            assert_eq!(s.valid, 0)
        }
        s.apply(frame(7, 0.05), (p, 13, true));
        assert_eq!(s.misses, 0);
        assert_eq!(s.valid, 13);
        for i in 8..=14 {
            s.apply(frame(i, 0.05), (p, 0, true));
        }
        assert!(s.goal.is_none());
        assert!(s.motor.is_none());
    }
    #[test]
    fn duplicate_rejected_frame_never_advances_or_rearms() {
        let target = [0., 45.];
        let state = Arc::new(Mutex::new(State {
            goal: Some(target),
            prev: Some(frame(1, 0.1)),
            rejected: Some(frame(2, 0.05)),
            misses: 1,
            ..State::default()
        }));
        // Empty test buffers are identical. Calling the C++ matcher would
        // trip the frame-length assertion in vision::estimate.
        update(&state, frame(3, 0.), 1);
        let s = state.lock().unwrap();
        assert_eq!(s.goal, Some(target));
        assert_eq!(s.prev.as_ref().unwrap().seq, 1);
        assert_eq!(s.misses, 2);
        assert!(s.motor.is_none());
    }
    #[test]
    fn heartbeat_uses_tick_and_cannot_revive_stopped_goal() {
        let mut s = State {
            goal: Some([0., 40.]),
            valid: 12,
            ..State::default()
        };
        s.history.extend([frame(1, 1.), frame(2, 0.215)]);
        let mut hold = json!({"op":"hold","id":0,"seq":1,"tick":1});
        assert!(s.command(&hold).is_err());
        hold["tick"] = json!(2);
        s.command(&hold).unwrap();
        assert!(s.lease > now());
        s.command(&json!({"op":"stop"})).unwrap();
        assert!(s.command(&hold).is_err());
        assert_eq!(s.lease, 0.);
    }
    #[test]
    fn expired_turn_frames_never_start_motor() {
        let s = Arc::new(Mutex::new(State {
            turn: Some(b'l'),
            lease: now() + 0.48,
            ..State::default()
        }));
        update(&s, frame(1, 0.4), 1);
        let st = s.lock().unwrap();
        assert!(st.turn.is_none() && st.motor.is_none());
        assert_eq!(st.steps, 0);
    }
    #[test]
    fn survey_bound_and_duplicate() {
        let mut s = State::default();
        for i in 0..24 {
            s.history.push_back(frame(i, 0.3 - i as f64 * 0.01));
            s.command(&json!({"op":"view"})).unwrap();
            assert!(s.command(&json!({"op":"view"})).is_err());
        }
        s.history.push_back(frame(25, 0.01));
        assert!(s.command(&json!({"op":"view"})).is_err());
        assert_eq!(s.shots.len(), 24);
    }
}

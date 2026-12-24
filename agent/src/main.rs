mod board;
mod cloud;
mod mind;
mod protocol;
use anyhow::{bail, ensure, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use mind::Mind;
use serde_json::{json, Value as V};
use std::{
    io::{self, BufRead},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
type Job = thread::JoinHandle<Result<(Mind, V, image::RgbImage)>>;
enum Phase {
    Ready,
    Deciding(u64, Job),
    Moving(u64, Instant),
    Settling(Instant, u64),
    Finished,
}
struct Mission {
    mind: Option<Mind>,
    phase: Phase,
    lines: Vec<String>,
    log: mpsc::Receiver<String>,
    last: Instant,
    action: V,
    source: V,
    event: String,
    epoch: V,
    session: V,
    preview: bool,
}
fn idle(s: &V) -> bool {
    s["active"] == false && s["turn"].is_null() && s["xy"].is_null()
}
fn jpg(s: &V) -> Result<Vec<u8>> {
    Ok(STANDARD.decode(s["jpg"].as_str().ok_or(anyhow::anyhow!("No JPEG"))?)?)
}
impl Mission {
    fn new(s: &V, key: String, preview: bool) -> Result<Self> {
        let (tx, rx) = mpsc::channel();
        let task = s["task"]
            .as_str()
            .filter(|t| !t.trim().is_empty())
            .ok_or(anyhow::anyhow!("Empty task"))?;
        ensure!(idle(s), "Controller busy");
        let mind = Mind::new(task.into(), key, &s["calibration"], tx)?;
        Ok(Self {
            mind: Some(mind),
            phase: Phase::Ready,
            lines: vec![],
            log: rx,
            last: Instant::now(),
            action: V::Null,
            source: V::Null,
            event: "Task started".into(),
            epoch: s["cancel_epoch"].clone(),
            session: s["session"].clone(),
            preview,
        })
    }
    fn say(&mut self, line: String) {
        eprintln!("{line}");
        self.lines.push(line);
        if self.lines.len() > 160 {
            self.lines.remove(0);
        }
    }
    fn drain(&mut self) {
        while let Ok(line) = self.log.try_recv() {
            self.say(line)
        }
    }
    fn tick(&mut self, s: &V) -> Result<V> {
        let now = Instant::now();
        ensure!(
            now.duration_since(self.last).as_secs_f64() < 1.
                && s["session"] == self.session
                && s["cancel_epoch"] == self.epoch
                && s["cancel"] != true,
            "Control interrupted"
        );
        self.last = now;
        ensure!(
            s["age"].as_f64().unwrap_or(0.) <= 450.,
            "Stale camera frame"
        );
        ensure!(s["error"].is_null(), "Controller rejected command");
        let id = s["id"]
            .as_u64()
            .ok_or(anyhow::anyhow!("Missing controller ID"))?;
        let seq = s["seq"]
            .as_u64()
            .ok_or(anyhow::anyhow!("Missing frame ID"))?;
        match &self.phase {
            Phase::Ready => {
                ensure!(idle(s), "Controller busy");
                let mut mind = self.mind.take().unwrap();
                let (bytes, state, a, source, event) = (
                    jpg(s)?,
                    s.clone(),
                    self.action.clone(),
                    self.source.clone(),
                    self.event.clone(),
                );
                self.phase = Phase::Deciding(
                    id,
                    thread::spawn(move || {
                        let (a, view) = mind.decide(bytes, state, a, source, event)?;
                        Ok((mind, a, view))
                    }),
                );
            }
            Phase::Deciding(initial, job) => {
                ensure!(
                    idle(s) && *initial == id,
                    "Controller changed while deciding"
                );
                if !job.is_finished() || s["jpg"].is_null() {
                    return Ok(V::Null);
                }
                let Phase::Deciding(_, job) = std::mem::replace(&mut self.phase, Phase::Finished)
                else {
                    unreachable!()
                };
                let (mind, a, view) = job
                    .join()
                    .map_err(|_| anyhow::anyhow!("Decision worker failed"))??;
                self.drain();
                self.mind = Some(mind);
                self.action = a.clone();
                let k = a["type"].as_str().unwrap();
                if self.preview || matches!(k, "finish" | "ask_user") {
                    return Ok(V::Null);
                }
                if k == "observe" {
                    self.event = "Observation refresh".into();
                    self.phase = Phase::Settling(now, seq);
                    return Ok(V::Null);
                }
                ensure!(
                    !mind::changed(&view, &mind::decode(&jpg(s)?)?),
                    "Scene changed while deciding"
                );
                self.source = json!(seq);
                let (ms, cmd) = if k == "move_to" {
                    (
                        15000,
                        json!({"op":"target","id":id,"seq":seq,"p":protocol::pixels(&a)}),
                    )
                } else {
                    ensure!(
                        matches!(k, "rotate_left" | "rotate_right"),
                        "Action unavailable"
                    );
                    (
                        a["duration_ms"].as_u64().unwrap(),
                        json!({"op":"turn","id":id,"dir":if k=="rotate_left"{"l"}else{"r"}}),
                    )
                };
                self.phase = Phase::Moving(id + 1, now + Duration::from_millis(ms));
                return Ok(cmd);
            }
            Phase::Moving(expected, until) => {
                let turn = self.action["type"] != "move_to";
                let ended = if turn {
                    s["turn"].is_null()
                } else {
                    s["xy"].is_null()
                };
                if ended || now >= *until {
                    self.event = if ended {
                        s["msg"].as_str().unwrap_or("Action interrupted").into()
                    } else if turn {
                        "Rotation ended; heading change unconfirmed".into()
                    } else {
                        "Step timeout".into()
                    };
                    ensure!(idle(s) || id == *expected, "Controller ownership changed");
                    ensure!(
                        !matches!(
                            self.event.as_str(),
                            "Cancelled"
                                | "Motor communication error"
                                | "Vision hardware error"
                                | "Control process stopped or tracking update timed out"
                                | "Hold authorization timed out"
                                | "Turn authorization or frame timed out"
                                | "Authorization or frame timed out"
                        ),
                        "Controller aborted"
                    );
                    self.phase = Phase::Settling(now + Duration::from_millis(600), seq);
                    if !idle(s) {
                        return Ok(json!({"op":"stop","id":id}));
                    }
                } else {
                    ensure!(id == *expected, "Controller ownership changed");
                    if turn || s["valid"].as_i64().unwrap_or(0) >= 8 {
                        return Ok(json!({"op":"hold","id":id,"tick":seq}));
                    }
                }
            }
            Phase::Settling(until, prev) => {
                if now >= *until && seq > *prev && idle(s) {
                    self.phase = Phase::Ready
                }
            }
            Phase::Finished => {}
        }
        Ok(V::Null)
    }
    fn step(&mut self, s: &V) -> V {
        self.drain();
        let cmd = match self.tick(s) {
            Ok(cmd) => cmd,
            Err(e) => {
                let own = matches!(self.phase,Phase::Moving(id,_) if s["id"]==id);
                self.say(format!("Stopped: {e}"));
                self.phase = Phase::Finished;
                if own {
                    json!({"op":"stop","id":s["id"]})
                } else {
                    V::Null
                }
            }
        };
        let phase = match self.phase {
            Phase::Ready | Phase::Deciding(..) => "Deciding",
            Phase::Moving(..) => "Moving",
            Phase::Settling(..) => "Stopping",
            Phase::Finished => "Finished",
        };
        json!({"phase":phase,"lines":self.lines,"cmd":cmd})
    }
}
fn main() -> Result<()> {
    let mode = std::env::args().nth(1);
    if mode.as_deref() != Some("--sim") {
        return match mode.as_deref() {
            Some("--preview") => board::run(true),
            Some("--live") => board::run(false),
            _ => bail!("Use --sim, --preview or --live"),
        };
    }
    let mut mission = None;
    for line in io::stdin().lock().lines() {
        let mut s: V = serde_json::from_str(&line?)?;
        if mission.is_none() {
            let key = s["key"].take().as_str().unwrap_or("").to_owned();
            mission = Some(Mission::new(&s, key, false)?)
        }
        let reply = mission.as_mut().unwrap().step(&s);
        println!("{reply}");
        if reply["phase"] == "Finished" {
            break;
        }
    }
    Ok(())
}

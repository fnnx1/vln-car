mod board;
mod cloud;
mod evidence;
mod mind;
mod protocol;
mod scan;
mod width_guides;
use anyhow::{bail, ensure, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use mind::Mind;
use scan::{Optics, Scan};
use serde_json::{json, Value as V};
use std::{
    io::{self, BufRead},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
type Job = thread::JoinHandle<Result<(Mind, V, image::RgbImage)>>;
enum Phase {
    StartScan,
    Scanning(u64, Box<Scan>),
    VerifyScan(u64, Option<Instant>, u64, Box<Scan>),
    Stitching(u64, thread::JoinHandle<Result<scan::Survey>>),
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
    paused: bool,
    resuming: bool,
    resume_after: Instant,
    preview: bool,
    scan_only: bool,
    sample: Option<V>,
    panorama: Option<String>,
}
fn idle(s: &V) -> bool {
    s["active"] == false && s["turn"].is_null() && s["xy"].is_null()
}
fn jpg(s: &V) -> Result<Vec<u8>> {
    Ok(STANDARD.decode(s["jpg"].as_str().ok_or(anyhow::anyhow!("No JPEG"))?)?)
}
impl Mission {
    fn new(
        s: &V,
        key: String,
        expert: Option<String>,
        preview: bool,
        optics: Option<Optics>,
    ) -> Result<Self> {
        let (tx, rx) = mpsc::channel();
        let task = s["task"]
            .as_str()
            .filter(|t| !t.trim().is_empty())
            .ok_or(anyhow::anyhow!("Empty task"))?;
        ensure!(idle(s), "Controller busy");
        let executor = cloud::Executor::parse(s["executor"].as_str().unwrap_or("deepseek"))?;
        let format = scan::Format::parse(&s["scanFormat"])?;
        let scan_only = s["mode"] == "scan";
        let plan_only = s["mode"] == "plan";
        if !scan_only && !plan_only && std::env::var_os("VLN_DA3").is_some() {
            ensure!(
                s["calibration"].is_null(),
                "DA3 board calibration unavailable"
            );
            ensure!(s["widthGuides"] != true, "DA3 requires original photos");
        }
        let start_scan = scan_only || s["scanFirst"] == true;
        ensure!(
            !start_scan || (!preview && optics.is_some()),
            "Scan unavailable"
        );
        ensure!(!plan_only || expert.is_some(), "Missing expert key");
        ensure!(
            scan_only || plan_only || !key.is_empty(),
            "Missing navigation key"
        );
        ensure!(
            scan_only || plan_only || cloud::valid_key(&key),
            "Invalid InferMesh key format"
        );
        ensure!(
            expert.as_deref().is_none_or(cloud::valid_key),
            "Invalid expert key format"
        );
        let mut mind = Mind::new(task.into(), key, executor, &s["calibration"], tx)?;
        mind.width_guides =
            s["widthGuides"] == true && s["calibration"].is_null() && !scan_only && !plan_only;
        mind.optics = optics;
        mind.scan_format = format;
        mind.expert = expert;
        mind.plan_only = plan_only;
        mind.require_travel = s["requireTravel"] == true;
        Ok(Self {
            mind: Some(mind),
            phase: if start_scan {
                Phase::StartScan
            } else {
                Phase::Ready
            },
            paused: false,
            resuming: false,
            resume_after: Instant::now(),
            scan_only,
            sample: None,
            panorama: None,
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
    fn show_sample(&mut self, sample: &scan::Sample) -> Result<()> {
        let index = &sample.label["clockwise_view"];
        self.say(format!("Clockwise view {index}"));
        if self.session.is_null() {
            return Ok(());
        }
        self.sample =
            Some(json!({"index":index,"jpg":STANDARD.encode(std::fs::read(&sample.path)?)}));
        Ok(())
    }
    fn start_scan(&mut self, s: &V, id: u64, seq: u64, now: Instant) -> Result<V> {
        ensure!(idle(s), "Controller busy");
        let mind = self.mind.as_mut().unwrap();
        let lens = mind
            .optics
            .ok_or(anyhow::anyhow!("Scan requires camera calibration"))?;
        let scan = Box::new(Scan::new(
            lens,
            mind.scan_folder(),
            &mind::decode(&jpg(s)?, mind.height)?,
            seq,
            now,
        )?);
        self.show_sample(scan.latest())?;
        self.source = json!(seq);
        self.action = json!({"type":"scan_clockwise"});
        self.phase = Phase::Scanning(id + 1, scan);
        Ok(json!({"op":"turn","id":id,"dir":"r"}))
    }
    fn tick(&mut self, s: &V) -> Result<V> {
        let now = Instant::now();
        // Only the simulator transport supplies these controls. Cancel always wins.
        if s["session"] == self.session && s["cancel"] != true {
            if s["pauseAgent"] == true {
                if !self.paused {
                    self.say("Paused. Pending actions revoked.".into());
                }
                self.resume_after = now + Duration::from_millis(600);
                self.paused = true;
                self.resuming = false;
            }
            if self.paused {
                self.last = now;
                self.epoch = s["cancel_epoch"].clone();
                if !idle(s) {
                    return Ok(json!({"op":"stop","id":s["id"]}));
                }
                self.resuming |= s["resumeAgent"] == true && s["pauseAgent"] != true;
                if !self.resuming || now < self.resume_after {
                    return Ok(V::Null);
                }
                if let Phase::Deciding(_, job) = &self.phase {
                    if !job.is_finished() {
                        return Ok(V::Null);
                    }
                    let Phase::Deciding(_, job) =
                        std::mem::replace(&mut self.phase, Phase::Finished)
                    else {
                        unreachable!()
                    };
                    let (mind, _, _) = job
                        .join()
                        .map_err(|_| anyhow::anyhow!("Decision worker failed"))??;
                    let planned = mind.plan_only;
                    self.mind = Some(mind);
                    if planned {
                        // The one-time planner has already completed. Never invoke an executor.
                        self.paused = false;
                        return Ok(V::Null);
                    }
                }
                let interrupted_scan = matches!(
                    self.phase,
                    Phase::Scanning(..) | Phase::VerifyScan(..) | Phase::Stitching(..)
                );
                let restart = self.scan_only || matches!(self.phase, Phase::StartScan);
                self.mind
                    .as_mut()
                    .unwrap()
                    .interrupted(interrupted_scan || self.action["type"] == "move_to");
                self.action = V::Null;
                self.source = V::Null;
                self.event="Resumed after interruption. Previous action may be incomplete or unexecuted. Recheck pose and clearance from fresh evidence.".into();
                self.paused = false;
                self.resuming = false;
                self.say("Resumed. Discarded pending action.".into());
                self.phase = if restart {
                    Phase::StartScan
                } else {
                    Phase::Settling(
                        now + Duration::from_millis(600),
                        s["seq"].as_u64().unwrap_or_default(),
                    )
                };
                return Ok(V::Null);
            }
        }
        ensure!(
            now.duration_since(self.last).as_secs_f64() < 1.
                && s["session"] == self.session
                && s["cancel_epoch"] == self.epoch
                && s["cancel"] != true,
            "Control interrupted"
        );
        self.last = now;
        let age_ms = s["age"].as_f64().unwrap_or(0.);
        ensure!((0.0..=450.).contains(&age_ms), "Stale camera frame");
        ensure!(s["error"].is_null(), "Controller rejected command");
        let id = s["id"]
            .as_u64()
            .ok_or(anyhow::anyhow!("Missing controller ID"))?;
        let seq = s["seq"]
            .as_u64()
            .ok_or(anyhow::anyhow!("Missing frame ID"))?;
        match &mut self.phase {
            Phase::StartScan => return self.start_scan(s, id, seq, now),
            Phase::Scanning(expected, scan) => {
                ensure!(
                    id == *expected && s["turn"] == "r" && s["xy"].is_null(),
                    "Scan interrupted"
                );
                scan.check_time(now)?;
                if !scan.lost(now) && scan.same_frame(seq) {
                    return Ok(V::Null);
                }
                let height = self.mind.as_ref().unwrap().height;
                let old = scan.latest().label.clone();
                if scan.lost(now)
                    || scan.update(&mind::decode(&jpg(s)?, height)?, seq, now)?
                    || scan.lost(now)
                {
                    let Phase::Scanning(_, scan) =
                        std::mem::replace(&mut self.phase, Phase::Finished)
                    else {
                        unreachable!()
                    };
                    if scan.unmatched() {
                        self.say("Visual overlap lost. Stopping for a partial scan.".into());
                    }
                    self.phase = Phase::VerifyScan(id + 1, None, seq, scan);
                    return Ok(json!({"op":"stop","id":id}));
                }
                if scan.unmatched() {
                    return Ok(V::Null);
                }
                if old != scan.latest().label {
                    let sample = scan.latest().clone();
                    self.show_sample(&sample)?;
                }
                return Ok(json!({"op":"hold","id":id,"tick":seq}));
            }
            Phase::VerifyScan(expected, until, prev, _) => {
                ensure!(id == *expected && idle(s), "Scan stop not confirmed");
                let until = until.get_or_insert_with(|| now + Duration::from_millis(600));
                ensure!(
                    now < *until + Duration::from_secs(1),
                    "Missing settled scan image"
                );
                if now >= *until + Duration::from_secs_f64(age_ms / 1000.) && seq > *prev {
                    let Phase::VerifyScan(_, _, _, scan) =
                        std::mem::replace(&mut self.phase, Phase::Finished)
                    else {
                        unreachable!()
                    };
                    let mind = self.mind.as_mut().unwrap();
                    let stopped = mind::decode(&jpg(s)?, mind.height)?;
                    let survey = if scan.unmatched() {
                        scan.partial(seq, mind.scan_format)?
                    } else {
                        scan.finish(&stopped, seq, mind.scan_format)?
                    };
                    self.event = if survey.partial {
                        format!("Partial clockwise scan ({} views). Stopped after visual overlap loss. Heading unconfirmed.",survey.samples.len())
                    } else {
                        format!("Clockwise scan complete ({} views). Visual return confirmed after stop.",survey.samples.len())
                    };
                    if !survey.partial && mind.scan_format == scan::Format::Panorama {
                        self.phase = Phase::Stitching(id, thread::spawn(move || survey.stitch()));
                    } else {
                        mind.survey = Some(survey);
                        if !self.scan_only {
                            self.phase = Phase::Ready;
                        }
                    }
                    self.say(self.event.clone());
                }
            }
            Phase::Stitching(expected, job) => {
                ensure!(
                    id == *expected && idle(s),
                    "Controller changed during stitching"
                );
                if !job.is_finished() {
                    return Ok(V::Null);
                }
                let Phase::Stitching(_, job) = std::mem::replace(&mut self.phase, Phase::Finished)
                else {
                    unreachable!()
                };
                let survey = job
                    .join()
                    .map_err(|_| anyhow::anyhow!("Panorama worker failed"))??;
                if !self.session.is_null() {
                    self.panorama =
                        Some(STANDARD.encode(std::fs::read(survey.panorama.as_ref().unwrap())?));
                }
                self.say("360 panorama ready. Front at center, rear at both edges.".into());
                if !self.scan_only {
                    self.mind.as_mut().unwrap().survey = Some(survey);
                    self.phase = Phase::Ready;
                }
            }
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
                let height = mind.height;
                self.mind = Some(mind);
                self.action = a.clone();
                if self.preview || self.mind.as_ref().unwrap().plan_only {
                    return Ok(V::Null);
                }
                let k = a["type"].as_str().unwrap();
                if matches!(k, "finish" | "ask_user") {
                    return Ok(V::Null);
                }
                if k == "observe" {
                    self.event = "Observation refresh".into();
                    self.phase = Phase::Settling(now, seq);
                    return Ok(V::Null);
                }
                ensure!(
                    !mind::changed(&view, &mind::decode(&jpg(s)?, height)?),
                    "Scene changed while deciding"
                );
                if k == "scan_clockwise" {
                    return self.start_scan(s, id, seq, now);
                }
                self.source = json!(seq);
                let (ms, cmd) = if k == "move_to" {
                    (
                        15000,
                        json!({"op":"target","id":id,"seq":seq,"p":protocol::pixels(&a,height)}),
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
                let own =
                    matches!(self.phase,Phase::Moving(id,_) | Phase::Scanning(id,_) if s["id"]==id);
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
            Phase::Stitching(..) => "Stitching",
            Phase::Settling(..) | Phase::VerifyScan(..) => "Stopping",
            Phase::StartScan | Phase::Scanning(..) => "Scanning",
            Phase::Finished => "Finished",
        };
        let phase = if self.paused && phase != "Finished" {
            if self.resuming {
                "Resuming"
            } else {
                "Paused"
            }
        } else {
            phase
        };
        let mut reply = json!({"phase":phase,"lines":self.lines,"cmd":cmd});
        if phase == "Finished" && !self.preview {
            match self.action["type"].as_str() {
                Some("finish") => {
                    reply["outcome"] = self.action["status"].as_str().unwrap_or("confirmed").into()
                }
                Some("ask_user") => reply["outcome"] = json!("unresolved"),
                _ => {}
            }
        }
        if let Some(sample) = self.sample.take() {
            reply["sample"] = sample;
        }
        if let Some(data) = self.panorama.take() {
            reply["panorama"] = json!(data);
        }
        reply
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
            let field = if s["executor"] == "official" {
                "deepseekKey"
            } else {
                "infermeshKey"
            };
            let key = s[field].take().as_str().unwrap_or("").to_owned();
            let expert = s["expertKey"].take().as_str().map(str::to_owned);
            mission = Some(Mission::new(
                &s,
                key,
                expert,
                false,
                Some(Optics::simulated()),
            )?)
        }
        let reply = mission.as_mut().unwrap().step(&s);
        println!("{reply}");
        if reply["phase"] == "Finished" {
            break;
        }
    }
    Ok(())
}

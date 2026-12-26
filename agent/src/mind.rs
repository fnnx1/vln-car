use crate::{
    cloud::{
        append, Cloud,
        Part::{Photo, Text, Vehicle},
        Turn,
    },
    evidence,
    protocol::*,
};
use anyhow::{ensure, Result};
use image::{
    imageops::{self, FilterType},
    Rgb, RgbImage,
};
use serde_json::{json, Value as V};
use std::{
    collections::VecDeque, fs, os::unix::fs::DirBuilderExt, sync::mpsc::Sender, time::Instant,
};

pub(crate) fn mission_prefix(task: &str, simulated: bool) -> Vec<crate::cloud::Part> {
    let mut parts = vec![Text(json!({"task":task}))];
    let refs: &[(&str, &'static [u8])] = if simulated {
        &[
            (
                "Exterior and front camera",
                include_bytes!("../vehicle_camera.png"),
            ),
            (
                "Top view and body offsets",
                include_bytes!("../vehicle_top.png"),
            ),
            (
                "Side view and ground blind area",
                include_bytes!("../vehicle_side.png"),
            ),
        ]
    } else {
        &[(
            "Simulated robot exterior only. No image_id. Camera observations follow.",
            include_bytes!("../vehicle.png"),
        )]
    };
    for &(label, bytes) in refs {
        parts.extend([Text(json!({"vehicle_reference":label})), Vehicle(bytes)]);
    }
    parts
}

pub fn decode(bytes: &[u8], height: u32) -> Result<RgbImage> {
    let im = image::load_from_memory_with_format(bytes, image::ImageFormat::Jpeg)?.into_rgb8();
    ensure!(
        im.dimensions() == (640, height),
        "Expected 640x{height} sensor JPEG"
    );
    Ok(imageops::rotate180(&im))
}
fn thumb(im: &RgbImage) -> RgbImage {
    imageops::resize(im, 64, im.height() / 10, FilterType::Triangle)
}
pub fn changed(old: &RgbImage, new: &RgbImage) -> bool {
    let b = thumb(new);
    old.as_raw()
        .as_chunks::<192>()
        .0
        .iter()
        .zip(b.as_raw().as_chunks::<192>().0.iter())
        .any(|(a, b)| {
            a.iter()
                .zip(b)
                .map(|(x, y)| x.abs_diff(*y) as usize)
                .sum::<usize>()
                > 192 * 35
        })
}
#[derive(Default)]
struct Progress {
    turns: u32,
    moves: u64,
    observed_travel: bool,
    refresh: u32,
    stalls: u32,
    last: String,
    views: VecDeque<(u64, RgbImage)>,
}
impl Progress {
    fn update(&mut self, i: u64, v: RgbImage, a: &V, event: &str) -> V {
        let k = a["type"].as_str().unwrap_or("");
        self.turns = if k.starts_with("rotate_") || k == "scan_clockwise" {
            self.turns + 1
        } else {
            0
        };
        self.refresh = if k == "observe" { self.refresh + 1 } else { 0 };
        if k == "move_to" {
            self.moves += 1;
            self.last = evidence::event(event).into();
            self.views.clear();
            self.stalls = if event.starts_with("Insufficient cumulative progress") {
                self.stalls + 1
            } else {
                0
            }
        }
        let mut revisit = vec![];
        let mut best = 12 * 48 * 32 * 3;
        let textured = (0..3).any(|c| {
            let (mut sum, mut sq) = (0., 0.);
            for p in v.pixels().take(2048) {
                let x = p[c] as f64;
                sum += x;
                sq += x * x
            }
            sq / 2048. - (sum / 2048.).powi(2) > 324.
        });
        if self.turns > 0 && textured {
            for (j, old) in self.views.iter().filter(|(j, _)| i - j >= 3) {
                for dx in 0..=16 {
                    let mut err = 0;
                    for y in 0..32 {
                        let row = |x: usize| (y * 64 + x) * 3..(y * 64 + x + 48) * 3;
                        err += v.as_raw()[row(8)]
                            .iter()
                            .zip(&old.as_raw()[row(dx)])
                            .map(|(x, y)| x.abs_diff(*y) as usize)
                            .sum::<usize>();
                        if err >= best {
                            break;
                        }
                    }
                    if err < best {
                        best = err;
                        revisit = vec![*j, i]
                    }
                }
            }
        }
        self.views.push_back((i, v));
        if self.views.len() > 48 {
            self.views.pop_front();
        }
        json!({"repeated_turns":self.turns >= 3,"repeated_stalls":self.stalls >= 2,
               "last_move_result":self.last,"possible_view_revisit":revisit})
    }
}

fn navigation_prompts(cal: &V) -> Result<(String, String, V, String)> {
    let (geometry, band) = if cal.is_null() {
        (
            serde_json::from_str::<V>(include_str!("../sim_geometry.json"))?,
            json!([58, 91]),
        )
    } else {
        let band = cal["band"].clone();
        ensure!(
            band[0].is_number() && band[1].is_number() && cal["samples"].is_array(),
            "Missing board calibration"
        );
        let edges: Vec<_> = cal["samples"]
            .as_array()
            .unwrap()
            .iter()
            .map(|sample| &sample[1])
            .collect();
        let geo = "Real robot. Fixed low front camera. Field of view and near blind area unverified. Do not infer them from the rendering. Check floor contacts. Do not assume x=50 is straight.";
        (
            json!({
                "camera":geo, "geometry":geo,
                "span":format!("Straight body projection on level floor, near to far. Each row is [left edge, center, right edge] in image percent [x,y]. Allow steering margin. {}",json!(edges)),
                "band":"Use x=25..75 and floor_band_pct for y. Use the projected center for straight ahead."
            }),
            band,
        )
    };
    let expand = |template: &str| {
        geometry
            .as_object()
            .unwrap()
            .iter()
            .fold(template.to_owned(), |s, (name, value)| {
                s.replace(&format!("{{{name}}}"), value.as_str().unwrap())
            })
    };
    let system = expand(include_str!("../room.txt").trim());
    let review = expand(include_str!("../review.txt").trim());
    Ok((
        system,
        review,
        band,
        geometry["camera"].as_str().unwrap().into(),
    ))
}

fn guides() -> &'static V {
    static GUIDES: std::sync::OnceLock<V> = std::sync::OnceLock::new();
    GUIDES.get_or_init(|| serde_json::from_str(include_str!("../reply_guides.json")).unwrap())
}

fn reply_guide(initial: bool, deep: bool, reassess: bool) -> &'static V {
    let name = if initial {
        "initial"
    } else if deep {
        "review"
    } else if reassess {
        "reassess"
    } else {
        "routine"
    };
    &guides()[name]
}

// Restrict the current image only. A rejected reply never commits a plan or a pose.
fn restrict_recovery(c: &mut V) {
    c["recovery_only"] = json!(true);
    for key in ["move_to", "finish", "observe"] {
        c["capabilities"].as_object_mut().unwrap().remove(key);
    }
    c["reply_guide"]["recovery"] = guides()["recovery"].clone();
}

fn restrict_to_stopped(c: &mut V) {
    c["stopped_only"] = json!(true);
    c["capabilities"]
        .as_object_mut()
        .unwrap()
        .retain(|name, _| matches!(name.as_str(), "request_analysis" | "ask_user"));
    c["reply_guide"].as_object_mut().unwrap().remove("recovery");
    c["reply_guide"]["instruction"] =
        json!("Stay stopped. Request analysis if available or ask for help. Omit turn_clearance.");
}

#[derive(Default, Debug, PartialEq)]
enum Sweep {
    #[default]
    Needed,
    Partial,
    Complete(u64),
}

impl Sweep {
    fn update(&mut self, translated: bool, survey_partial: Option<bool>, image: u64) {
        match survey_partial {
            Some(false) => *self = Self::Complete(image),
            Some(true) => *self = Self::Partial,
            None if translated => *self = Self::Needed,
            None => {}
        }
    }

    fn gate(&self, c: &mut V) {
        if let Self::Complete(image) = self {
            c["finish_scan_image_id"] = json!(image);
            return;
        }
        c["capabilities"].as_object_mut().unwrap().remove("finish");
        c["finish_scan_required"] = json!(true);
        if *self == Self::Needed {
            c["capabilities"]["scan_clockwise"] = json!("Prefer a full clockwise sweep on open floor to orient yourself and inspect unseen routes. Check the full turning footprint using current and recent views. Required before finish.");
        }
    }
}

pub struct Mind {
    cloud: Cloud,
    pub optics: Option<crate::scan::Optics>,
    pub survey: Option<crate::scan::Survey>,
    pub scan_format: crate::scan::Format,
    pub expert: Option<String>,
    pub plan_only: bool,
    pub require_travel: bool,
    pub width_guides: bool,
    sweep: Sweep,
    stationary_turns: u32,
    reviewed_since_scan: bool,
    simulated: bool,
    camera: String,
    task: String,
    system: String,
    review: String,
    band: V,
    pub height: u32,
    log: Sender<String>,
    history: Vec<Turn>,
    raw: Vec<Turn>,
    progress: Progress,
    failures: Vec<V>,
    last_review: u64,
    model: V,
    plan: V,
    uncertain: bool,
    refs: V,
    start: Instant,
    last: Option<f64>,
    image_id: u64,
}
impl Mind {
    pub fn new(
        task: String,
        key: String,
        executor: crate::cloud::Executor,
        cal: &V,
        log: Sender<String>,
    ) -> Result<Self> {
        let root = std::path::Path::new("runs/experiments/navigation");
        fs::create_dir_all(root)?;
        let folder = root.join(format!(
            "room-rust-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_nanos()
        ));
        fs::DirBuilder::new().mode(0o700).create(&folder)?;
        let (system, review, band, camera) = navigation_prompts(cal)?;
        let cloud = Cloud {
            simulated: cal.is_null(),
            log: log.clone(),
            folder,
            key,
            executor,
            calls: vec![],
        };
        append(&cloud.folder, json!({"task":task,"system":system}))?;
        Ok(Self {
            cloud,
            simulated: cal.is_null(),
            camera,
            optics: None,
            survey: None,
            scan_format: crate::scan::Format::Auto,
            expert: None,
            plan_only: false,
            require_travel: false,
            width_guides: false,
            sweep: Sweep::Needed,
            stationary_turns: 0,
            reviewed_since_scan: false,
            task,
            system,
            review,
            band,
            height: if cal.is_null() { 360 } else { 480 },
            log,
            history: vec![],
            raw: vec![],
            progress: Progress::default(),
            failures: vec![],
            last_review: 0,
            model: V::Null,
            plan: V::Null,
            uncertain: false,
            refs: json!([]),
            start: Instant::now(),
            last: None,
            image_id: 0,
        })
    }
    pub fn scan_folder(&self) -> std::path::PathBuf {
        let base = self
            .cloud
            .folder
            .join(format!("scan-{:04}", self.image_id + 1));
        if !base.exists() {
            return base;
        }
        base.with_extension(format!("retry-{}", self.start.elapsed().as_nanos()))
    }
    pub fn interrupted(&mut self, invalid: bool) {
        self.uncertain = true;
        if invalid {
            self.survey = None;
            if self.sweep != Sweep::Needed {
                self.sweep = Sweep::Partial;
            }
        }
    }
    fn say(&self, s: String) {
        let _ = self.log.send(s);
    }
    fn call(&mut self, deep: bool, independent: bool) -> Result<Option<String>> {
        let (sys, turns) = if independent {
            (&self.review, &self.raw)
        } else {
            (&self.system, &self.history)
        };
        self.cloud.call(sys, turns, deep, independent)
    }
    pub fn decide(
        &mut self,
        bytes: Vec<u8>,
        s: V,
        a: V,
        seq: V,
        event: String,
    ) -> Result<(V, RgbImage)> {
        self.image_id += 1;
        let i = self.image_id;
        let now = self.start.elapsed().as_secs_f64();
        let im = decode(&bytes, self.height)?;
        let view = thumb(&im);
        let path = self.cloud.folder.join(format!("{i:04}.jpg"));
        image::codecs::jpeg::JpegEncoder::new_with_quality(fs::File::create(&path)?, 90)
            .encode_image(&im)?;
        let progress = self.progress.update(i, view.clone(), &a, &event);
        let m = feedback(&s, &a, &seq, &event);
        let mut e = json!({"image_id":i,"event":event,"previous_action":a,"motion_feedback":m,"board_frame_seq":s["seq"],"received_at_monotonic_s":now,"dt_since_previous_s":self.last.map(|t|now-t)});
        self.last = Some(now);
        let mut parts: Vec<crate::cloud::Part> = vec![];
        if i == 1 {
            parts = mission_prefix(&self.task, self.simulated)
        }
        let mut translated = false;
        if a["type"] == "move_to" {
            let sum = summary(&a, &m, &event, i);
            let mut prior =
                image::open(self.cloud.folder.join(format!("{:04}.jpg", i - 1)))?.into_rgb8();
            let [x, y] = serde_json::from_value(sum["reported_pixel"].clone())
                .unwrap_or_else(|_| pixels(&a, self.height));
            for (u, v, p) in prior.enumerate_pixels_mut() {
                let d = (x - u as f64).hypot(y - v as f64);
                if d <= 8. {
                    *p = if d > 6. {
                        Rgb([255; 3])
                    } else {
                        Rgb([255, 0, 0])
                    }
                }
            }
            let marked = path.with_file_name(format!("{:04}.marked.jpg", i - 1));
            prior.save(&marked)?;
            parts.extend([
                Text(json!({"marked_copy_of_image_id":i-1,"result":evidence::waypoint(&sum)})),
                Photo(marked),
            ]);
            translated = m["ground_flow"]["forward_cm"]
                .as_f64()
                .is_some_and(|v| v > 5.)
                && sum["latest_fit_valid"] == true;
            self.progress.observed_travel |= translated;
            if sum["status"] != "REACHED" {
                self.failures.push(evidence::waypoint(&sum))
            }
            e["motion_summary"] = sum;
        }
        let rotated = matches!(
            a["type"].as_str(),
            Some("rotate_left" | "rotate_right" | "scan_clockwise")
        );
        let reassess = self.uncertain
            || rotated
            || e.get("motion_summary")
                .is_some_and(|m| m["status"] != "REACHED");
        let mut raw = self
            .raw
            .pop()
            .map(|t| t.0)
            .unwrap_or_else(|| mission_prefix(&self.task, self.simulated));
        let mut expert_input = None;
        // Any attempted translation invalidates completion evidence. Without
        // reliable progress it cannot unlock another sweep at the same spot.
        if a["type"] == "move_to" && !translated && self.sweep != Sweep::Needed {
            self.sweep = Sweep::Partial;
        }
        self.sweep
            .update(translated, self.survey.as_ref().map(|s| s.partial), i);
        if translated || self.survey.is_some() {
            self.stationary_turns = 0;
            self.reviewed_since_scan = false;
        } else if rotated {
            self.stationary_turns += 1;
        }
        let partial = self.survey.as_ref().is_some_and(|s| s.partial);
        if let Some(survey) = self.survey.take() {
            ensure!(
                survey.panorama.is_some()
                    == (!partial && self.scan_format == crate::scan::Format::Panorama),
                "Scan format mismatch"
            );
            e["preceding_scan"] = survey.summary.clone();
            let overview =
                if !partial && self.scan_format == crate::scan::Format::Auto && !self.plan_only {
                    Some(survey.sheet()?)
                } else {
                    None
                };
            let mut aux = vec![Text(evidence::sweep(&survey.summary))];
            if let Some(panorama) = survey.panorama {
                aux.extend([
                    Text(json!({"clockwise_panorama":"Continuous cylindrical sweep. Clockwise from left to right: rear, left, pre-turn front, right, rear. The edges join. Seams and parallax can distort nearby objects. Approximate bearings only. No image_id. Never target a point here."})),
                    Photo(panorama),
                ]);
            } else {
                for sample in survey.samples {
                    aux.extend([Text(evidence::view(&sample.label)), Photo(sample.path)]);
                }
            }
            if let Some(path) = overview {
                if self.expert.is_some() {
                    let mut input = parts.clone();
                    input.extend(aux);
                    expert_input = Some(input);
                }
                aux = vec![
                    Text(
                        json!({"clockwise_overview":"Numbered panels in clockwise order, left to right, top to bottom. Panel 01 is the pre-turn heading. Ignore empty cells. No image_id. The next separate picture is the current control view."}),
                    ),
                    Photo(path),
                ];
            }
            raw.extend(aux.iter().cloned());
            parts.extend(aux);
        }
        e["motion_record"] = json!({"move_events":self.progress.moves,"observed_travel":self.progress.observed_travel,"valid_image_ids_inclusive":[1,i],"scan_views_are_unnumbered":true});
        append(&self.cloud.folder, json!({"frame":e}))?;
        let e = evidence::frame(&e);
        raw.extend([Text(e.clone()), Photo(path.clone())]);

        self.raw.push(Turn(raw, None));
        if let Some(input) = &mut expert_input {
            input.extend([Text(e.clone()), Photo(path.clone())]);
        }
        let current = if self.width_guides && self.simulated {
            crate::width_guides::render(&path)?;
            crate::cloud::Part::Guided(path)
        } else {
            Photo(path)
        };
        parts.extend([Text(e), current]);
        let looping = self.progress.turns >= 3 || progress["possible_view_revisit"] != json!([]);
        let mut notes = vec![];
        if a["type"] == "move_to" {
            notes.push("Before claiming passage, match the same edges and floor contacts across views. Check both rear corners. If unsure, seek a safe confirming view.");
        } else if rotated && a["type"] != "scan_clockwise" {
            notes.push("Compare overlapping landmarks with the pre-turn view. Record any correction. If still uncertain, name the new evidence another safe turn would reveal.");
        }
        if partial {
            notes.push("Partial sweep only. Heading unconfirmed. Compare the last stationary numbered view with prior landmarks. Do not advance or finish. Use a short turn with fresh clearance evidence, analysis or help.");
        } else if a["type"] == "scan_clockwise" {
            notes.push("This sweep did not measure contact. Cite visible floor or tracked clear path for clearance. Separate uncertainty about a future connection from uncertainty about your present pose. If you know your pose relative to visible landmarks, set localized=true. Check the original success criteria and look for contradictory evidence before selecting another action.");
        }
        if looping {
            notes.push(
                "Possible search loop. Carefully analyze the previous result before turning again. If the same landmarks reveal nothing new, try a different approach. Otherwise name what the next view could resolve.",
            )
        }
        if self.progress.stalls == 1 && event.starts_with("Insufficient cumulative progress") {
            notes.push("Possible stall. Check partial movement and clearance. If localized, prefer a short clear alternative. Retry the same path only once for plausible slip with verified clearance.")
        }
        if self.progress.stalls >= 2 {
            notes.push("Compare failed approaches by landmark. If the same gap keeps blocking progress, inspect another viewpoint or choose a different route. Changing the point alone may repeat the same attempt. A stall does not prove contact.")
        }
        if a["type"] == "move_to" {
            notes.push("Compare actual progress with the original task. Choose further motion only if it serves a remaining requirement or resolves a specific uncertainty.");
        }
        if self.progress.refresh >= 1 {
            notes.push("Repeated refreshes cannot reveal a static blind spot.")
        }
        if event.starts_with("Within 5 cm") {
            notes.push("Local waypoint only. Verify task arrival separately.")
        }
        let turn = json!({"min_ms":300,"max_ms":1800});
        let mut c = json!({"current_image_id":i,"task_model":self.model,"plan":self.plan,"progress":progress,"reminders":notes,"reference_ids":self.refs,"failure_memory":self.failures,"event":evidence::event(&event),"motion_state":"STOPPED","floor_band_pct":self.band,"capabilities":{"move_to":true,"rotate_left":turn,"rotate_right":turn,"ask_user":true,"observe":true,"finish":true}});
        c["body_position_policy"] = json!(include_str!("../body_position.txt").trim());
        if partial {
            c["partial_scan"] = json!(true);
            for name in ["move_to", "finish"] {
                c["capabilities"].as_object_mut().unwrap().remove(name);
            }
        }
        if self.require_travel && !self.progress.observed_travel {
            c["capabilities"].as_object_mut().unwrap().remove("finish");
            c["travel_required"]=json!("No confirmed translation yet. The task requires travel. Never infer passage from views taken at the same spot.");
        }
        if self.progress.refresh >= 1 || a["type"] == "scan_clockwise" {
            c["capabilities"].as_object_mut().unwrap().remove("observe");
        }
        if self.optics.is_some() {
            self.sweep.gate(&mut c);
            c["outcome_policy"] = json!("finish requires status confirmed or probable. ask_user ends unresolved. After a sweep, name the expected new evidence in observation before further motion.");
            if self.sweep != Sweep::Needed {
                c["new_evidence_required"] = json!(true);
                if self.stationary_turns >= 6 {
                    c["turn_limit"] = json!(
                        "No further turns at this location. Do not move just to reset this limit."
                    );
                    for name in ["rotate_left", "rotate_right"] {
                        c["capabilities"].as_object_mut().unwrap().remove(name);
                    }
                }
            }
        }
        if let Some(key) = self.expert.take() {
            ensure!(i == 1, "Expert is initial only");
            self.say("Planning once with gpt-6.3-astra while stopped".into());
            let mut input = expert_input.unwrap_or_else(|| parts.clone());
            input.push(Text(json!({"camera":self.camera})));
            let proposal = parse(&self.cloud.expert(&[Turn(input, None)], key)?)?;
            expert_plan(&proposal)?;
            append(&self.cloud.folder, json!({"expert_plan":proposal}))?;
            self.say(format!(
                "Expert route: {}",
                proposal["plan"]["global_plan"].as_str().unwrap()
            ));
            self.say(format!(
                "Current state: {}",
                proposal["plan"]["current_state"].as_str().unwrap()
            ));
            self.say(format!(
                "Next stages: {}",
                proposal["plan"]["remaining_plan"].as_str().unwrap()
            ));
            self.say(format!("Expert assessment: {}", proposal["assessment"]));
            if self.plan_only {
                return Ok((V::Null, view));
            }
            c["expert_assessment"] = proposal["assessment"].clone();
            c["task_model"] = proposal["task_model"].clone();
            c["plan"] = proposal["plan"].clone();
            c["handoff"]=json!("Treat the expert route only as a bounded handoff. Confirm it against the current numbered view. You need the present location and heading relative to visible landmarks, not the full map. A hidden future route is normal. Check whether the task already has sufficient evidence. Only seek another viewpoint if it can change the decision. Correct unsupported claims. The expert grants no clearance.");
        }
        if partial {
            c.as_object_mut().unwrap().remove("handoff");
        }
        if self.uncertain {
            c["previously_uncertain"] = json!(true);
        }
        if i > 1 && !self.reviewed_since_scan {
            if i >= self.last_review + 3 && (looping || self.progress.stalls >= 2) {
                c["route_review"] = json!("Check repeated turns, views or failed approaches")
            } else {
                c["capabilities"]["request_analysis"] = json!(true)
            }
        }
        if i == 1 {
            self.say(format!("Navigator: {}", self.cloud.executor.model()));
        }
        self.say(format!("#{i} Stopped: {event}"));
        let mut timeout = false;
        loop {
            let mut errors = vec![];
            let initial = c["plan"].is_null();
            let deep =
                initial || c.get("route_review").is_some() || c.get("analysis_question").is_some();
            c["summary_required"] = json!(deep);
            c["state_update_required"] = json!(!initial && (deep || reassess || i == 1));
            c["reply_guide"] = reply_guide(initial, deep, reassess || i == 1).clone();
            if c["recovery_only"] == true {
                restrict_recovery(&mut c);
            }
            if c["stopped_only"] == true {
                restrict_to_stopped(&mut c);
            }
            if deep && i > 1 {
                self.last_review = i;
                self.reviewed_since_scan = self.sweep != Sweep::Needed;
                self.say("Independent review".into());
                let r = self
                    .call(false, true)
                    .ok()
                    .flatten()
                    .and_then(|s| parse(&s).ok())
                    .filter(|r| report(r) && valid_review_ids(r, i));
                if let Some(r) = r {
                    self.say(format!("Independent review: {r}"));
                    c["independent_review"] = r
                } else {
                    self.say("Independent review unavailable".into())
                }
            }
            let reply = loop {
                c["validation_errors"] = json!(errors);
                if !errors.is_empty() {
                    c["correction"]=json!("Fix all validation errors and return one complete JSON object with top-level action. Use English ASCII strings.");
                }
                parts.push(Text(c.clone()));
                self.history.push(Turn(parts, None));
                append(&self.cloud.folder, json!({"context":c}))?;
                let answer = self.call(deep && !timeout && errors.is_empty(), false)?;
                let result = answer.map(|s| -> Result<_> {
                    let reply = parse(&s)?;
                    let state = validate(&reply, &c);
                    if state.is_err() {
                        if reply["localized"] == false {
                            restrict_recovery(&mut c);
                        }
                        if disputed_clearance(&reply) {
                            restrict_to_stopped(&mut c);
                        }
                    }
                    Ok((reply, state?))
                });
                match result {
                    Some(Ok(r)) => break r,
                    Some(Err(err)) => {
                        self.say(format!("Validation failed: {err}"));
                        ensure!(errors.len() < 3, "Invalid model replies");
                        errors.push(err.to_string())
                    }
                    None => {
                        ensure!(!timeout, "Repeated model timeout");
                        timeout = true;
                        self.say("Timeout. Retrying once on the same stopped view".into())
                    }
                }
                parts = self.history.pop().unwrap().0;
                parts.pop();
            };
            let (r, (model, plan)) = reply;
            append(&self.cloud.folder, json!({"reply":r}))?;
            self.history.last_mut().unwrap().1 = Some(r.clone());
            if let Some(note) = r["observation"].as_str() {
                self.say(note.to_owned());
            }
            if !r["decision_summary"].is_null() {
                self.say(format!("Summary: {}", r["decision_summary"]))
            }
            if r["action"]["type"] == "request_analysis" {
                c["analysis_question"] = r["observation"].clone();
                c.as_object_mut().unwrap().remove("correction");
                c["capabilities"]
                    .as_object_mut()
                    .unwrap()
                    .remove("request_analysis");
                parts = vec![];
                continue;
            }
            self.uncertain = r["localized"] == false;
            self.model = model;
            self.plan = plan;
            if let Some(ids) = r.get("reference_ids") {
                self.refs = ids.clone()
            }
            for k in ["global_plan", "current_state", "remaining_plan"] {
                self.say(format!("{k}: {}", self.plan[k].as_str().unwrap()))
            }
            let outcome = match r["action"]["type"].as_str() {
                Some("finish") => Some(r["action"]["status"].as_str().unwrap_or("confirmed")),
                Some("ask_user") => Some("unresolved"),
                _ => None,
            };
            if let Some(status) = outcome {
                append(&self.cloud.folder, json!({"outcome":status,"image_id":i}))?;
                self.say(format!("Outcome: {status}"));
            }
            self.say(format!("Action: {}", r["action"]));
            return Ok((r["action"].clone(), view));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sweep_requires_translation_to_rearm() {
        let mut sweep = Sweep::Needed;
        sweep.update(false, Some(false), 3);
        sweep.update(false, None, 4);
        assert_eq!(sweep, Sweep::Complete(3));
        sweep.update(true, None, 5);
        assert_eq!(sweep, Sweep::Needed);
        let mut c = json!({"capabilities":{"finish":true}});
        sweep.gate(&mut c);
        assert!(c["capabilities"].get("finish").is_none());
        assert!(c["capabilities"].get("scan_clockwise").is_some());
    }

    #[test]
    fn guides_match_decision_phase() {
        let first = &reply_guide(true, true, false)["example"];
        let review = &reply_guide(false, true, true)["example"];
        let mut c =
            json!({"current_image_id":1,"summary_required":true,"capabilities":{"observe":true}});
        let (model, plan) = validate(first, &c).unwrap();
        c["current_image_id"] = json!(2);
        c["task_model"] = model;
        c["plan"] = plan;
        c["state_update_required"] = json!(true);
        c["capabilities"]["ask_user"] = json!(true);
        assert!(validate(review, &c).is_ok());
        assert_eq!(
            reply_guide(false, false, false)["required"],
            json!(["action"])
        );
        assert_eq!(
            reply_guide(false, false, true)["required"],
            json!(["action", "plan_update", "localized"])
        );
    }

    #[test]
    fn recovery_retry_restricts_this_view_only() {
        let first = &guides()["initial"]["example"];
        let mut ctx = json!({"current_image_id":2, "plan":first["plan"],"task_model":first["task_model"],
            "reply_guide":guides()["routine"], "capabilities":{"move_to":true,"finish":true,
            "observe":true,"rotate_left":true,"rotate_right":true,"ask_user":true,"request_analysis":true}});
        let original = ctx.clone();
        restrict_recovery(&mut ctx);
        assert_eq!(
            ctx["capabilities"],
            json!({"rotate_left":true,"rotate_right":true,"ask_user":true,"request_analysis":true})
        );
        assert!(validate(&ctx["reply_guide"]["recovery"]["stopped_example"], &ctx).is_ok());
        let mut reply = ctx["reply_guide"]["recovery"]["turn_example"].clone();
        assert!(validate(&reply, &ctx).is_ok());
        reply["localized"] = json!(true);
        assert!(validate(&reply, &ctx).is_err());
        assert!(validate(&reply, &original).is_ok());
        assert!(original["reply_guide"].get("recovery").is_none());
        reply["localized"] = json!(false);
        reply["turn_clearance"]["rear"] = json!("Rear corner sweep is UNVERIFIED in this view.");
        assert!(disputed_clearance(&reply));
        assert!(validate(&reply, &ctx).is_err());
        restrict_to_stopped(&mut ctx);
        assert_eq!(
            ctx["capabilities"],
            json!({"ask_user":true,"request_analysis":true})
        );
        assert!(ctx["reply_guide"].get("recovery").is_none());
        reply["turn_clearance"]["rear"] = json!("Clear approach.");
        assert!(validate(&reply, &ctx).is_err());
        assert!(validate(&guides()["recovery"]["stopped_example"], &ctx).is_ok());
    }

    #[test]
    fn camera_prompts_are_isolated() {
        let (sim, review, band, camera) = navigation_prompts(&V::Null).unwrap();
        assert_eq!(band, json!([58, 91]));
        for prompt in [sim, review, camera] {
            assert!(prompt.is_ascii() && prompt.contains("blind"));
            assert!(!prompt.contains("{camera}") && !prompt.contains("{geometry}"));
        }
        let cal = json!({"band":[63,79],"samples":[[50,[[40,70],[51,70],[62,70]]]]});
        let (board, review, band, camera) = navigation_prompts(&cal).unwrap();
        assert_eq!(band, cal["band"]);
        assert!(board.contains("[[40,70],[51,70],[62,70]]"));
        for prompt in [board, review, camera] {
            assert!(!prompt.contains(&cal.to_string()));
            assert!(
                !prompt.contains("25.6 cm")
                    && !prompt.contains("90 deg")
                    && !prompt.contains("640x360")
            );
            assert!(prompt.contains("Do not assume x=50"));
        }
    }
}

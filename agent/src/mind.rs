use crate::{
    cloud::{
        append, Cloud,
        Part::{Photo, Text},
        Turn,
    },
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

pub fn decode(bytes: &[u8]) -> Result<RgbImage> {
    let im = image::load_from_memory_with_format(bytes, image::ImageFormat::Jpeg)?.into_rgb8();
    ensure!(
        im.dimensions() == (640, 480),
        "Expected 640x480 sensor JPEG"
    );
    Ok(imageops::rotate180(&im))
}
fn thumb(im: &RgbImage) -> RgbImage {
    imageops::resize(im, 64, 48, FilterType::Triangle)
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
    refresh: u32,
    stalls: u32,
    steps: u32,
    last: String,
    views: VecDeque<(u64, RgbImage)>,
}
impl Progress {
    fn update(&mut self, i: u64, v: RgbImage, a: &V, event: &str) -> V {
        let k = a["type"].as_str().unwrap_or("");
        self.turns = if k.starts_with("rotate_") {
            self.turns + 1
        } else {
            0
        };
        self.refresh = if k == "observe" { self.refresh + 1 } else { 0 };
        if k == "move_to" {
            self.steps = 0;
            self.last = event.into();
            self.views.clear();
            self.stalls = if event.starts_with("Insufficient cumulative progress") {
                self.stalls + 1
            } else {
                0
            }
        } else if i > 1 {
            self.steps += 1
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
        json!({"consecutive_rotations":self.turns,"stalled_moves":self.stalls,"consecutive_refreshes":self.refresh,"steps_since_move_request":self.steps,"last_move_result":self.last,"possible_view_revisit":revisit})
    }
}

pub struct Mind {
    cloud: Cloud,
    task: String,
    system: String,
    review: String,
    band: V,
    log: Sender<String>,
    history: Vec<Turn>,
    raw: Vec<Turn>,
    progress: Progress,
    failures: Vec<V>,
    last_review: u64,
    model: V,
    plan: V,
    refs: V,
    start: Instant,
    last: Option<f64>,
    image_id: u64,
}
impl Mind {
    pub fn new(task: String, key: String, cal: &V, log: Sender<String>) -> Result<Self> {
        let folder = std::path::PathBuf::from(format!(
            "runs/room-rust-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)?
                .as_nanos()
        ));
        fs::create_dir_all("runs")?;
        fs::DirBuilder::new().mode(0o700).create(&folder)?;
        let (geometry, band) = if cal.is_null() {
            (
                serde_json::from_str::<V>(include_str!("../sim_geometry.json"))?,
                json!([56, 81]),
            )
        } else {
            let band = cal["band"].clone();
            ensure!(
                band[0].is_number() && band[1].is_number() && cal["samples"].is_array(),
                "Missing board calibration"
            );
            let geo=format!("Real robot. Fixed low camera, unverified field of view. Level floor only. Each calibration sample is [forward cm from nose, [left body edge, center, right body edge]], positions in image percent [x,y]. Check support contact points, not labels or seat surfaces. Do not assume x=50 is straight. {cal}");
            (
                json!({
                    "camera":geo, "geometry":geo,
                    "span":"Use an estimated 22 cm wide and 26 cm long body plus steering margin.",
                    "band":"Use x=25..75 and floor_band_pct for y. Use calibrated samples for straight ahead and wheel margins."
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
        let system = expand(include_str!("../room.txt"));
        let review = expand(include_str!("../review.txt"));
        let cloud = Cloud {
            folder,
            key,
            calls: vec![],
        };
        append(&cloud.folder, json!({"task":task,"system":system}))?;
        Ok(Self {
            cloud,
            task,
            system,
            review,
            band,
            log,
            history: vec![],
            raw: vec![],
            progress: Progress::default(),
            failures: vec![],
            last_review: 0,
            model: V::Null,
            plan: V::Null,
            refs: json!([]),
            start: Instant::now(),
            last: None,
            image_id: 0,
        })
    }
    fn say(&self, s: String) {
        let _ = self.log.send(s);
    }
    fn call(&mut self, deep: bool, independent: bool) -> Result<Option<String>> {
        if independent {
            self.cloud.call(&self.review, &self.raw, false, true)
        } else {
            self.cloud.call(&self.system, &self.history, deep, false)
        }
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
        let im = decode(&bytes)?;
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
            parts.push(Text(json!({"task":self.task})))
        }
        if a["type"] == "move_to" {
            let sum = summary(&a, &m, &event, i);
            let mut prior =
                image::open(self.cloud.folder.join(format!("{:04}.jpg", i - 1)))?.into_rgb8();
            let [x, y] = serde_json::from_value(sum["reported_pixel"].clone())
                .unwrap_or_else(|_| pixels(&a));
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
                Text(json!({"marked_copy_of_image_id":i-1,"result":sum})),
                Photo(marked),
            ]);
            if sum["status"] != "REACHED" {
                self.failures.push(sum.clone())
            }
            e["motion_summary"] = sum;
        }
        let mut raw = self
            .raw
            .pop()
            .map(|t| t.0)
            .unwrap_or_else(|| vec![Text(json!({"task":self.task}))]);
        raw.extend([Text(e.clone()), Photo(path.clone())]);

        self.raw.push(Turn(raw, None));
        append(&self.cloud.folder, json!({"frame":e}))?;
        parts.extend([Text(e), Photo(path)]);
        let looping = self.progress.turns >= 3 || progress["possible_view_revisit"] != json!([]);
        let mut notes = vec![];
        if looping {
            notes.push(
                "Possible repeated view or search loop. Identify new evidence before another turn.",
            )
        }
        if self.progress.stalls >= 2 {
            notes.push("Compare failed approaches. Seek a different clear route. A stall does not prove contact.")
        }
        if self.progress.refresh >= 2 {
            notes.push("Repeated refreshes cannot reveal a static blind spot.")
        }
        if event.starts_with("Within 5 cm") {
            notes.push("Local waypoint only. Verify task arrival separately.")
        }
        let turn = json!({"min_ms":300,"max_ms":1800});
        let mut c = json!({"current_image_id":i,"task_model":self.model,"plan":self.plan,"progress":progress,"reminders":notes,"reference_ids":self.refs,"failure_memory":self.failures,"event":event,"motion_state":"STOPPED","floor_band_pct":self.band,"capabilities":{"move_to":true,"rotate_left":turn,"rotate_right":turn,"ask_user":true,"observe":true,"finish":true}});
        if i > 1 {
            if i >= self.last_review + 3 && (looping || self.progress.stalls >= 2) {
                c["route_review"] = json!("Check repeated turns, views or failed approaches")
            } else {
                c["capabilities"]["request_analysis"] = json!(true)
            }
        }
        self.say(format!("#{i} Stopped: {event}"));
        let mut timeout = false;
        loop {
            let mut errors = vec![];
            let deep =
                i == 1 || c.get("route_review").is_some() || c.get("analysis_question").is_some();
            c["summary_required"] = json!(deep);
            if deep && i > 1 {
                self.last_review = i;
                self.say("Independent review".into());
                let r = self
                    .call(false, true)
                    .ok()
                    .flatten()
                    .and_then(|s| parse(&s).ok())
                    .filter(report);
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
                    let model = validate(&reply, &c)?;
                    Ok((reply, model))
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
                        self.say("Timeout. Retrying once without thinking".into())
                    }
                }
                parts = self.history.pop().unwrap().0;
                parts.pop();
            };
            let (r, model) = reply;
            append(&self.cloud.folder, json!({"reply":r}))?;
            self.history.last_mut().unwrap().1 = Some(r.clone());
            self.say(r["observation"].as_str().unwrap().to_owned());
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
            self.model = model;
            self.plan = r["plan"].clone();
            if let Some(ids) = r.get("reference_ids") {
                self.refs = ids.clone()
            }
            for k in ["global_plan", "current_state", "remaining_plan"] {
                self.say(format!("{k}: {}", self.plan[k].as_str().unwrap()))
            }
            self.say(format!("Action: {}", r["action"]));
            return Ok((r["action"].clone(), view));
        }
    }
}

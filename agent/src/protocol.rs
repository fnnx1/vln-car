use anyhow::{ensure, Result};
use serde_json::{json, Value as V};

const TASK: &[&str] = &[
    "goal",
    "reference_frame",
    "target_and_order",
    "success_evidence",
    "constraints_and_unknowns",
];
// Normalize prose only. Never change action names, numeric values or protocol keys.
pub fn parse(raw: &str) -> Result<V> {
    let mut v: V =
        serde_json::from_str(raw).map_err(|_| anyhow::anyhow!("Return valid complete JSON"))?;
    fn normalize(v: &mut V) {
        if let Some(fields) = v.as_object_mut() {
            for (key, value) in fields {
                match value {
                    V::Object(_) => normalize(value),
                    V::String(s) if key != "type" && !s.is_ascii() => {
                        let mut out = String::new();
                        for c in s.chars() {
                            out.push_str(match c {
                                '‐'..='―' | '−' | '•' => "-",
                                '‘' | '’' => "'",
                                '“' | '”' => "\"",
                                '→' => "->",
                                '←' => "<-",
                                '↔' => "<->",
                                '°' => " deg",
                                '×' => "x",
                                '≈' => "~",
                                '≤' => "<=",
                                '≥' => ">=",
                                '±' => "+/-",
                                '·' | '。' => ".",
                                '、' => ",",
                                '！'..='～' => {
                                    out.push(char::from_u32(c as u32 - 0xfee0).unwrap());
                                    continue;
                                }
                                _ if c.is_whitespace() => " ",
                                _ => {
                                    out.push(c);
                                    continue;
                                }
                            });
                        }
                        *s = out;
                    }
                    _ => {}
                }
            }
        }
    }
    normalize(&mut v);
    Ok(v)
}
fn text(v: &V) -> bool {
    v.as_str()
        .is_some_and(|s| s.is_ascii() && !s.trim().is_empty())
}
fn fields(v: &V, names: &[&str]) -> bool {
    v.as_object()
        .is_some_and(|o| o.len() == names.len() && names.iter().all(|k| text(&v[*k])))
}
pub fn expert_plan(v: &V) -> Result<()> {
    ensure!(
        v.as_object().is_some_and(|o| o.len() == 3)
            && fields(&v["task_model"], TASK)
            && fields(
                &v["plan"],
                &["global_plan", "current_state", "remaining_plan"]
            )
            && report(&v["assessment"]),
        "Invalid expert plan. Expected task_model, plan and assessment only."
    );
    Ok(())
}
pub fn report(v: &V) -> bool {
    fields(v, &["evidence", "alternative", "uncertainty", "next_check"])
}
// Discard reviews citing unobserved image numbers. Labels in a sweep use
// "view" or "panel", never "image ID".
pub fn valid_review_ids(report: &V, last: u64) -> bool {
    for value in report.as_object().unwrap().values() {
        let sentence = value.as_str().unwrap().to_ascii_lowercase();
        let mut citing = false;
        for token in sentence
            .split(|c: char| !c.is_ascii_alphanumeric())
            .filter(|t| !t.is_empty())
        {
            match token {
                "image" | "images" | "imageid" | "imageids" => citing = true,
                "id" | "ids" | "and" | "to" | "through" | "or" if citing => {}
                n if citing && n.bytes().all(|b| b.is_ascii_digit()) => {
                    if !n.parse::<u64>().is_ok_and(|id| (1..=last).contains(&id)) {
                        return false;
                    }
                }
                _ => citing = false,
            }
        }
    }
    true
}
pub fn pixels(a: &V, height: u32) -> [f64; 2] {
    let p = &a["point_pct"];
    [
        p[0].as_f64().unwrap() * 6.4,
        p[1].as_f64().unwrap() * f64::from(height) / 100.,
    ]
}
// A conservative veto for explicit doubts in the two clearance statements.
// Absence of these phrases is never evidence of physical clearance.
pub fn disputed_clearance(r: &V) -> bool {
    if !matches!(
        r["action"]["type"].as_str(),
        Some("rotate_left" | "rotate_right" | "scan_clockwise")
    ) {
        return false;
    }
    ["sides", "rear"].iter().any(|k| {
        let claim = r["turn_clearance"][*k]
            .as_str()
            .unwrap_or("")
            .to_ascii_lowercase();
        include_str!("../clearance_doubts.txt")
            .lines()
            .any(|s| !s.is_empty() && claim.contains(s))
    })
}

pub fn validate(r: &V, c: &V) -> Result<(V, V)> {
    ensure!(r.get("full_plan").is_none(), "Use plan, not full_plan");
    ensure!(
        r.as_object().is_some_and(|o| o.keys().all(|k| matches!(
            k.as_str(),
            "action"
                | "plan"
                | "plan_update"
                | "localized"
                | "body_position"
                | "turn_clearance"
                | "observation"
                | "task_model"
                | "task_model_update"
                | "task_model_update_reason"
                | "decision_summary"
                | "reference_ids"
        ))),
        "Unknown response fields"
    );
    ensure!(
        !disputed_clearance(r),
        "Turn clearance is in doubt. Stay stopped. Use request_analysis if available or ask_user."
    );
    let initial = c["plan"].is_null();
    let kind = &r["action"]["type"];
    if initial
        || matches!(
            kind.as_str(),
            Some("request_analysis" | "finish" | "rotate_left" | "rotate_right" | "scan_clockwise")
        )
        || c["previously_uncertain"] == true
        || r.get("observation").is_some()
    {
        ensure!(
            text(&r["observation"]),
            "Provide observation as nonempty English ASCII text"
        );
    }
    let names = ["global_plan", "current_state", "remaining_plan"];
    let mut plan = r.get("plan").unwrap_or(&c["plan"]).clone();
    if let Some(update) = r.get("plan_update") {
        ensure!(
            !initial && r.get("plan").is_none(),
            "Use plan_update only with a prior plan and without plan"
        );
        let patch = update
            .as_object()
            .filter(|o| !o.is_empty())
            .ok_or(anyhow::anyhow!("Invalid plan_update"))?;
        for (key, value) in patch {
            ensure!(
                names.contains(&key.as_str()) && text(value),
                "Invalid plan_update field"
            );
            plan[key] = value.clone();
        }
    }
    ensure!(
        fields(&plan, &names),
        "Provide exactly three English ASCII plan fields"
    );
    let state_supplied =
        text(&r["plan_update"]["current_state"]) || text(&r["plan"]["current_state"]);
    if r.get("localized").is_some() || state_supplied {
        ensure!(r["localized"].is_boolean(), "Include top-level localized (true or false) with current_state. If unsure what you passed or which way you face, set false.");
    }
    if c["recovery_only"] == true && kind != "request_analysis" {
        ensure!(
            r["localized"] == false,
            "Keep localized=false until a new view."
        );
    }
    if r["localized"] == false {
        ensure!(
            matches!(kind.as_str(), Some("rotate_left" | "rotate_right" | "scan_clockwise" | "ask_user" | "request_analysis")),
            "Location uncertain. Keep localized=false. Rotate toward a known landmark if safe, otherwise stay stopped and request analysis or help."
        );
    }
    if kind == "finish"
        || ((c["state_update_required"] == true
            || c["previously_uncertain"] == true
            || r.get("localized").is_some())
            && kind != "request_analysis")
    {
        ensure!(
            state_supplied,
            "Explicitly supply plan_update.current_state or current_state in a complete plan"
        );
    }
    if kind == "finish" {
        ensure!(c["finish_scan_required"] != true,
            "A complete sweep is required before finish. Scan only with verified clearance, otherwise request analysis or help.");
        if let Some(id) = c["finish_scan_image_id"].as_u64() {
            ensure!(r["reference_ids"].as_array().is_some_and(|ids| ids.contains(&json!(id))),
                "Include stationary image {id} in reference_ids and explain the sweep evidence in observation.");
        }
        ensure!(
            plan["remaining_plan"] == "None",
            "Set remaining_plan to None at finish"
        );
    }
    if c["summary_required"] == true || r.get("decision_summary").is_some() {
        ensure!(report(&r["decision_summary"]), "Include decision_summary with evidence, alternative, uncertainty and next_check as nonempty English ASCII strings")
    }
    let mut model = c["task_model"].clone();
    let update =
        r.get("task_model_update").is_some() || r.get("task_model_update_reason").is_some();
    if model.is_null() {
        ensure!(
            !update && fields(&r["task_model"], TASK),
            "Provide initial five-field English ASCII task_model"
        );
        model = r["task_model"].clone();
    } else {
        ensure!(r.get("task_model").is_none(), "Use task_model_update only");
        if update {
            let o = r["task_model_update"]
                .as_object()
                .filter(|o| !o.is_empty())
                .ok_or(anyhow::anyhow!("Invalid task_model_update"))?;
            ensure!(
                text(&r["task_model_update_reason"]),
                "Explain task_model_update in English ASCII"
            );
            for (k, v) in o {
                ensure!(
                    TASK.contains(&k.as_str()) && text(v),
                    "Invalid task_model_update field"
                );
                model[k] = v.clone()
            }
        }
    }
    let i = c["current_image_id"].as_u64().unwrap();
    if let Some(ids) = r.get("reference_ids") {
        ensure!(
            ids.as_array().is_some_and(|l| l.len() <= 3
                && l.iter()
                    .all(|v| v.as_u64().is_some_and(|x| (1..=i).contains(&x)))),
            "Use up to three observed reference IDs"
        )
    }
    let a = &r["action"];
    let k = a["type"]
        .as_str()
        .ok_or(anyhow::anyhow!("Missing action.type"))?;
    ensure!(c["capabilities"].get(k).is_some(), "Action unavailable");
    if c["new_evidence_required"] == true && matches!(k, "move_to" | "rotate_left" | "rotate_right")
    {
        ensure!(
            text(&r["observation"]),
            "Explain what new evidence the motion will obtain in observation."
        );
    }
    let n = a.as_object().unwrap().len();
    let rotating = matches!(k, "rotate_left" | "rotate_right" | "scan_clockwise");
    let major = rotating
        || k == "finish"
        || (k == "move_to" && (initial || state_supplied || c["state_update_required"] == true));
    if (major && c.get("body_position_policy").is_some()) || r.get("body_position").is_some() {
        ensure!(fields(&r["body_position"], &["camera","center","rear","supporting_evidence","uncertainty"]),
            "Supply top-level body_position with camera, center, rear, supporting_evidence and uncertainty. Use nonempty English ASCII strings. State unknowns explicitly.");
    }

    ensure!(
        rotating || r.get("turn_clearance").is_none(),
        "Omit turn_clearance unless rotating"
    );
    let valid = match k {
        "move_to" => {
            let p = &a["point_pct"];
            n == 3
                && a["image_id"].as_u64() == Some(i)
                && p.as_array().is_some_and(|x| x.len() == 2)
                && p[0].as_f64().is_some_and(|x| (25.0..=75.).contains(&x))
                && p[1].as_f64().is_some_and(|y| {
                    let b = &c["floor_band_pct"];
                    (b[0].as_f64().unwrap()..=b[1].as_f64().unwrap()).contains(&y)
                })
        }
        "rotate_left" | "rotate_right" | "scan_clockwise" => {
            if k == "scan_clockwise" {
                ensure!(n == 1, "Scan action takes only type");
            } else {
                ensure!(
                n == 2 && a["duration_ms"].as_u64().is_some_and(|v| (300..=1800).contains(&v)),
                "Rotation action must contain only type and integer duration_ms (300..1800). Remove image_id and point_pct."
            );
            }
            ensure!(
                fields(&r["turn_clearance"], &["sides", "rear"]),
                "For rotation supply top-level turn_clearance with sides and rear evidence as two strings. If either is unknown, stay stopped, request analysis or ask for help."
            );
            true
        }
        "ask_user" => n == 2 && text(&a["message"]),
        "finish" if c.get("outcome_policy").is_some() => match a["status"].as_str() {
            Some("confirmed") => n == 2,
            Some("probable") => {
                let scan = c["finish_scan_image_id"].as_u64().unwrap_or_default();
                ensure!(r["reference_ids"].as_array().is_some_and(|ids| ids.iter().any(|id|id.as_u64().is_some_and(|v|v<scan))),
                        "Probable requires a numbered pre-sweep reference as well as the post-sweep reference.");
                ensure!(a["contradiction"] == false && text(&a["prior_evidence"]) && text(&a["uncertainty"]),
                        "Probable requires prior_evidence, uncertainty and contradiction=false. If contradicted or unsupported, ask_user.");
                n == 5
            }
            _ => anyhow::bail!("Include action.status confirmed or probable for finish."),
        },
        "observe" | "finish" | "request_analysis" => n == 1,
        _ => false,
    };
    ensure!(
        valid,
        "Invalid action arguments, floor band or current image ID"
    );
    Ok((model, plan))
}

pub fn feedback(s: &V, a: &V, seq: &V, event: &str) -> V {
    let mut f = s["ground_flow"].clone();
    if a["type"] != "move_to" || seq.is_null() || f["source_seq"] != *seq {
        f = V::Null
    }
    let mut point = f
        .as_object_mut()
        .and_then(|o| o.remove("selected_point"))
        .unwrap_or_default();
    if point.is_object() {
        point["percent_xy"] = a["point_pct"].clone();
        point["image_id"] = a["image_id"].clone()
    }
    json!({"action":a,"outcome":event,"controller_active":s["active"],"tracking_steps":s["steps"],"valid_features":s["valid"],"selected_point":point,"ground_flow":f,"final_wheel_command":s["wheels"],"wheel_speed_measured":false,"frame_age_ms":s["age"]})
}
pub fn summary(a: &V, m: &V, event: &str, i: u64) -> V {
    let f = &m["ground_flow"];
    let p = &m["selected_point"];
    let net = f["right_cm"]
        .as_f64()
        .zip(f["forward_cm"].as_f64())
        .map(|(x, y)| x.hypot(y));
    let status = if event == "Within 5 cm of the selected floor point" {
        "REACHED"
    } else if event.starts_with("Insufficient cumulative progress") {
        "STALLED"
    } else {
        "UNCONFIRMED"
    };
    json!({"source_image_id":a["image_id"],"result_image_id":i,"status":status,"event":event,"requested_pct":a["point_pct"],"reported_pixel":p["pixel_xy"],"target_cm_xy":p["ground_cm_xy"],"estimated_net_cm":net,"latest_fit_valid":f["latest_valid"]})
}

#[cfg(test)]
mod tests {
    use super::*;
    fn context() -> V {
        json!({"current_image_id":2,"task_model":{},"capabilities":{"move_to":true,"rotate_left":true},"floor_band_pct":[60,85]})
    }
    fn response() -> V {
        json!({"localized":true,"action":{"type":"move_to","image_id":2,"point_pct":[50,70]},"plan":{"current_state":"x","global_plan":"y","remaining_plan":"z"},"observation":"clear"})
    }
    #[test]
    fn body_position_for_major_decisions() {
        let mut c = context();
        c["body_position_policy"] = json!("required");
        c["plan"] = response()["plan"].clone();
        let mut r = json!({"action":response()["action"]});
        assert!(validate(&r, &c).is_ok());
        r["action"] = json!({"type":"rotate_left","duration_ms":600});
        r["observation"] = json!("Check landmark.");
        r["turn_clearance"] = json!({"sides":"Both clear.","rear":"Clear floor."});
        assert!(validate(&r, &c).is_err());
        let body = json!({"camera":"At landmark","center":"Behind lens","rear":"Unknown","supporting_evidence":"Image 2","uncertainty":"Range unknown"});
        r["body_position"] = body.clone();
        assert!(validate(&r, &c).is_ok());
        let mut r = response();
        assert!(validate(&r, &c).is_err());
        r["body_position"] = body;
        assert!(validate(&r, &c).is_ok());
        for invalid in [json!(" "), json!(false), json!(null)] {
            r["body_position"]["rear"] = invalid;
            assert!(validate(&r, &c).is_err());
        }
    }

    #[test]
    fn action_bounds() {
        let c = context();
        let mut r = response();
        assert!(validate(&r, &c).is_ok());
        assert_eq!(pixels(&r["action"], 480), [320., 336.]);
        assert_eq!(pixels(&r["action"], 360), [320., 252.]);
        for a in [
            json!({"type":"move_to","image_id":1,"point_pct":[50,70]}),
            json!({"type":"move_to","image_id":2,"point_pct":[50,56]}),
            json!({"type":"rotate_left","duration_ms":1801}),
            json!({"type":"request_analysis"}),
            json!({"type":"hold"}),
        ] {
            r["action"] = a;
            assert!(validate(&r, &c).is_err())
        }
    }
    #[test]
    fn incremental_plan() {
        let mut c = context();
        let mut r = json!({"action":response()["action"]});
        assert!(validate(&r, &c).is_err());
        c["plan"] = response()["plan"].clone();
        assert_eq!(validate(&r, &c).unwrap().1, c["plan"]);
        r["localized"] = json!(true);
        r["plan_update"] = json!({"current_state":"new"});
        let (_, plan) = validate(&r, &c).unwrap();
        assert_eq!(
            plan,
            json!({"global_plan":"y","current_state":"new","remaining_plan":"z"})
        );
        assert_eq!(c["plan"]["current_state"], "x");
        for bad in [
            json!({}),
            json!({"unknown":"x"}),
            json!({"current_state":null}),
            json!({"current_state":" "}),
        ] {
            r["plan_update"] = bad;
            assert!(validate(&r, &c).is_err());
        }
    }
    #[test]
    fn initial_example_matches_validator() {
        let c =
            json!({"current_image_id":1,"capabilities":{"observe":true},"summary_required":true});
        let guides: V = serde_json::from_str(include_str!("../reply_guides.json")).unwrap();
        let mut r = guides["initial"]["example"].clone();
        assert!(validate(&r, &c).is_ok());
        r["full_plan"] = r["plan"].take();
        assert!(validate(&r, &c)
            .unwrap_err()
            .to_string()
            .contains("full_plan"));
    }

    #[test]
    fn required_state_is_explicit_and_finish_has_evidence() {
        let mut c = context();
        c["plan"] = response()["plan"].clone();
        c["capabilities"]["request_analysis"] = json!(true);
        c["capabilities"]["finish"] = json!(true);
        c["state_update_required"] = json!(true);
        let mut r = json!({"action":response()["action"]});
        assert!(validate(&r, &c).is_err());
        r["plan_update"] = json!({"remaining_plan":"Wait"});
        assert!(validate(&r, &c).is_err());
        r["localized"] = json!(true);
        r["plan_update"]["current_state"] = json!("Location verified after stall in image 2");
        assert!(validate(&r, &c).is_ok());
        assert!(validate(&response(), &c).is_ok());
        let request =
            json!({"action":{"type":"request_analysis"},"observation":"Compare images 1 and 2."});
        assert!(validate(&request, &c).is_ok());
        c["state_update_required"] = json!(false);
        r["action"] = json!({"type":"finish"});
        assert!(validate(&r, &c).is_err());
        r["observation"] = json!("Goal confirmed in image 2.");
        assert!(validate(&r, &c).is_err());
        r["plan_update"]["remaining_plan"] = json!("None");
        assert!(validate(&r, &c).is_ok());
        r["plan_update"]
            .as_object_mut()
            .unwrap()
            .remove("current_state");
        assert!(validate(&r, &c).is_err());
    }

    #[test]
    fn missing_depth_does_not_veto_visual_clearance() {
        let mut r = response();
        r["action"] = json!({"type":"rotate_left","duration_ms":450});
        r["observation"] = json!("DA3 has no_data. Check the side landmark.");
        r["turn_clearance"] = json!({
            "sides":"Images 1 and 2 show both edges outside the turning arc.",
            "rear":"Image 1 shows broad empty floor behind both corners after the straight approach."
        });
        assert!(validate(&r, &context()).is_ok());
        r["turn_clearance"]["rear"] = json!("Rear corner clearance is unknown.");
        assert!(validate(&r, &context()).is_err());
    }

    #[test]
    fn uncertain_position_blocks_progress_until_reassessed() {
        let mut c = context();
        c["plan"] = response()["plan"].clone();
        c["capabilities"]["finish"] = json!(true);
        c["capabilities"]["ask_user"] = json!(true);
        c["capabilities"]["request_analysis"] = json!(true);
        let mut r = json!({"action":response()["action"],"observation":"Lost sight of the shelf.",
            "plan_update":{"current_state":"Shelf may be alongside","remaining_plan":"None"}});
        for flag in [V::Null, json!("false"), json!(0), json!(false)] {
            r["localized"] = flag;
            assert!(validate(&r, &c).is_err());
        }
        r["action"] = json!({"type":"finish"});
        assert!(validate(&r, &c).is_err());
        r["action"] = json!({"type":"ask_user","message":"Please check the rear clearance."});
        assert!(validate(&r, &c).is_ok());
        r["action"] = json!({"type":"rotate_left","duration_ms":450,"image_id":2});
        assert!(validate(&r, &c)
            .unwrap_err()
            .to_string()
            .contains("duration_ms"));
        r["action"].as_object_mut().unwrap().remove("image_id");
        assert!(validate(&r, &c).is_err());
        r["turn_clearance"] = json!({"sides":"Image 2 shows a wide aisle."});
        assert!(validate(&r, &c).is_err());
        r["turn_clearance"]["rear"] = json!("Image 1 shows the clear path behind the wheels.");
        assert!(validate(&r, &c).is_ok());
        r.as_object_mut().unwrap().remove("observation");
        assert!(validate(&r, &c).is_err());
        c["previously_uncertain"] = json!(true);
        let mut next = json!({"action":response()["action"]});
        assert!(validate(&next, &c).is_err());
        next["localized"] = json!(true);
        next["plan_update"] = json!({"current_state":"Facing the aisle"});
        assert!(validate(&next, &c).is_err());
        next["observation"] = json!("Image 2 shows the same shelf on the left.");
        assert!(validate(&next, &c).is_ok());
        assert!(validate(
            &json!({"action":{"type":"request_analysis"},"observation":"Compare images 1 and 2."}),
            &c
        )
        .is_ok());
    }

    #[test]
    fn stale_motion() {
        let s = json!({"ground_flow":{"source_seq":3,"right_cm":3,"forward_cm":4}});
        let a = &response()["action"];
        let stale = feedback(&s, a, &json!(2), "");
        assert!(stale["ground_flow"].is_null());
        let good = feedback(&s, a, &json!(3), "");
        let m = summary(a, &good, "Insufficient cumulative progress", 3);
        assert_eq!(m["estimated_net_cm"], 5.);
        assert_eq!(m["status"], "STALLED");
    }
    #[test]
    fn normalize_only_prose() {
        let r = parse(r#"{"observation":"90° → ４５°","action":{"type":"ｆinish"}}"#).unwrap();
        assert_eq!(r["observation"], "90 deg -> 45 deg");
        assert_eq!(r["action"]["type"], "ｆinish");
    }
    #[test]
    fn deep_summary() {
        let mut c = context();
        c["summary_required"] = json!(true);
        let mut r = response();
        assert!(validate(&r, &c).is_err());
        r["decision_summary"] =
            json!({"evidence":"x","alternative":"y","uncertainty":"z","next_check":"w"});
        assert!(validate(&r, &c).is_ok());
        r["plan"]["current_state"] = json!("a".repeat(5000));
        assert!(validate(&r, &c).is_ok());
    }
}

#[cfg(test)]
mod survey_tests {
    use super::*;
    #[test]
    fn expert_may_only_propose_a_plan() {
        let sample: V = serde_json::from_str(include_str!("../reply_guides.json")).unwrap();
        let first = &sample["initial"]["example"];
        let mut p = json!({"task_model":first["task_model"],"plan":first["plan"],"assessment":first["decision_summary"]});
        assert!(expert_plan(&p).is_ok());
        p["action"] = json!({"type":"move_to"});
        assert!(expert_plan(&p).is_err());
        p.as_object_mut().unwrap().remove("action");
        p["plan"]["current_state"] = json!("");
        assert!(expert_plan(&p).is_err());
        assert!(!valid_review_ids(
            &json!({"evidence":"Image IDs 1 and 3."}),
            2
        ));
        assert!(valid_review_ids(
            &json!({"evidence":"Image 1, panel 10 and image #2."}),
            2
        ));
    }
    #[test]
    fn scan_needs_capability_and_sweep_evidence() {
        let guides: V = serde_json::from_str(include_str!("../reply_guides.json")).unwrap();
        let mut r = guides["initial"]["example"].clone();
        let mut ctx = json!({"current_image_id":1,"capabilities":{}});
        r["action"] = json!({"type":"scan_clockwise"});
        r["localized"] = json!(false);
        r["turn_clearance"] = json!({"sides":"Wide aisle both sides in image 1.","rear":"Prior views show a clear rear sweep."});
        assert!(validate(&r, &ctx).is_err());
        ctx["capabilities"]["scan_clockwise"] = json!(true);
        assert!(validate(&r, &ctx).is_ok());
        r["action"]["duration_ms"] = json!(1000);
        assert!(validate(&r, &ctx).is_err());
        r["action"] = json!({"type":"scan_clockwise"});
        r["turn_clearance"]["rear"] = json!("The scan did not report contact.");
        assert!(validate(&r, &ctx).is_err());
        r.as_object_mut().unwrap().remove("turn_clearance");
        assert!(validate(&r, &ctx).is_err());
    }
}

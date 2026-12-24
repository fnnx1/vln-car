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
pub fn report(v: &V) -> bool {
    fields(v, &["evidence", "alternative", "uncertainty", "next_check"])
}
pub fn pixels(a: &V) -> [f64; 2] {
    let p = &a["point_pct"];
    [p[0].as_f64().unwrap() * 6.4, p[1].as_f64().unwrap() * 4.8]
}
pub fn validate(r: &V, c: &V) -> Result<V> {
    ensure!(
        r.as_object().is_some_and(|o| o.keys().all(|k| matches!(
            k.as_str(),
            "action"
                | "plan"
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
        text(&r["observation"]),
        "Provide observation as nonempty English ASCII text"
    );
    ensure!(
        fields(
            &r["plan"],
            &["global_plan", "current_state", "remaining_plan"]
        ),
        "Provide exactly three English ASCII plan fields"
    );
    if c["summary_required"] == true || r.get("decision_summary").is_some() {
        ensure!(report(&r["decision_summary"]), "Invalid decision_summary")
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
    let n = a.as_object().unwrap().len();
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
        "rotate_left" | "rotate_right" => {
            n == 2
                && a["duration_ms"]
                    .as_u64()
                    .is_some_and(|v| (300..=1800).contains(&v))
        }
        "ask_user" => n == 2 && text(&a["message"]),
        "observe" | "finish" | "request_analysis" => n == 1,
        _ => false,
    };
    ensure!(
        valid,
        "Invalid action arguments, floor band or current image ID"
    );
    Ok(model)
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
        json!({"action":{"type":"move_to","image_id":2,"point_pct":[50,70]},"plan":{"current_state":"x","global_plan":"y","remaining_plan":"z"},"observation":"clear"})
    }
    #[test]
    fn action_bounds() {
        let c = context();
        let mut r = response();
        assert!(validate(&r, &c).is_ok());
        assert_eq!(pixels(&r["action"]), [320., 336.]);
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

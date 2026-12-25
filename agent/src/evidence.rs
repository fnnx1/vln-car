// Project telemetry into model evidence. Raw measurements stay in the controller
// and the local frame/scan logs; new telemetry fields are private by default.
use serde_json::{json, Value as V};

pub fn event(text: &str) -> &str {
    match text {
        "Within 5 cm of the selected floor point" => "Local waypoint reached",
        "Select ground inside the green zone, within 100 cm" => {
            "Select closer floor in the allowed band"
        }
        s if s.starts_with("Insufficient cumulative progress") => {
            "Insufficient cumulative progress"
        }
        s if s.contains(" cm") || s.contains(" deg") => {
            "Recheck motion and the selected ground point"
        }
        _ => text,
    }
}

pub fn waypoint(s: &V) -> V {
    json!({"source_image_id":s["source_image_id"], "result_image_id":s["result_image_id"],
           "status":s["status"], "requested_pct":s["requested_pct"]})
}

fn motion(f: &V) -> V {
    let (Some(forward), Some(right), Some(yaw)) = (
        f["forward_cm"].as_f64(),
        f["right_cm"].as_f64(),
        f["yaw_right_deg"].as_f64(),
    ) else {
        return json!({"tracking":"unknown"});
    };
    if f["latest_valid"] != true {
        return json!({"tracking":"incomplete"});
    }
    // Describe direction only. A small residual is not evidence of a turn.
    fn direction(x: f64, deadband: f64) -> &'static str {
        if x.abs() <= deadband {
            "slight_or_none"
        } else if x < 0. {
            "left"
        } else {
            "right"
        }
    }
    let longitudinal = if forward.abs() <= 5. {
        "slight_or_none"
    } else if forward > 0. {
        "forward"
    } else {
        "backward"
    };
    json!({"tracking": if f["rejected_updates"].as_u64().unwrap_or(0)>0 {"gaps"} else {"latest_fit_valid"},
           "longitudinal":longitudinal,"drift":direction(right,2.),"steering":direction(yaw,3.)})
}

pub fn frame(raw: &V) -> V {
    let mut out = json!({"image_id":raw["image_id"],"event":event(raw["event"].as_str().unwrap_or("")),
        "previous_action":raw["previous_action"],
        "motion_record":{"observed_travel":raw["motion_record"]["observed_travel"],
        "valid_image_ids_inclusive":raw["motion_record"]["valid_image_ids_inclusive"]}});
    if let Some(summary) = raw.get("preceding_scan") {
        out["preceding_scan"] = sweep(summary);
    }
    if let Some(s) = raw.get("motion_summary") {
        out["motion_summary"] = waypoint(s);
        out["motion_feedback"] = motion(&raw["motion_feedback"]["ground_flow"]);
    }
    out
}

pub fn sweep(summary: &V) -> V {
    json!({"scan":summary["scan"],"complete":summary["complete"],
           "scan_format":summary["scan_format"],"views":summary["views"],
           "tracking_gaps":summary["unmatched_seq_ranges"].as_array().is_some_and(|a| !a.is_empty())})
}

pub fn view(label: &V) -> V {
    let mut out = json!({"clockwise_view":label["clockwise_view"]});
    if let Some(deg) = label["bearing_deg"].as_f64() {
        let directions = [
            "front",
            "front-right",
            "right",
            "rear-right",
            "rear",
            "rear-left",
            "left",
            "front-left",
        ];
        out["approx_direction"] = json!(directions[((deg / 45.).round() as usize) % 8]);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn movement_is_directional_only() {
        let mut raw = json!({"image_id":2,"board_frame_seq":300,
            "event":"Within 5 cm of the selected floor point",
            "motion_summary":{"status":"REACHED","estimated_net_cm":51.1,"target_cm_xy":[2,52]},
            "motion_feedback":{"ground_flow":{"forward_cm":51.0,"right_cm":-3.1,
            "yaw_right_deg":4.5,"latest_valid":true,"rejected_updates":1}}});
        let e = frame(&raw);
        assert_eq!(
            e["motion_feedback"],
            json!({"tracking":"gaps","longitudinal":"forward","drift":"left","steering":"right"})
        );
        assert_eq!(e["event"], "Local waypoint reached");
        for key in ["_cm", "_deg", "board_frame_seq", "51.1", "5 cm"] {
            assert!(!e.to_string().contains(key));
        }
        raw["motion_feedback"]["ground_flow"]["latest_valid"] = json!(false);
        assert_eq!(
            frame(&raw)["motion_feedback"],
            json!({"tracking":"incomplete"})
        );
        assert_eq!(motion(&V::Null), json!({"tracking":"unknown"}));
        assert_eq!(
            view(&json!({"clockwise_view":1})),
            json!({"clockwise_view":1})
        );
        assert_eq!(
            view(&json!({"bearing_deg":359.9}))["approx_direction"],
            "front"
        );
    }
}

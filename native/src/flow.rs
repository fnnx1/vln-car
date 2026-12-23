//! Compose accepted ground transforms without another image-processing pass.
use serde_json::{json, Value};

pub struct Flow {
    source_seq: u32,
    selected_pixel: [f64; 2],
    selected_ground_cm: [f64; 2],
    last_attempt_seq: Option<u32>,
    last_seq: u32,
    c: f64,
    s: f64,
    x: f64,
    y: f64,
    yaw: f64,
    accepted: u32,
    rejected: u32,
    inliers: u64,
    min_inliers: i32,
    latest_valid: bool,
}

impl Flow {
    pub fn new(seq: u32, selected_pixel: [f64; 2], selected_ground_cm: [f64; 2]) -> Self {
        Self {
            source_seq: seq,
            selected_pixel,
            selected_ground_cm,
            last_attempt_seq: None,
            last_seq: seq,
            c: 1.,
            s: 0.,
            x: 0.,
            y: 0.,
            yaw: 0.,
            accepted: 0,
            rejected: 0,
            inliers: 0,
            min_inliers: i32::MAX,
            latest_valid: false,
        }
    }
    pub fn record(&mut self, seq: u32, n: i32, [c, s, x, y]: [f64; 4]) {
        self.last_attempt_seq = Some(seq);
        self.latest_valid =
            n >= 8 && [c, s, x, y].iter().all(|v| v.is_finite()) && (c.hypot(s) - 1.).abs() < 1e-6;
        if !self.latest_valid {
            self.rejected += 1;
            return;
        }
        // A recovered fit maps the last accepted reference directly to this frame.
        (self.x, self.y) = (c * self.x - s * self.y + x, s * self.x + c * self.y + y);
        (self.c, self.s) = (c * self.c - s * self.s, s * self.c + c * self.s);
        self.yaw += s.atan2(c).to_degrees();
        self.last_seq = seq;
        self.accepted += 1;
        self.inliers += n as u64;
        self.min_inliers = self.min_inliers.min(n);
    }
    pub fn summary(&self) -> Value {
        let available = self.accepted > 0;
        json!({
            "source": "ground_lk_ransac",
            "source_seq": self.source_seq, "last_valid_seq": available.then_some(self.last_seq),
            "last_attempt_seq": self.last_attempt_seq,
            "selected_point": {
                "pixel_xy": self.selected_pixel,
                "ground_cm_xy": self.selected_ground_cm
            },
            "reference_frame": "action_start_front_edge_center_x_right_y_forward",
            "right_cm": available.then_some(-(self.c*self.x+self.s*self.y)),
            "forward_cm": available.then_some(self.s*self.x-self.c*self.y),
            "yaw_right_deg": available.then_some(self.yaw),
            "accepted_updates": self.accepted, "rejected_updates": self.rejected,
            "latest_valid": self.latest_valid,
            "min_inliers": available.then_some(self.min_inliers),
            "mean_inliers": available.then(|| self.inliers as f64/self.accepted as f64)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn near(v: &Value, key: &str, expected: f64) {
        assert!((v[key].as_f64().unwrap() - expected).abs() < 1e-8, "{v}");
    }
    #[test]
    fn unavailable_and_reset() {
        let mut f = Flow::new(10, [300., 350.], [2., 48.]);
        f.record(11, 0, [0.; 4]);
        assert!(f.summary()["forward_cm"].is_null());
        assert_eq!(f.summary()["rejected_updates"], 1);
        let fresh = Flow::new(12, [300., 350.], [2., 48.]).summary();
        assert!(fresh["last_valid_seq"].is_null());
        assert_eq!(fresh["selected_point"]["pixel_xy"], json!([300., 350.]));
        assert_eq!(fresh["selected_point"]["ground_cm_xy"], json!([2., 48.]));
    }
    #[test]
    fn stationary_and_translation() {
        let mut f = Flow::new(1, [300., 350.], [2., 48.]);
        f.record(2, 12, [1., 0., 0., 0.]);
        near(&f.summary(), "forward_cm", 0.);
        f.record(3, 10, [1., 0., -2., -5.]);
        near(&f.summary(), "right_cm", 2.);
        near(&f.summary(), "forward_cm", 5.);
        near(&f.summary(), "mean_inliers", 11.);
    }
    #[test]
    fn turn_then_forward() {
        for sign in [-1., 1.] {
            let mut f = Flow::new(1, [300., 350.], [2., 48.]);
            // Small per-frame rotations compose to a quarter turn.
            let a = sign * std::f64::consts::FRAC_PI_2 / 20.;
            for seq in 2..22 {
                f.record(seq, 12, [a.cos(), a.sin(), 0., 0.]);
            }
            f.record(22, 12, [1., 0., 0., -10.]);
            near(&f.summary(), "right_cm", sign * 10.);
            near(&f.summary(), "forward_cm", 0.);
            near(&f.summary(), "yaw_right_deg", sign * 90.);
        }
    }
    #[test]
    fn failure_then_recovery_counts_once() {
        let mut f = Flow::new(1, [300., 350.], [2., 48.]);
        f.record(2, 9, [1., 0., 0., -2.]);
        f.record(3, 0, [0.; 4]);
        assert_eq!(f.summary()["latest_valid"], false);
        assert_eq!(f.summary()["last_valid_seq"], 2);
        f.record(4, 8, [1., 0., 0., -3.]);
        near(&f.summary(), "forward_cm", 5.);
        assert_eq!(f.summary()["accepted_updates"], 2);
        assert_eq!(f.summary()["last_attempt_seq"], 4);
        f.record(5, 9, [f64::NAN, 0., 0., 0.]);
        assert_eq!(f.summary()["rejected_updates"], 2);
    }
}

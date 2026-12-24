// Estimate clockwise progress from overlapping camera views. The off-axis lens
// introduces parallax. Use integrated shifts for sampling and alignment,
// but verify return from the observed overlap with the initial view.
use anyhow::{ensure, Result};
use image::RgbImage;
use serde_json::{json, Value as V};
use std::{
    path::PathBuf,
    time::{Duration, Instant},
};
mod panorama;

#[derive(Clone, Copy, PartialEq)]
pub enum Format {
    Auto,
    Panorama,
    Frames,
}
impl Format {
    fn name(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Panorama => "panorama",
            Self::Frames => "frames",
        }
    }
    pub fn parse(value: &V) -> Result<Self> {
        match value.as_str() {
            None if value.is_null() => Ok(Self::Auto),
            Some("auto") => Ok(Self::Auto),
            Some("panorama") => Ok(Self::Panorama),
            Some("frames") => Ok(Self::Frames),
            _ => anyhow::bail!("Expected scanFormat auto, panorama or frames"),
        }
    }
}

#[derive(Clone, Copy)]
pub struct Optics {
    focal: f64,
    center: f64,
    pitch: f64,
}
impl Optics {
    pub fn simulated() -> Self {
        let c: V = serde_json::from_str(include_str!("../../sim/camera.json")).unwrap();
        Self {
            focal: c["focal"].as_f64().unwrap(),
            center: c["principalX"].as_f64().unwrap(),
            pitch: c["pitch"].as_f64().unwrap(),
        }
    }
    pub fn measured(degrees: f64) -> Result<Self> {
        ensure!(
            (75.0..=110.).contains(&degrees),
            "Scan requires measured horizontal FOV of 75..110 deg"
        );
        Ok(Self {
            focal: 320. / (degrees / 2.).to_radians().tan(),
            center: 320.,
            pitch: 0.,
        })
    }
}

// Each column is half a degree. Favor upright edges around the horizon over
// nearby floor texture, where the offset from the pivot matters most.
const W: usize = 136;
const H: usize = 16;
const RANGE: i32 = 32;
struct Strip(Vec<[u8; 3]>);
impl Strip {
    fn project(im: &RgbImage, lens: Optics) -> Self {
        let mut data = Vec::with_capacity(W * H);
        let (s, c) = lens.pitch.sin_cos();
        for x in 0..W {
            let (dx, dz) = ((x as f64 - 67.5) * 0.5).to_radians().sin_cos();
            for y in 0..H {
                let dy = (y as f64 - 7.5) * 0.043;
                let scale = lens.focal / (dz * c + dy * s);
                let u = (lens.center + scale * dx) as u32;
                let v = (im.height() as f64 / 2. + scale * (dy * c - dz * s)) as u32;
                data.push(
                    im.get_pixel(u.min(im.width() - 1), v.min(im.height() - 1))
                        .0,
                )
            }
        }
        Self(data)
    }
    fn cost(&self, new: &Self, shift: i32) -> f64 {
        let n = (W - shift.unsigned_abs() as usize) * H;
        let a = &self.0[shift.max(0) as usize * H..];
        let b = &new.0[(-shift).max(0) as usize * H..];
        let mut error = 0u32;
        for (p, q) in a.iter().zip(b).take(n) {
            error += (p[0].abs_diff(q[0]) as u32
                + p[1].abs_diff(q[1]) as u32
                + p[2].abs_diff(q[2]) as u32)
                .min(180)
        }
        error as f64 / (3 * n) as f64
    }
    fn offset(&self, new: &Self) -> Result<(f64, f64)> {
        let scores: Vec<f64> = (-RANGE..=RANGE).map(|dx| self.cost(new, dx)).collect();
        let (i, &best) = scores
            .iter()
            .enumerate()
            .min_by(|a, b| a.1.total_cmp(b.1))
            .unwrap();
        ensure!(
            i > 0 && i + 1 < scores.len() && best < 14.,
            "Scan lost visual overlap"
        );
        let second = scores
            .iter()
            .enumerate()
            .filter(|(j, _)| j.abs_diff(i) >= 6)
            .map(|(_, s)| *s)
            .fold(f64::INFINITY, f64::min);
        ensure!(
            second > best * 1.08 + 0.6,
            "Scan ambiguous or too little texture"
        );
        let (l, r) = (scores[i - 1] - best, scores[i + 1] - best);
        let sub = (l - r) / (l + r).max(0.001) * 0.5;
        Ok(((i as f64 - RANGE as f64 + sub) * 0.5, best))
    }
}

#[derive(Clone)]
pub struct Sample {
    pub path: PathBuf,
    pub label: V,
    progress: f64,
}
pub struct Survey {
    pub samples: Vec<Sample>,
    pub summary: V,
    pub panorama: Option<PathBuf>,
    pub partial: bool,
    sweep: f64,
    optics: Optics,
}
pub struct Scan {
    optics: Optics,
    first: Strip,
    prev: Option<Strip>,
    start: Instant,
    progress_at: Instant,
    checkpoint: f64,
    total: f64,
    seq: u64,
    next: f64,
    folder: PathBuf,
    samples: Vec<Sample>,
    weak_frames: u8,
    last_match: Instant,
    gaps: Vec<(u64, u64)>,
}
impl Scan {
    pub fn new(
        lens: Optics,
        folder: PathBuf,
        im: &RgbImage,
        seq: u64,
        now: Instant,
    ) -> Result<Self> {
        let first = Strip::project(im, lens);
        first.offset(&first)?;
        std::fs::create_dir(&folder)?;
        let mut scan = Self {
            optics: lens,
            first,
            prev: None,
            start: now,
            progress_at: now,
            checkpoint: 0.,
            total: 0.,
            seq,
            next: 0.,
            folder,
            samples: vec![],
            weak_frames: 0,
            last_match: now,
            gaps: vec![],
        };
        scan.save(im)?;
        Ok(scan)
    }
    fn save(&mut self, im: &RgbImage) -> Result<()> {
        let index = self.samples.len() + 1;
        ensure!(index <= 12, "Scan sample limit");
        let path = self.folder.join(format!("{index:02}.jpg"));
        image::codecs::jpeg::JpegEncoder::new_with_quality(std::fs::File::create(&path)?, 90)
            .encode_image(im)?;
        let label = json!({"clockwise_view":index,"board_frame_seq":self.seq});
        self.samples.push(Sample {
            path,
            label,
            progress: self.total,
        });
        self.next += 45.;
        Ok(())
    }
    pub fn same_frame(&self, seq: u64) -> bool {
        self.seq == seq
    }
    pub fn latest(&self) -> &Sample {
        self.samples.last().unwrap()
    }
    pub fn check_time(&self, now: Instant) -> Result<()> {
        ensure!(now - self.start < Duration::from_secs(24), "Scan timed out");
        ensure!(
            now - self.progress_at < Duration::from_millis(1250),
            "No clockwise visual progress"
        );
        Ok(())
    }
    pub fn update(&mut self, im: &RgbImage, seq: u64, now: Instant) -> Result<bool> {
        self.check_time(now)?;
        ensure!(seq > self.seq, "Scan needs a fresh frame");
        self.seq = seq;
        let new = Strip::project(im, self.optics);
        // Keep the last trusted anchor. Never renew the lease or the
        // progress deadline based on an unmatched observation.
        let Ok((delta, _)) = self.prev.as_ref().unwrap_or(&self.first).offset(&new) else {
            if self.weak_frames == 0 {
                self.gaps.push((seq, seq));
            }
            self.gaps.last_mut().unwrap().1 = seq;
            self.weak_frames += 1;
            return Ok(false);
        };
        self.weak_frames = 0;
        self.last_match = now;
        ensure!(delta >= -0.8, "Scan reversed");
        self.total += delta;
        if self.total >= self.checkpoint + 2. {
            self.checkpoint = self.total;
            self.progress_at = now;
        }
        ensure!(self.total < 480., "Scan could not verify return");
        if self.total >= 310. {
            if let Ok((shift, cost)) = self.first.offset(&new) {
                if shift.abs() <= 12. && cost < 6. && shift >= -1.5 {
                    // Anchor the accumulated scale to the visual crossing,
                    // excluding any overshoot in the last moving frame.
                    self.total -= shift;
                    return Ok(true);
                }
            }
        }
        if self.total >= self.next {
            self.save(im)?;
        }
        self.prev = Some(new);
        Ok(false)
    }
    pub fn unmatched(&self) -> bool {
        self.weak_frames > 0
    }
    pub fn lost(&self, now: Instant) -> bool {
        self.unmatched()
            && (self.weak_frames >= 3 || now - self.last_match >= Duration::from_millis(250))
    }
    pub fn partial(self, seq: u64, format: Format) -> Result<Survey> {
        ensure!(
            self.unmatched() && seq > self.seq,
            "Missing stopped view after overlap loss"
        );
        let summary = json!({
            "scan":"Incomplete clockwise sweep. Lost visual overlap. No verified return. View 1 is the pre-turn heading. The final heading is unknown. Do not infer full coverage, clearance or passage. Use the separate numbered stopped view to recover your bearings.",
            "complete":false, "scan_format":"frames", "requested_format":format.name(),
            "unmatched_seq_ranges":self.gaps, "settled_seq":seq, "views":self.samples.len()
        });
        self.survey(summary, true)
    }
    pub fn finish(mut self, im: &RgbImage, seq: u64, format: Format) -> Result<Survey> {
        ensure!(seq > self.seq, "Missing settled scan frame");
        let (shift, cost) = self.first.offset(&Strip::project(im, self.optics))?;
        ensure!(
            self.total >= 310. && shift.abs() <= 12. && cost < 6.,
            "Scan return unconfirmed after stop"
        );
        for sample in &mut self.samples {
            let angle = sample.progress * 360. / self.total;
            sample.label["bearing_deg"] = json!((angle * 10.).round() / 10.);
        }
        let summary = json!({"scan":"Clockwise in-place sweep. Visual return only. Bearing estimates are clockwise relative to the pre-turn heading. Overlap and parallax vary. Auxiliary views have no image_id. Use the following numbered image for control.",
            "scan_format":format.name(),"complete":true,"unmatched_seq_ranges":self.gaps,
            "views":self.samples.len(),"return_offset_estimate_deg":(shift*10.).round()/10.,"settled_seq":seq});
        self.survey(summary, false)
    }
    fn survey(self, summary: V, partial: bool) -> Result<Survey> {
        std::fs::write(self.folder.join(if partial {"partial.json"} else {"scan.json"}),json!({"summary":summary,"frames":self.samples.iter().map(|s|&s.label).collect::<Vec<_>>()}).to_string())?;
        Ok(Survey {
            samples: self.samples,
            summary,
            panorama: None,
            partial,
            sweep: self.total,
            optics: self.optics,
        })
    }
}

impl Survey {
    // The compact contact sheet is only used by the automatic format.
    pub fn sheet(&self) -> Result<PathBuf> {
        const DIGITS: [u16; 10] = [
            0o75557, 0o26227, 0o71747, 0o71717, 0o55711, 0o74717, 0o74757, 0o71111, 0o75757,
            0o75717,
        ];
        let path = self.samples[0].path.with_file_name("overview.jpg");
        let cols = if self.samples.len() > 9 { 4 } else { 3 };
        let rows = (self.samples.len() as u32).div_ceil(cols);
        let mut out = RgbImage::new(260 * cols, 148 * rows);
        for (i, sample) in self.samples.iter().enumerate() {
            let x = i as u32 % cols * 260 + 2;
            let y = i as u32 / cols * 148 + 2;
            let tile = image::open(&sample.path)?
                .resize_exact(256, 144, image::imageops::FilterType::Triangle)
                .into_rgb8();
            image::imageops::replace(&mut out, &tile, x.into(), y.into());
            for (n, ch) in format!("{:02}", i + 1).bytes().enumerate() {
                let bits = DIGITS[(ch - b'0') as usize];
                for u in 0..15 {
                    for v in 0..21 {
                        let on = (3..12).contains(&u)
                            && (3..18).contains(&v)
                            && bits & (1 << (14 - (v / 3 - 1) * 3 - (u / 3 - 1))) != 0;
                        out.put_pixel(
                            x + n as u32 * 15 + u,
                            y + v,
                            image::Rgb([if on { 255 } else { 0 }; 3]),
                        );
                    }
                }
            }
        }
        image::codecs::jpeg::JpegEncoder::new_with_quality(std::fs::File::create(&path)?, 90)
            .encode_image(&out)?;
        Ok(path)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgb;
    // Synthetic cylindrical color pattern, using the same rectilinear projection
    // as a stationary pinhole rotating about its optical center.
    fn panorama(degrees: f64) -> RgbImage {
        let mut im = RgbImage::new(640, 360);
        for x in 0..640 {
            let a = ((x as f64 - 320.) / 320.).atan() + degrees.to_radians();
            let rgb = Rgb([7., 17., 31.].map(|n| (120. + 100. * (n * a).sin()) as u8));
            for y in 0..360 {
                im.put_pixel(x, y, rgb);
            }
        }
        im
    }
    fn folder() -> PathBuf {
        std::env::temp_dir().join(format!(
            "vln-test-{}-{:?}",
            std::process::id(),
            std::thread::current().id()
        ))
    }
    #[test]
    fn only_accept_visual_return_after_a_sweep() {
        let now = Instant::now();
        let dir = folder();
        let lens = Optics::measured(90.).unwrap();
        let mut scan = Scan::new(lens, dir.clone(), &panorama(0.), 1, now).unwrap();
        for n in 1..=45 {
            let im = panorama(8. * n as f64);
            let closed = scan
                .update(&im, n + 1, now + Duration::from_millis(n * 180))
                .unwrap();
            assert_eq!(closed, n == 45);
        }
        let survey = scan.finish(&panorama(1.), 47, Format::Panorama).unwrap();
        assert_eq!(survey.samples.len(), 8);
        assert!(dir.join("scan.json").is_file());
        assert_eq!(
            image::image_dimensions(survey.sheet().unwrap()).unwrap(),
            (780, 444)
        );
        let panorama = survey.stitch().unwrap().panorama.unwrap();
        let strip = image::open(panorama).unwrap().into_rgb8();
        assert_eq!(strip.dimensions(), (2048, 288));
        // Compare the entire output period with the known cylindrical
        // signal. This also catches mirrors, duplicated views and wrap gaps.
        for x in 0..strip.width() {
            let angle = (x as f64 + 0.5) * std::f64::consts::TAU / strip.width() as f64
                - std::f64::consts::PI;
            for (i, n) in [7., 17., 31.].iter().enumerate() {
                let expected = 120. + 100. * (n * angle).sin();
                let actual = strip.get_pixel(x, 144)[i] as f64;
                assert!(
                    (expected - actual).abs() < 20.,
                    "Column {x}, {expected} vs {actual}"
                );
            }
        }
        std::fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn gap_uses_last_reliable_anchor_and_never_extends_progress() {
        let now = Instant::now();
        let dir = folder();
        let mut scan = Scan::new(
            Optics::measured(90.).unwrap(),
            dir.clone(),
            &panorama(0.),
            1,
            now,
        )
        .unwrap();
        for i in 1..=6 {
            scan.update(&panorama(6. * i as f64), i + 1, now).unwrap();
        }
        let blank = RgbImage::new(640, 360);
        let total = scan.total;
        scan.update(&blank, 8, now + Duration::from_millis(100))
            .unwrap();
        assert!(scan.unmatched());
        assert_eq!(scan.total, total);
        assert_eq!(scan.progress_at, now);
        assert!(!scan.lost(now + Duration::from_millis(249)));
        assert!(scan.lost(now + Duration::from_millis(250)));
        scan.update(&panorama(48.), 9, now + Duration::from_millis(200))
            .unwrap();
        assert!(!scan.unmatched());
        assert!((scan.total - 48.).abs() < 1.);
        assert_eq!(scan.gaps, vec![(8, 8)]);
        std::fs::remove_dir_all(dir).unwrap();
    }
    #[test]
    fn loss_of_evidence_aborts() {
        let now = Instant::now();
        let dir = folder();
        let lens = Optics::measured(90.).unwrap();
        assert!(Optics::measured(30.).is_err());
        assert!(Scan::new(lens, dir.clone(), &RgbImage::new(640, 360), 1, now).is_err());
        let mut scan = Scan::new(lens, dir.clone(), &panorama(0.), 1, now).unwrap();
        assert!(scan.check_time(now + Duration::from_secs(25)).is_err());
        assert!(scan.update(&panorama(0.), 1, now).is_err());
        assert!(!scan.update(&panorama(0.), 2, now).unwrap());
        assert!(scan.check_time(now + Duration::from_millis(1250)).is_err());
        assert!(scan.update(&panorama(-5.), 3, now).is_err());
        scan.total = 360.;
        assert!(scan.finish(&panorama(90.), 4, Format::Panorama).is_err());
        assert!(!dir.join("scan.json").exists());
        std::fs::remove_dir_all(dir).unwrap();
    }
}

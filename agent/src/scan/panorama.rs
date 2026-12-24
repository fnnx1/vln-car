// Clockwise cylindrical mosaic. Only the optically verified sweep and the
// camera intrinsics are available here. No simulator pose or motion commands.
use super::{Optics, Sample, Survey};
use anyhow::{ensure, Result};
use image::{imageops::interpolate_bilinear, Rgb, RgbImage};
use std::fs::File;

const WIDTH: u32 = 2048;
const FEATHER: i32 = 3;

struct Cylinder {
    lens: Optics,
    height: u32,
    radius: u32,
    degrees_per_pixel: f64,
}
impl Cylinder {
    fn project(&self, sample: &Sample) -> Result<RgbImage> {
        let src = image::open(&sample.path)?.into_rgb8();
        let mut out = RgbImage::new(2 * self.radius + 1, self.height);
        let (s, c) = self.lens.pitch.sin_cos();
        for x in 0..out.width() {
            let a = (x as f64 - self.radius as f64) * self.degrees_per_pixel;
            let (dx, dz) = a.to_radians().sin_cos();
            for y in 0..self.height {
                let dy = (y as f64 + 0.5 - self.height as f64 / 2.) / self.lens.focal + s / c;
                let scale = self.lens.focal / (dz * c + dy * s);
                let u = self.lens.center + scale * dx - 0.5;
                let v = src.height() as f64 / 2. + scale * (dy * c - dz * s) - 0.5;
                let pixel = interpolate_bilinear(&src, u as f32, v as f32)
                    .ok_or_else(|| anyhow::anyhow!("Panorama outside calibrated image"))?;
                out.put_pixel(x, y, pixel);
            }
        }
        Ok(out)
    }
}

fn difference(a: &Rgb<u8>, b: &Rgb<u8>) -> u32 {
    (0..3).map(|i| a[i].abs_diff(b[i]) as u32).sum()
}

// Find a low-disagreement path through each overlap. Keep it away from
// hard edges where a small parallax error could split a leg or a doorpost.
fn seam(left: &RgbImage, right: &RgbImage, gap: u32) -> Result<Vec<i32>> {
    let r = left.width() / 2;
    let lo = gap.saturating_sub(r) + FEATHER as u32;
    let hi = gap.min(r);
    ensure!(hi > lo + FEATHER as u32, "Insufficient panorama overlap");
    let n = (hi - lo - FEATHER as u32) as usize;
    let h = left.height() as usize;
    let mut prev = vec![0u32; n];
    let mut curr = prev.clone();
    let mut parent = vec![0usize; n * h];
    for y in 0..left.height() {
        for (i, cost) in curr.iter_mut().enumerate() {
            let x = lo + i as u32;
            let a = r + x;
            let b = a - gap;
            let mut error = 0;
            for d in 0..=4 {
                error += difference(left.get_pixel(a + d - 2, y), right.get_pixel(b + d - 2, y));
            }
            error += difference(left.get_pixel(a - 2, y), left.get_pixel(a + 2, y))
                + difference(right.get_pixel(b - 2, y), right.get_pixel(b + 2, y));
            let j = (i.saturating_sub(1)..=(i + 1).min(n - 1))
                .min_by_key(|&k| prev[k] + 15 * k.abs_diff(i) as u32)
                .unwrap();
            parent[y as usize * n + i] = j;
            *cost = prev[j] + 15 * j.abs_diff(i) as u32 + error + x.abs_diff(gap / 2) / 2;
        }
        std::mem::swap(&mut curr, &mut prev);
    }
    let mut i = (0..n).min_by_key(|&i| prev[i]).unwrap();
    let mut path = vec![0; h];
    for y in (0..h).rev() {
        path[y] = (lo + i as u32) as i32;
        i = parent[y * n + i];
    }
    Ok(path)
}

fn join(out: &mut RgbImage, start: u32, gap: u32, left: &RgbImage, right: &RgbImage) -> Result<()> {
    let r = left.width() / 2;
    let path = seam(left, right, gap)?;
    for (y, cut) in path.into_iter().enumerate() {
        let y = y as u32;
        for x in 0..gap {
            let d = x as i32 - cut;
            let pixel = if d <= -FEATHER {
                *left.get_pixel(r + x, y)
            } else if d >= FEATHER {
                *right.get_pixel(r + x - gap, y)
            } else {
                let a = left.get_pixel(r + x, y);
                let b = right.get_pixel(r + x - gap, y);
                Rgb([0, 1, 2].map(|i| {
                    ((a[i] as i32 * (FEATHER - d) + b[i] as i32 * (FEATHER + d)) / (FEATHER * 2))
                        as u8
                }))
            };
            out.put_pixel((start + x + WIDTH / 2) % WIDTH, y, pixel);
        }
    }
    Ok(())
}

impl Survey {
    pub fn stitch(mut self) -> Result<Self> {
        ensure!(!self.partial, "Cannot stitch an incomplete sweep");
        let first = &self.samples[0];
        let (_, height) = image::image_dimensions(&first.path)?;
        // Use the actual optical shifts to align nearby content, then
        // distribute loop drift over a single 360-degree output period.
        let degrees_per_pixel = self.sweep / WIDTH as f64;
        let cylinder = Cylinder {
            lens: self.optics,
            height: height * 4 / 5,
            radius: (33. / degrees_per_pixel).floor() as u32,
            degrees_per_pixel,
        };
        let mut out = RgbImage::new(WIDTH, cylinder.height);
        // Decode one input at a time. The wrap pair uses view 1 again.
        let mut left = cylinder.project(first)?;
        let mut start = 0;
        for sample in self.samples.iter().skip(1).chain([first]) {
            let end = if sample.progress == 0. {
                WIDTH
            } else {
                (sample.progress / degrees_per_pixel).round() as u32
            };
            // A near-duplicate immediately before loop closure provides
            // too little room for a seam. The first image covers this arc.
            if sample.progress > 0. && end + 12 > WIDTH {
                continue;
            }
            ensure!(end > start, "Invalid panorama sample order");
            let right = cylinder.project(sample)?;
            join(&mut out, start, end - start, &left, &right)?;
            start = end;
            left = right;
        }
        let path = first.path.with_file_name("panorama.jpg");
        image::codecs::jpeg::JpegEncoder::new_with_quality(File::create(&path)?, 90)
            .encode_image(&out)?;
        self.panorama = Some(path);
        Ok(self)
    }
}

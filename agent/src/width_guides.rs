// Simulator-only illustration. Never draw into the sensor or tracker input.
use anyhow::{ensure, Result};
use image::RgbImage;
use serde_json::Value;
use std::path::Path;

pub fn render(source: &Path) -> Result<()> {
    let c: Value = serde_json::from_str(include_str!("../../sim/camera.json"))?;
    let mut frame = image::open(source)?.into_rgb8();
    ensure!(
        frame.dimensions()
            == (
                c["imageWidth"].as_u64().unwrap() as u32,
                c["imageHeight"].as_u64().unwrap() as u32
            ),
        "Guide image does not match simulated camera"
    );
    draw(&mut frame, &c);
    image::codecs::jpeg::JpegEncoder::new_with_quality(
        std::fs::File::create(source.with_extension("guide.jpg"))?,
        96,
    )
    .encode_image(&frame)?;
    Ok(())
}

fn draw(frame: &mut RgbImage, c: &Value) {
    let value = |name: &str| c[name].as_f64().unwrap();
    let (sin, cos) = value("pitch").sin_cos();
    let height = frame.height() as f64;
    let half = value("carWidth") / 2.;
    for y in (height * 0.55) as u32..frame.height() {
        // Inverse ground projection at this row, in pixels per metre.
        let scale = (value("focal") * sin + (y as f64 - height / 2.) * cos) / value("cameraHeight");
        for side in [-half, half] {
            let x = value("principalX") + side * scale;
            for col in x.floor() as i32 - 2..=x.ceil() as i32 + 2 {
                let Some(pixel) = frame.get_pixel_mut_checked(col as u32, y) else {
                    continue;
                };
                let d = (col as f64 - x).abs();
                for (radius, alpha, color) in [(2., 0.61, [7, 33, 48]), (1., 0.86, [58, 249, 255])]
                {
                    let opacity = alpha * (radius + 0.5 - d).clamp(0., 1.);
                    for (channel, ink) in pixel.0.iter_mut().zip(color) {
                        *channel = ((1. - opacity) * f64::from(*channel) + opacity * f64::from(ink))
                            .round() as u8;
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn projected_edges_leave_center_and_upper_view_clear() {
        let mut im = RgbImage::new(640, 360);
        draw(
            &mut im,
            &serde_json::from_str(include_str!("../../sim/camera.json")).unwrap(),
        );
        for (y, dx) in [(216, 42), (252, 66), (324, 113)] {
            for x in [320 - dx, 320 + dx] {
                assert!(im.get_pixel(x, y)[2] > 180);
            }
            assert_eq!(im.get_pixel(320, y).0, [0; 3]);
        }
        assert!(im.rows().take(198).flatten().all(|p| p.0 == [0; 3]));
    }
}

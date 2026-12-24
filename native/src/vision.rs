use super::*;
extern "C" {
    fn init_ground(points: *const f32, w: f64, d: f64, near: f64, offset: f64) -> i32;
    fn project_xy(x: f64, y: f64, inverse: i32, out: *mut f64) -> f64;
    fn decode(jpg: *const u8, n: i32, dst: *mut u8) -> i32;
    fn track_ground_flow(
        prev: *const u8,
        cur: *const u8,
        pos: *mut f64,
        mode: *mut i32,
        backend: i32,
        hint: f64,
    ) -> i32;
    fn upright(jpg: *const u8, n: i32, dst: *mut u8, cap: i32) -> i32;
}
// The fixed tracker indexes a bottom-aligned 640x480 coordinate space.
// Only the public camera coordinates use the unpadded image height.
static TOP: std::sync::OnceLock<f64> = std::sync::OnceLock::new();
fn top() -> f64 {
    TOP.get().copied().unwrap_or(0.)
}

// Project a virtual calibration tile using only fixed camera intrinsics and mount.
#[cfg(not(target_arch = "arm"))]
pub fn init_room() {
    let c: Value = serde_json::from_str(include_str!("../../sim/camera.json")).unwrap();
    let f = |k: &str| c[k].as_f64().unwrap();
    let height = f("imageHeight");
    assert_eq!((f("imageWidth"), height), (640., 360.));
    TOP.set(480. - height).unwrap();
    let (s, cos) = f("pitch").sin_cos();
    let h = f("cameraHeight");
    let sample = |x: f64, y: f64| {
        let d = y - f("cameraAheadOfNose");
        let scale = f("focal") / (d * cos + h * s);
        [
            (f("principalX") + x * scale) as f32,
            (top() + height / 2. + (h * cos - d * s) * scale) as f32,
        ]
    };
    let pts = [
        sample(-0.25, 0.5),
        sample(0.25, 0.5),
        sample(0.25, 1.0),
        sample(-0.25, 1.0),
    ];
    assert_eq!(
        unsafe { init_ground(pts.as_ptr().cast(), 50., 50., 50., 0.) },
        0
    );
    let [x, y] = target([320., 276.]).unwrap();
    assert!(x.abs() < 0.01 && (y - 43.11).abs() < 0.05);
}

pub fn init() {
    let c: Value = serde_json::from_str(include_str!("../../point/tile-50cm.json")).unwrap();
    let pts: [[f32; 2]; 5] = serde_json::from_value(c["points"].clone()).unwrap();
    let f = |k: &str| c[k].as_f64().unwrap();
    assert_eq!(
        unsafe {
            init_ground(
                pts.as_ptr().cast(),
                f("width"),
                f("depth"),
                f("near"),
                f("offset"),
            )
        },
        0
    );
    let [x, y] = project(pts[4].map(f64::from), false).0;
    assert!((x - f("offset")).hypot(y - f("near") - f("depth") / 2.) < 1.);
}
fn project([x, y]: Pos, inverse: bool) -> (Pos, f64) {
    let mut p = [0.; 2];
    let z = unsafe { project_xy(x, y, inverse as i32, p.as_mut_ptr()) };
    (p, z)
}
pub fn pixel(p: Pos) -> Pos {
    let [x, y] = project(p, true).0;
    [x, y - top()]
}
pub fn target(p: Pos) -> Result<Pos, &'static str> {
    if !(0.0..640.).contains(&p[0]) || !(0.0..480. - top()).contains(&p[1]) {
        return Err("Select a floor point inside the image");
    }
    let (q, z) = project([p[0], p[1] + top()], false);
    if z * project([305., 411.], false).1 <= 0.
        || !(30.0..=100.).contains(&q[1])
        || q[0].hypot(q[1]) > 120.
    {
        return Err("Select ground inside the green zone, within 100 cm");
    }
    Ok(q)
}
pub fn guide() -> Value {
    let band = |w: f64| [[-w, 30.], [w, 30.], [w, 100.], [-w, 100.]].map(pixel);
    json!({"zone":band(80.),"straight":band(control::ALIGN_CM),"far":100})
}
pub fn image(jpg: &[u8]) -> Vec<u8> {
    let mut buf = vec![0; 320 * 240];
    let mut decoder = decode as unsafe extern "C" fn(*const u8, i32, *mut u8) -> i32;
    #[cfg(not(target_arch = "arm"))]
    if top() != 0. {
        extern "C" {
            fn decode_room(jpg: *const u8, n: i32, dst: *mut u8) -> i32;
        }
        decoder = decode_room;
    }
    assert_eq!(
        unsafe { decoder(jpg.as_ptr(), jpg.len() as i32, buf.as_mut_ptr()) },
        0
    );
    buf
}
pub fn rotate(jpg: &[u8]) -> Option<Vec<u8>> {
    let mut buf = vec![0; 2_000_000];
    let n = unsafe {
        upright(
            jpg.as_ptr(),
            jpg.len() as i32,
            buf.as_mut_ptr(),
            buf.len() as i32,
        )
    };
    if n <= 0 {
        return None;
    }
    buf.truncate(n as usize);
    Some(buf)
}
// Single vision worker owns the DMA. Main never passes arbitrary byte slices.
pub fn estimate(
    a: &Frame,
    b: &Frame,
    p: Pos,
    backend: i32,
    hint: f64,
) -> (Pos, i32, bool, [f64; 4]) {
    assert_eq!((a.gray.len(), b.gray.len()), (76800, 76800));
    let mut mode = 0;
    let mut out = [p[0], p[1], 0., 0., 0., 0.];
    let count = unsafe {
        track_ground_flow(
            a.gray.as_ptr(),
            b.gray.as_ptr(),
            out.as_mut_ptr(),
            &mut mode,
            backend,
            hint,
        )
    };
    (
        [out[0], out[1]],
        count,
        mode == 1,
        [out[2], out[3], out[4], out[5]],
    )
}
#[cfg(target_arch = "arm")]
pub fn camera() -> impl FnMut() -> Frame {
    extern "C" {
        fn start_mode(m: i32) -> i32;
        fn grab(raw: *mut *const u8, stamp: *mut i64, seq: *mut u32) -> i32;
        fn payload() -> u32;
    }
    assert_eq!(unsafe { start_mode(1) }, 0);
    || unsafe {
        let (mut raw, mut stamp, mut seq) = (std::ptr::null(), 0, 0);
        assert_eq!(grab(&mut raw, &mut stamp, &mut seq), 0);
        let jpg = std::slice::from_raw_parts(raw, payload() as usize).to_vec();
        Frame {
            seq,
            ts: stamp as f64 / 1e6,
            gray: image(&jpg),
            jpg,
        }
    }
}

#[cfg(test)]
#[test]
fn tile_landmark_and_centerline() {
    init();
    // Independent floor stain from overhead photo, outside the fitted seams.
    let [x, y] = target([499., 319.]).unwrap();
    assert!((x - 27.8).hypot(y - 71.3) < 2.);
    let [u, v] = pixel([0., 50.]);
    assert!((u - 288.).abs() < 2. && (v - 372.).abs() < 1.);
    assert!(target([305., 280.]).is_err());
}

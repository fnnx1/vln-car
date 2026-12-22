//! ZLink bus order 006..009. HUST PKE lab5_1_poll, user/user_lib.c car_control().
//! 006/008 left, 007/009 right. Yaw sign still needs a chassis test.
use std::io::Write;
pub type Wheels = [i16; 4];
pub const STOP: Wheels = [0; 4];
const LIMIT: i16 = 1000;
const JOG: i16 = 150;

// Positive bus values drive the two sides in opposite physical directions.
// This mixes forward and candidate clockwise yaw only. No strafe mapping.
pub fn drive(forward: i16, clockwise: i16) -> Wheels {
    let left = clockwise.saturating_add(forward);
    let right = clockwise.saturating_sub(forward);
    [left, right, left, right]
}

fn jog(forward: i8, clockwise: i8) -> Wheels {
    let (x, y) = (i32::from(forward), i32::from(clockwise));
    let scale = (x.abs() + y.abs()).max(1);
    drive(forward.into(), clockwise.into()).map(|v| (i32::from(v) * i32::from(JOG) / scale) as i16)
}

pub fn key(k: u8) -> Wheels {
    match k {
        b'w' | b'1' => drive(LIMIT, 0),
        b's' | b'2' => drive(-LIMIT, 0),
        b'a' | b'3' => drive(0, -LIMIT),
        b'd' | b'4' => drive(0, LIMIT),
        b'q' => jog(1, -1),
        b'e' => jog(1, 1),
        b'z' => jog(-1, -1),
        b'c' => jog(-1, 1),
        b'6'..=b'9' => {
            let mut w = STOP;
            w[(k - b'6') as usize] = JOG;
            w
        }
        _ => STOP,
    }
}

pub fn frame(w: Wheels) -> [u8; 60] {
    let mut buf = [0; 60];
    for (id, (out, v)) in buf.as_chunks_mut::<15>().0.iter_mut().zip(w).enumerate() {
        write!(
            &mut &mut out[..],
            "#{:03}P{:04}T0000!",
            id + 6,
            1500 + v.clamp(-LIMIT, LIMIT)
        )
        .unwrap();
    }
    buf
}

#[test]
fn protocol() {
    assert_eq!(
        &frame(key(b'w')),
        b"#006P2500T0000!#007P0500T0000!#008P2500T0000!#009P0500T0000!"
    );
    assert_eq!(key(b'a'), [-1000; 4]);
    assert_eq!(key(b'e'), [150, 0, 150, 0]);
    assert_eq!(key(b'9'), [0, 0, 0, 150]);
    assert_eq!(key(b' '), STOP);
    assert_eq!(jog(-128, 127), [0, 150, 0, 150]);
}

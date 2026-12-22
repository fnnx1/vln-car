// Exercise the actual binary on a new pseudoterminal, never a real device.
use std::{
    fs::File,
    io::{Read, Write},
    os::fd::FromRawFd,
    process::{Command, Stdio},
    thread::sleep,
    time::{Duration, Instant},
};
fn trial(key: u8, end: u8) {
    let (mut m, mut s) = (0, 0);
    assert_eq!(
        unsafe {
            libc::openpty(
                &mut m,
                &mut s,
                std::ptr::null_mut(),
                std::ptr::null(),
                std::ptr::null(),
            )
        },
        0
    );
    let mut rx = unsafe { File::from_raw_fd(m) };
    let _slave = unsafe { File::from_raw_fd(s) };
    let path = std::fs::read_link(format!("/proc/self/fd/{s}")).unwrap();
    assert!(path.starts_with("/dev/pts"));
    let mut child = Command::new(env!("CARGO_BIN_EXE_vln-car"))
        .arg("--floor-guarded")
        .arg(path)
        .stdin(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut tx = child.stdin.take().unwrap();
    let mut frame = [0u8; 60];
    let mut prev = 0i16;
    let mut at_max = 0;
    let mut before_stop = Instant::now();
    let mut ending = false;
    let mut stops = 0;
    let cap = if key == b'w' { 48 } else { 32 };
    tx.write_all(&[key]).unwrap();
    for _ in 0..80 {
        let mut p = libc::pollfd {
            fd: m,
            events: libc::POLLIN,
            revents: 0,
        };
        assert_eq!(unsafe { libc::poll(&mut p, 1, 1000) }, 1);
        rx.read_exact(&mut frame).unwrap();
        let mut w = [0i16; 4];
        for (i, f) in frame.as_chunks::<15>().0.iter().enumerate() {
            assert_eq!(&f[..5], format!("#{:03}P", i + 6).as_bytes());
            assert_eq!(&f[9..], b"T0000!");
            w[i] = std::str::from_utf8(&f[5..9])
                .unwrap()
                .parse::<i16>()
                .unwrap()
                - 1500;
        }
        if w == [0; 4] {
            if stops == 0 {
                assert!(ending);
                let dt = before_stop.elapsed();
                if end == b't' {
                    assert!(dt >= Duration::from_millis(190) && dt < Duration::from_millis(350))
                } else {
                    assert!(dt < Duration::from_millis(100))
                }
            }
            stops += 1;
            if stops == 3 {
                break;
            }
            continue;
        }
        assert_eq!(stops, 0);
        let v = w[0].abs();
        assert!(v <= cap && (v - prev).abs() <= 2);
        assert_eq!(
            w,
            match key {
                b'l' => [-v; 4],
                b'r' => [v; 4],
                _ => [v, -v, v, -v],
            }
        );
        prev = v;
        if ending {
            continue;
        }
        if v == cap {
            at_max += 1;
        }
        if at_max >= 2 && (key != b'w' || v == 38) {
            ending = true;
            before_stop = Instant::now();
            match end {
                b't' => tx.write_all(&[key]).unwrap(),
                b'x' => tx.write_all(b"l").unwrap(),
                _ => {
                    drop(tx);
                    break;
                }
            }
        } else {
            tx.write_all(&[if at_max >= 2 { b'W' } else { key }])
                .unwrap()
        }
    }
    assert!(ending);
    if end == b'c' {
        for _ in 0..3 {
            rx.read_exact(&mut frame).unwrap();
            assert_eq!(frame, vln_car::frame(vln_car::STOP));
        }
        assert!(before_stop.elapsed() < Duration::from_millis(150));
    } else {
        assert_eq!(stops, 3)
    }
    sleep(Duration::from_millis(55));
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success());
    assert!(String::from_utf8(out.stderr).unwrap().contains(match end {
        b't' => "timeout",
        b'x' => "direction change",
        _ => "pipe",
    }));
}
#[test]
fn full_ramps_and_stops() {
    trial(b'l', b't');
    trial(b'r', b'x');
    trial(b'w', b'c');
}

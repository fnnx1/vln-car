mod guarded;
mod smooth;
use std::{
    fs::{File, OpenOptions},
    io::{self, Write},
    os::unix::{fs::OpenOptionsExt, io::AsRawFd},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
use vln_car::{frame, key, Wheels, STOP};

static QUIT: AtomicBool = AtomicBool::new(false);
extern "C" fn quit(_: libc::c_int) {
    QUIT.store(true, Ordering::Relaxed);
}
fn check(r: i32) -> io::Result<()> {
    if r < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

struct Terminal(i32, libc::termios);
impl Terminal {
    fn raw(fd: i32, serial: bool) -> io::Result<Self> {
        // Both descriptors stay open until their settings have been restored.
        unsafe {
            let mut t = std::mem::zeroed();
            check(libc::tcgetattr(fd, &mut t))?;
            let old = t;
            libc::cfmakeraw(&mut t);
            if serial {
                t.c_cflag &= !(libc::CSTOPB | libc::CRTSCTS);
                t.c_cflag |= libc::CLOCAL | libc::CREAD;
                check(libc::cfsetspeed(&mut t, libc::B115200))?;
            }
            check(libc::tcsetattr(fd, libc::TCSANOW, &t))?;
            Ok(Self(fd, old))
        }
    }
}
impl Drop for Terminal {
    fn drop(&mut self) {
        unsafe {
            libc::tcsetattr(self.0, libc::TCSANOW, &self.1);
        }
    }
}

struct Bus {
    port: Option<(Terminal, File)>,
    stop_needed: bool,
}
impl Bus {
    fn open(path: &str) -> io::Result<Self> {
        let f = OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(libc::O_NOCTTY | libc::O_NONBLOCK)
            .open(path)?;
        let fd = f.as_raw_fd();
        unsafe {
            check(libc::flock(fd, libc::LOCK_EX | libc::LOCK_NB))?;
        }
        Ok(Self {
            port: Some((Terminal::raw(fd, true)?, f)),
            stop_needed: false,
        })
    }
    fn send(&mut self, w: Wheels) -> io::Result<()> {
        if w == STOP && !self.stop_needed {
            return Ok(());
        }
        let bytes = frame(w);
        self.stop_needed = true;
        if let Some((_, f)) = &mut self.port {
            f.write_all(&bytes)?;
        } else {
            writeln!(io::stdout(), "{}\r", std::str::from_utf8(&bytes).unwrap())?;
        }
        self.stop_needed = w != STOP;
        Ok(())
    }
}
impl Drop for Bus {
    fn drop(&mut self) {
        if self.port.is_some() {
            if self.stop_needed {
                let _ = self.send(STOP);
            }
            std::thread::sleep(Duration::from_millis(12));
        }
    }
}
fn main() -> io::Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let smooth = matches!(args.as_slice(),[flag,_] if flag=="--smooth");
    if let [flag, path] = args.as_slice() {
        if flag == "--floor-guarded" {
            return guarded::run(path);
        }
    }
    let pulse = match args.as_slice() {
        [flag, _, action] if flag == "--point" => match action.as_str() {
            "w" => Some(vln_car::drive(150, 0)),
            _ => return Err(io::Error::other("invalid point motion")),
        },
        _ => None,
    };
    let path = match args.as_slice() {
        [_, path, _] if pulse.is_some() => Some(path),
        [] => None,
        [flag, path] if flag == "--port" || smooth => Some(path),
        _ => return Err(io::Error::other("usage: vln-car [--port /dev/ttyUSB0]")),
    };
    if pulse.is_none() && !smooth {
        eprintln!(
            "{} | SPACE arm/stop | PKE FULL 500ms WSAD/1234 | 0 stop | QE ZC 6-9 jog | X exit",
            if path.is_some() { "LIVE" } else { "PREVIEW" }
        );
    }
    unsafe {
        for sig in [
            libc::SIGINT,
            libc::SIGTERM,
            libc::SIGHUP,
            libc::SIGQUIT,
            libc::SIGTSTP,
        ] {
            if libc::signal(sig, quit as *const () as libc::sighandler_t) == libc::SIG_ERR {
                return Err(io::Error::last_os_error());
            }
        }
    }
    if smooth {
        return smooth::run(path.unwrap());
    }
    if let Some(w) = pulse {
        let mut bus = Bus::open(path.unwrap())?;
        if !QUIT.load(Ordering::Relaxed) {
            bus.send(w)?;
            for _ in 0..18 {
                if QUIT.load(Ordering::Relaxed) {
                    break;
                }
                std::thread::sleep(Duration::from_millis(5));
            }
            bus.send(STOP)?;
        }
        return Ok(());
    }
    let _keyboard = if unsafe { libc::isatty(0) } == 1 {
        Some(Terminal::raw(0, false)?)
    } else {
        None
    };
    let mut bus = match path {
        Some(p) => Bus::open(p)?,
        None => Bus {
            port: None,
            stop_needed: false,
        },
    };
    let mut armed = false;
    let mut until = None;
    let mut p = libc::pollfd {
        fd: 0,
        events: libc::POLLIN,
        revents: 0,
    };
    while !QUIT.load(Ordering::Relaxed) {
        if let Some((_, action, ms)) = until.filter(|(t, _, _)| Instant::now() >= *t) {
            bus.send(STOP)?;
            until = None;
            eprintln!("TX {} {ms} ms -> STOP | SPACE to arm again\r", action);
        }
        let n = unsafe { libc::poll(&mut p, 1, 10) };
        if n < 0 && QUIT.load(Ordering::Relaxed) {
            break;
        }
        check(n)?;
        if n == 0 {
            continue;
        }
        if p.revents != libc::POLLIN {
            break;
        }
        let mut buf = [0; 128];
        let n = unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) };
        if n <= 0 {
            break;
        }
        let n = n as usize;
        if buf[..n].iter().any(|k| matches!(k, 3 | 4 | b'x')) {
            break;
        }
        // Reject bursts, escape sequences and repeated keys. One pulse per space.
        let k = if n == 1 { buf[0] } else { 0 };
        let w = key(k);
        if w == STOP {
            bus.send(STOP)?;
            armed = k == b' ' && until.is_none();
            until = None;
            eprintln!(
                "{}\r",
                if armed {
                    "ARMED - press one key"
                } else {
                    "DISARMED - tap SPACE separately"
                }
            );
        } else if armed && !QUIT.load(Ordering::Relaxed) {
            armed = false;
            let ms = if b"wsad1234".contains(&k) { 500 } else { 250 };
            until = Some((
                Instant::now() + Duration::from_millis(ms),
                char::from(k),
                ms,
            ));
            bus.send(w)?;
        } else if until.is_none() {
            eprintln!("Ignored | tap SPACE first\r");
        }
    }
    bus.send(STOP)
}

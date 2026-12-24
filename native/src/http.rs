use super::*;
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    io::Read,
    net::{TcpListener, TcpStream},
};
fn reply(mut s: TcpStream, code: u16, kind: &str, data: &[u8]) -> io::Result<()> {
    write!(s,"HTTP/1.1 {code} Response\r\nContent-Type: {kind}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nX-Frame-Options: DENY\r\nConnection: close\r\n\r\n",data.len())?;
    s.write_all(data)
}
fn handle(mut s: TcpStream, shared: Shared, key: &str) -> io::Result<()> {
    s.set_read_timeout(Some(Duration::from_secs(2)))?;
    s.set_write_timeout(Some(Duration::from_secs(5)))?;
    let mut buf = [0; 8192];
    let mut n = 0;
    let mut headers = [httparse::EMPTY_HEADER; 64];
    let end = loop {
        let len = s.read(&mut buf[n..])?;
        if len == 0 {
            return Ok(());
        }
        n += len;
        if let Some(i) = buf[..n].windows(4).position(|w| w == b"\r\n\r\n") {
            break i + 4;
        }
    };
    let mut req = httparse::Request::new(&mut headers);
    if !matches!(req.parse(&buf[..end]), Ok(httparse::Status::Complete(_))) {
        return Ok(());
    }
    let header = |k: &str| {
        req.headers
            .iter()
            .find(|h| h.name.eq_ignore_ascii_case(k))
            .map(|h| h.value)
    };
    let path = req.path.unwrap_or("");
    let method = req.method.unwrap_or("");
    if header("host") != Some(b"127.0.0.1:8765")
        || ((method == "POST" || path == "/views.zip") && header("x-key") != Some(key.as_bytes()))
    {
        return reply(s, 403, "text/plain", b"Forbidden");
    }
    let json = match (method, path) {
        ("GET", "/") => {
            return reply(
                s,
                200,
                "text/html; charset=utf-8",
                include_str!("../../point/index.html")
                    .replace("__TOKEN__", key)
                    .as_bytes(),
            )
        }
        ("GET", "/tick") => {
            let st = shared.lock().unwrap();
            json!({"id":st.id,"tick":st.history.back().map(|f|f.seq)})
        }
        ("GET", "/frame" | "/agent-state") => {
            let st = shared.lock().unwrap();
            let Some(f) = st.history.back().cloned() else {
                drop(st);
                return reply(s, 503, "text/plain", b"Waiting");
            };
            let mut data = json!({"turn":st.turn.map(char::from),"views":st.shots.len(),"fixed":true,"seq":f.seq,"age":((now()-f.ts)*1000.).round(),"live":true,"ready":true,"msg":st.msg,"id":st.id,"guide":vision::guide(),"poly":[[110,475],[510,475],[470,345],[140,345]],"xy":st.goal,"dot":st.goal.map(vision::pixel),"mode":if st.wide{"expanded"}else{"local"},"valid":st.valid,"steps":st.steps});
            data["active"] = json!(st.motor.is_some() || st.lease > 0.);
            data["cancel_epoch"] = json!(st.cancel_epoch);
            data["ground_flow"] = st
                .flow
                .as_ref()
                .map(flow::Flow::summary)
                .unwrap_or(Value::Null);
            drop(st);
            if path == "/frame" {
                data["calibration"] = agent_calibration().clone();
                data["jpg"] = Value::String(STANDARD.encode(&f.jpg));
            }
            data
        }
        ("POST", "/") => {
            let Some(len) = header("content-length")
                .and_then(|h| std::str::from_utf8(h).ok())
                .and_then(|v| v.parse::<usize>().ok())
                .filter(|v| (1..4096).contains(v))
            else {
                return reply(s, 400, "text/plain", b"Length");
            };
            let mut body = buf[end..n].to_vec();
            if body.len() > len {
                return Ok(());
            }
            let off = body.len();
            body.resize(len, 0);
            s.read_exact(&mut body[off..])?;
            let result = serde_json::from_slice::<Value>(&body)
                .map_err(|_| "Invalid request")
                .and_then(|v| shared.lock().unwrap().command(&v));
            match result {
                Ok(()) => json!({}),
                Err(e) => json!({"error":e}),
            }
        }
        ("GET", "/views.zip") => {
            let st = shared.lock().unwrap();
            let shots = if st.lease == 0. && st.motor.is_none() {
                st.shots.clone()
            } else {
                vec![]
            };
            drop(st);
            if shots.is_empty() {
                return reply(s, 409, "text/plain", b"No views");
            }
            let Some(bytes) = survey::archive(&shots) else {
                return reply(s, 500, "text/plain", b"JPEG");
            };
            return reply(s, 200, "application/zip", &bytes);
        }
        _ => return reply(s, 404, "text/plain", b"Not found"),
    };
    reply(s, 200, "application/json", &serde_json::to_vec(&json)?)
}
pub fn serve(shared: Shared) {
    let mut bytes = [0; 16];
    std::fs::File::open("/dev/urandom")
        .unwrap()
        .read_exact(&mut bytes)
        .unwrap();
    let key = format!("{:032x}", u128::from_le_bytes(bytes));
    let server = TcpListener::bind(if cfg!(target_arch = "arm") {
        "127.0.0.1:8765"
    } else {
        "127.0.0.1:0"
    })
    .unwrap();
    println!("LISTEN {}", server.local_addr().unwrap());
    thread::spawn(move || {
        for stream in server.incoming().flatten() {
            let (state, key) = (shared.clone(), key.clone());
            thread::spawn(move || {
                let _ = handle(stream, state, &key);
            });
        }
    });
}

// The agent and tracker must use the same loaded ground transform.
fn agent_calibration() -> &'static Value {
    static CAL: std::sync::OnceLock<Value> = std::sync::OnceLock::new();
    CAL.get_or_init(|| {
        let rows: Vec<_> = (1..100)
            .filter(|&y| {
                [160., 320., 480.]
                    .iter()
                    .all(|&x| vision::target([x, y as f64 * 4.8]).is_ok())
            })
            .collect();
        let samples = [30., 40., 50., 60., 70., 80., 90., 100.].map(|d| {
            let points = [-11., 0., 11.].map(|x| {
                let [u, v] = vision::pixel([x, d]);
                [(u / 0.64).round() / 10., (v / 0.48).round() / 10.]
            });
            json!([d, points])
        });
        json!({"band":[rows.first(),rows.last()],"samples":samples})
    })
}

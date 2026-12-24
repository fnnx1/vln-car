use super::*;
use std::{
    io::{Read, Write},
    net::TcpStream,
};
fn http(path: &str, post: Option<(&str, &V)>) -> Result<String> {
    let mut sock =
        TcpStream::connect_timeout(&"127.0.0.1:8765".parse()?, Duration::from_millis(300))?;
    sock.set_read_timeout(Some(Duration::from_millis(350)))?;
    sock.set_write_timeout(Some(Duration::from_millis(300)))?;
    let host = "Host: 127.0.0.1:8765\r\nConnection: close\r\n";
    if let Some((key, cmd)) = post {
        let body = cmd.to_string();
        write!(
            sock,
            "POST / HTTP/1.1\r\n{host}X-Key: {key}\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        )?;
    } else {
        write!(sock, "GET {path} HTTP/1.1\r\n{host}\r\n")?
    }
    let mut reply = String::new();
    sock.take(2_000_000).read_to_string(&mut reply)?;
    ensure!(reply.starts_with("HTTP/1.1 200 "), "Floor not ready");
    Ok(reply
        .split_once("\r\n\r\n")
        .ok_or(anyhow::anyhow!("Malformed response"))?
        .1
        .into())
}
pub fn run(preview: bool) -> Result<()> {
    let task = std::env::args()
        .nth(2)
        .ok_or(anyhow::anyhow!("Supply a task"))?;
    let key = std::env::var("DEEPSEEK_API_KEY")?;
    std::env::remove_var("DEEPSEEK_API_KEY");
    let mut token = String::new();
    if !preview {
        let html = http("/", None)?;
        token = html
            .split_once("'X-Key':'")
            .and_then(|(_, s)| s.split_once('\''))
            .map(|(k, _)| k.to_owned())
            .ok_or(anyhow::anyhow!("Missing floor session"))?;
        ensure!(
            token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()),
            "Invalid floor session"
        );
    }
    let frame = || -> Result<V> {
        let s: V = serde_json::from_str(&http("/frame", None)?)?;
        ensure!(
            s["cancel_epoch"].is_u64() && s["age"].is_number() && s["calibration"].is_object(),
            "Updated native floor required"
        );
        Ok(s)
    };
    let mut s = frame()?;
    s["task"] = json!(task);
    let mut mission = Mission::new(&s, key, preview)?;
    loop {
        let state = mission.step(&s);
        let mut cmd = state["cmd"].clone();
        if !cmd.is_null() {
            ensure!(!preview, "Preview cannot command motion");
            cmd["agent_epoch"] = mission.epoch.clone();
            let ack: V = serde_json::from_str(&http("/", Some((&token, &cmd)))?)?;
            ensure!(ack.get("error").is_none(), "Command rejected");
        }
        if state["phase"] == "Finished" {
            break;
        }
        thread::sleep(Duration::from_millis(
            if matches!(mission.phase, Phase::Deciding(..)) {
                180
            } else {
                55
            },
        ));
        // Avoid encoding camera frames during motor heartbeats and cloud waits.
        let need_image = match &mission.phase {
            Phase::Ready => true,
            Phase::Deciding(_, job) => job.is_finished(),
            _ => false,
        };
        s = if need_image {
            frame()?
        } else {
            serde_json::from_str(&http("/agent-state", None)?)?
        };
    }
    Ok(())
}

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
    let args: Vec<_> = std::env::args().skip(3).collect();
    ensure!(
        args.iter().all(|a| matches!(
            a.as_str(),
            "--expert" | "--scan-first" | "--scan-only" | "--plan-only" | "--require-travel"
        )),
        "Unknown option"
    );
    let flag = |name: &str| args.iter().any(|a| a == name);
    let scan_only = flag("--scan-only");
    let plan_only = flag("--plan-only");
    ensure!(
        !scan_only || !(plan_only || flag("--expert")),
        "Scan only is offline"
    );
    let expert = if flag("--expert") || plan_only {
        Some(std::env::var(
            if std::env::var_os("VLN_PROXY_URL").is_some() {
                "VLN_PROXY_TOKEN"
            } else {
                "LUCIFERAI_API_KEY"
            },
        )?)
    } else {
        None
    };
    std::env::remove_var("LUCIFERAI_API_KEY");
    let executor = std::env::var("VLN_EXECUTOR").unwrap_or_else(|_| "deepseek".into());
    let key = if plan_only || scan_only {
        String::new()
    } else if std::env::var_os("VLN_PROXY_URL").is_some() {
        std::env::var("VLN_PROXY_TOKEN")?
    } else {
        std::env::var(if executor == "official" {
            if std::env::var_os("VLN_DA3").is_some() {
                "VLN_DA3_TOKEN"
            } else {
                "DEEPSEEK_API_KEY"
            }
        } else {
            "INFERMESH_API_KEY"
        })?
    };
    let optics = std::env::var("VLN_SCAN_HFOV_DEG")
        .ok()
        .map(|v| Optics::measured(v.parse()?))
        .transpose()?;
    std::env::remove_var("VLN_DA3_TOKEN");
    std::env::remove_var("INFERMESH_API_KEY");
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
    s["executor"] = json!(executor);
    s["scanFormat"] = json!(std::env::var("VLN_SCAN_FORMAT").unwrap_or_else(|_| "auto".into()));
    s["requireTravel"] = json!(flag("--require-travel"));
    s["scanFirst"] = json!(flag("--scan-first"));
    s["mode"] = json!(if scan_only {
        "scan"
    } else if plan_only {
        "plan"
    } else {
        "navigate"
    });
    let mut mission = Mission::new(&s, key, expert, preview, optics)?;
    let mut owned = None;
    let mut drive = || -> Result<()> {
        loop {
            let state = mission.step(&s);
            let mut cmd = state["cmd"].clone();
            if !cmd.is_null() {
                ensure!(!preview, "Preview cannot command motion");
                cmd["agent_epoch"] = mission.epoch.clone();
                let ack: V = serde_json::from_str(&http("/", Some((&token, &cmd)))?)?;
                ensure!(ack.get("error").is_none(), "Command rejected");
                if matches!(cmd["op"].as_str(), Some("turn" | "target")) {
                    owned = cmd["id"].as_u64().map(|id| id + 1);
                }
                if cmd["op"] == "stop" {
                    owned = None;
                }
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
            // Scans need camera evidence on each new frame. Ordinary holds do not.
            let need_image = match &mission.phase {
                Phase::Ready | Phase::Scanning(..) | Phase::VerifyScan(..) => true,
                Phase::Deciding(_, job) => job.is_finished(),
                _ => false,
            };
            s = if need_image {
                frame()?
            } else {
                serde_json::from_str(&http("/agent-state", None)?)?
            };
            if idle(&s) {
                owned = None;
            }
        }
        Ok(())
    };
    let result = drive();
    if let Some(id) = owned {
        // Floor still checks both id and epoch. Its own lease is the fallback
        // if a failed transport cannot deliver this final stop.
        let stop = json!({"op":"stop","id":id,"agent_epoch":mission.epoch});
        let _ = http("/", Some((&token, &stop)));
    }
    result
}

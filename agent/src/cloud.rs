use anyhow::{ensure, Result};
use base64::{engine::general_purpose::STANDARD, Engine};
use serde_json::{json, Value as V};
use std::{
    fs,
    io::{BufWriter, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    time::Instant,
};

pub enum Part {
    Text(V),
    Photo(PathBuf),
}
pub struct Turn(pub Vec<Part>, pub Option<V>);
pub struct Cloud {
    pub folder: PathBuf,
    pub key: String,
    pub calls: Vec<V>,
}
fn messages(w: &mut impl Write, sys: &str, turns: &[Turn], review: bool) -> Result<usize> {
    let mut images = 0;
    write!(w, "{}", json!({"role":"system","content":sys}))?;
    for Turn(parts, reply) in turns {
        write!(w, ",{{\"role\":\"user\",\"content\":[")?;
        for (j, p) in parts.iter().enumerate() {
            if j > 0 {
                write!(w, ",")?
            }
            match p {
                Part::Text(v) => write!(w, "{}", json!({"type":"text","text":v.to_string()}))?,
                Part::Photo(path) => {
                    images += 1;
                    write!(w,"{{\"type\":\"image_url\",\"image_url\":{{\"url\":\"data:image/jpeg;base64,{}\"}}}}",STANDARD.encode(fs::read(path)?))?
                }
            }
        }
        if !review {
            write!(
                w,
                ",{}",
                json!({"type":"text","text":include_str!("../recall.txt").trim()})
            )?
        }
        write!(w, "]}}")?;
        if let Some(r) = reply {
            write!(
                w,
                ",{}",
                json!({"role":"assistant","content":r.to_string()})
            )?
        }
    }
    Ok(images)
}
pub fn append(dir: &Path, v: V) -> Result<()> {
    writeln!(
        fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(dir.join("history.jsonl"))?,
        "{v}"
    )?;
    Ok(())
}
impl Cloud {
    pub fn call(
        &mut self,
        sys: &str,
        turns: &[Turn],
        deep: bool,
        review: bool,
    ) -> Result<Option<String>> {
        let start = Instant::now();
        let path = self.folder.join("request.tmp");
        let mut w = BufWriter::new(fs::File::create(&path)?);
        let mut body = json!({"model":"deepseek-flash","response_format":{"type":"json_object"},"max_tokens":if deep{4096}else{2048},"thinking":{"type":if deep{"enabled"}else{"disabled"}}});
        if deep {
            body["reasoning_effort"] = json!("low")
        }
        write!(
            w,
            "{},\"messages\":[",
            body.to_string().strip_suffix('}').unwrap()
        )?;
        let images = messages(&mut w, sys, turns, review)?;
        write!(w, "]}}")?;
        w.flush()?;
        drop(w);
        ensure!(
            !self.key.is_empty()
                && self
                    .key
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b)),
            "Invalid key format"
        );
        let mut proc = Command::new("curl")
            .args([
                "-q",
                "-fsS",
                "--max-time",
                if deep { "90" } else { "40" },
                "-H",
                "@-",
                "-H",
                "Content-Type: application/json",
                "-X",
                "POST",
                "-T",
            ])
            .arg(&path)
            .arg("https://api.deepseek.com/chat/completions")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        writeln!(
            proc.stdin.take().unwrap(),
            "Authorization: Bearer {}",
            self.key
        )?;
        let out = proc.wait_with_output()?;
        fs::remove_file(path)?;
        let timeout = out.status.code() == Some(28);
        let v: V = serde_json::from_slice(&out.stdout).unwrap_or_default();
        let choice = &v["choices"][0];
        let call = json!({"images":images,"elapsed_ms":start.elapsed().as_millis(),"usage":v["usage"],"thinking":deep,"independent":review,"timeout":timeout,"finish_reason":choice["finish_reason"]});
        append(&self.folder, call.clone())?;
        self.calls.push(call);
        let mut totals = json!({"calls":self.calls.len()});
        for k in [
            "prompt_tokens",
            "completion_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
            "total_tokens",
        ] {
            totals[k] = json!(self
                .calls
                .iter()
                .map(|c| c["usage"][k].as_u64())
                .sum::<Option<u64>>());
        }
        let hit = totals["prompt_cache_hit_tokens"].as_u64();
        totals["cache_hit_percent"] = json!(hit
            .zip(totals["prompt_cache_miss_tokens"].as_u64())
            .filter(|(a, b)| a + b > 0)
            .map(|(a, b)| 100. * a as f64 / (a + b) as f64));
        fs::write(self.folder.join("usage.json"), totals.to_string())?;
        if timeout {
            return Ok(None);
        }
        ensure!(
            out.status.success() && choice.is_object(),
            "Cloud request failed"
        );
        Ok(Some(
            choice["message"]["content"]
                .as_str()
                .unwrap_or("")
                .to_owned(),
        ))
    }
}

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

#[derive(Clone)]
pub enum Part {
    Text(V),
    Photo(PathBuf),
    Guided(PathBuf),
    Vehicle(&'static [u8]),
}
pub struct Turn(pub Vec<Part>, pub Option<V>);
#[derive(Clone, Copy)]
pub enum Executor {
    Official,
    DeepSeek,
    Qwen,
}
impl Executor {
    pub fn parse(name: &str) -> Result<Self> {
        match name {
            "official" => Ok(Self::Official),
            "deepseek" => Ok(Self::DeepSeek),
            "qwen" => Ok(Self::Qwen),
            _ => anyhow::bail!("Expected executor official, deepseek or qwen"),
        }
    }
    pub fn model(self) -> &'static str {
        match self {
            Self::Official => "deepseek-flash",
            Self::DeepSeek => "DeepSeek/DeepSeek-V4.1-Flash",
            Self::Qwen => "Qwen/Qwen4-35B-A3B",
        }
    }
    fn request(self, deep: bool) -> V {
        let mut body = json!({"model":self.model(),"response_format":{"type":"json_object"},
            "stream":false});
        match self {
            Self::Official | Self::DeepSeek => {
                body["thinking"] = json!({"type":"enabled"});
                if matches!(self, Self::DeepSeek) {
                    body["chat_template_kwargs"] = json!({"enable_thinking":true});
                }
                body["reasoning_effort"] = json!("high");
                body["max_tokens"] = json!(32768);
            }
            Self::Qwen => {
                body["max_tokens"] = json!(if deep { 4096 } else { 2048 });
                body["chat_template_kwargs"] = json!({"enable_thinking":deep});
            }
        }
        body
    }
}
pub fn valid_key(key: &str) -> bool {
    !key.is_empty()
}

pub struct Cloud {
    pub simulated: bool,
    pub folder: PathBuf,
    pub key: String,
    pub executor: Executor,
    pub calls: Vec<V>,
    pub log: std::sync::mpsc::Sender<String>,
}
fn messages(w: &mut impl Write, sys: &str, turns: &[Turn], omit_recall: bool) -> Result<usize> {
    let mut images = 0;
    write!(w, "{}", json!({"role":"system","content":sys}))?;
    // Keep a guide through same-view corrections and analysis, then revert
    // that frame to its original photo as soon as a newer view arrives.
    let guided_turn = if omit_recall {
        None
    } else {
        turns
            .iter()
            .rposition(|turn| turn.0.iter().any(|p| matches!(p, Part::Guided(_))))
    };
    for (index, Turn(parts, reply)) in turns.iter().enumerate() {
        write!(w, ",{{\"role\":\"user\",\"content\":[")?;
        for (j, p) in parts.iter().enumerate() {
            if j > 0 {
                write!(w, ",")?;
            }
            let (mime, data) = match p {
                Part::Text(v) => {
                    write!(w, "{}", json!({"type":"text","text":v.to_string()}))?;
                    continue;
                }
                Part::Vehicle(data) => ("png", STANDARD.encode(data)),
                Part::Guided(path) if guided_turn == Some(index) => (
                    "jpeg",
                    STANDARD.encode(fs::read(path.with_extension("guide.jpg"))?),
                ),
                Part::Guided(path) | Part::Photo(path) => {
                    ("jpeg", STANDARD.encode(fs::read(path)?))
                }
            };
            images += 1;
            write!(w,"{{\"type\":\"image_url\",\"image_url\":{{\"url\":\"data:image/{mime};base64,{data}\"}}}}")?;
        }
        if !omit_recall {
            let recall = include_str!("../recall.txt").trim();
            let prompt = if guided_turn.is_some() && index + 1 == turns.len() {
                format!("{}\n\n{recall}", include_str!("../width_guides.txt").trim())
            } else {
                recall.to_owned()
            };
            write!(w, ",{}", json!({"type":"text","text":prompt}))?;
        }
        write!(w, "]}}")?;
        if let Some(r) = reply {
            write!(
                w,
                ",{}",
                json!({"role":"assistant","content":r.to_string()})
            )?;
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
fn transient(code: Option<i32>, http: u16, malformed: bool) -> bool {
    if http >= 400 {
        return matches!(http, 408 | 429 | 500 | 502 | 503 | 504);
    }
    matches!(code, Some(5 | 6 | 7 | 16 | 18 | 28 | 52 | 55 | 56 | 92))
        || (code == Some(0) && malformed)
}

impl Cloud {
    pub fn call(
        &mut self,
        sys: &str,
        turns: &[Turn],
        deep: bool,
        review: bool,
    ) -> Result<Option<String>> {
        self.request(sys, turns, deep, review, None)
    }
    pub fn expert(&mut self, turns: &[Turn], key: String) -> Result<String> {
        self.request(
            include_str!("../expert.txt").trim(),
            turns,
            false,
            false,
            Some(key),
        )?
        .ok_or_else(|| anyhow::anyhow!("Expert timed out"))
    }
    fn write_usage(&self) -> Result<()> {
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
        for c in &self.calls {
            let name = c["model"].as_str().unwrap();
            let row = &mut totals["models"][name];
            row["calls"] = json!(row["calls"].as_u64().unwrap_or(0) + 1);
            row["elapsed_ms"] = json!(
                row["elapsed_ms"].as_u64().unwrap_or(0) + c["elapsed_ms"].as_u64().unwrap_or(0)
            );
            if let Some(tokens) = c["usage"]["total_tokens"].as_u64() {
                row["total_tokens"] = json!(row["total_tokens"].as_u64().unwrap_or(0) + tokens);
            }
        }
        fs::write(self.folder.join("usage.json"), totals.to_string())?;
        Ok(())
    }
    fn request(
        &mut self,
        sys: &str,
        turns: &[Turn],
        deep: bool,
        review: bool,
        expert_key: Option<String>,
    ) -> Result<Option<String>> {
        let expert = expert_key.is_some();
        let all_proxy = std::env::var_os("VLN_PROXY_URL").is_some();
        let key = if all_proxy {
            std::env::var("VLN_PROXY_TOKEN")?
        } else {
            expert_key.unwrap_or_else(|| self.key.clone())
        };
        ensure!(valid_key(&key), "Invalid key format");

        let thinking = deep || matches!(self.executor, Executor::DeepSeek | Executor::Official);
        let seconds = if expert {
            90
        } else if matches!(self.executor, Executor::DeepSeek | Executor::Official) {
            0
        } else if deep {
            90
        } else {
            40
        };
        let path = self.folder.join("request.tmp");
        let mut w = BufWriter::new(fs::File::create(&path)?);
        let mut body = if expert {
            json!({"model":"gpt-6.3-astra","stream":false,"response_format":{"type":"json_object"},"max_completion_tokens":4096})
        } else {
            self.executor.request(deep)
        };
        let proxy = all_proxy || (!expert && std::env::var_os("VLN_DA3").is_some());
        if proxy && std::env::var_os("VLN_DA3").is_some() {
            let id = turns
                .iter()
                .rev()
                .flat_map(|t| t.0.windows(2).rev())
                .find_map(|pair| match pair {
                    [Part::Text(label), Part::Photo(_)] => label["image_id"].as_u64(),
                    _ => None,
                })
                .ok_or_else(|| anyhow::anyhow!("Missing camera frame"))?;
            body["vln"] = json!({"version":1,"image_id":id,
                "profile":if self.simulated {"room-v1"} else {"board-unverified"}});
        }
        write!(
            w,
            "{},\"messages\":[",
            body.to_string().strip_suffix('}').unwrap()
        )?;
        let images = messages(&mut w, sys, turns, review || expert)?;
        write!(w, "]}}")?;
        w.flush()?;
        drop(w);
        let result = (|| -> Result<Option<String>> {
            for (index, delay) in [1, 3, 0].into_iter().enumerate() {
                let start = Instant::now();
                let mut proc = Command::new("curl")
                    .args([
                        "-q",
                        "-sS",
                        "--write-out",
                        "\n%{http_code}",
                        if seconds == 0 {
                            "--connect-timeout"
                        } else {
                            "--max-time"
                        },
                        &if seconds == 0 { 15 } else { seconds }.to_string(),
                        "-H",
                        "@-",
                        "-H",
                        "Content-Type: application/json",
                        "-X",
                        "POST",
                        "-T",
                    ])
                    .arg(&path)
                    .args(["--noproxy", "127.0.0.1"])
                    .arg(if all_proxy {
                        std::env::var("VLN_PROXY_URL")?
                    } else if expert {
                        "https://direct.luciferai.cc/v1/chat/completions".to_owned()
                    } else if proxy {
                        "http://127.0.0.1:8798/v1/chat/completions".to_owned()
                    } else if matches!(self.executor, Executor::Official) {
                        "https://api.deepseek.com/chat/completions".to_owned()
                    } else {
                        "https://infermesh-api.jinan.opencomputing.cn/v1/chat/completions"
                            .to_owned()
                    })
                    .env_remove("VLN_DA3_TOKEN")
                    .env_remove("INFERMESH_API_KEY")
                    .env_remove("LUCIFERAI_API_KEY")
                    .env_remove("DEEPSEEK_API_KEY")
                    .stdin(Stdio::piped())
                    .stdout(Stdio::piped())
                    .spawn()?;
                writeln!(proc.stdin.take().unwrap(), "Authorization: Bearer {key}")?;
                let out = proc.wait_with_output()?;
                let (payload, status) = out
                    .stdout
                    .iter()
                    .rposition(|b| *b == b'\n')
                    .map(|i| (&out.stdout[..i], &out.stdout[i + 1..]))
                    .ok_or_else(|| anyhow::anyhow!("Missing curl status"))?;
                let http = std::str::from_utf8(status)?.parse::<u16>()?;
                let code = out.status.code();
                let timeout = code == Some(28);
                let exit = code.unwrap_or(-1);
                let parsed = serde_json::from_slice::<V>(payload);
                // InferMesh wraps an object-store 500 in an HTTP 400.
                let storage_full = !expert && http == 400 && std::str::from_utf8(payload).is_ok_and(|s|
                    s.starts_with("prepare inline images failed: upload inline image: put object failed: status=500")
                    && s.contains("No space left on device"));
                let retry = delay > 0 && (storage_full || transient(code, http, parsed.is_err()));
                let v = if http >= 400 {
                    V::Null
                } else {
                    parsed.unwrap_or_default()
                };
                let choice = &v["choices"][0];
                let finish = &choice["finish_reason"];
                // Never write a provider error body, echoed input or authorization header.
                let mut counts = json!({});
                for k in [
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                    "prompt_cache_hit_tokens",
                    "prompt_cache_miss_tokens",
                ] {
                    if let Some(n) = v["usage"][k].as_u64() {
                        counts[k] = json!(n);
                    }
                }
                if let Some(n) =
                    v["usage"]["completion_tokens_details"]["reasoning_tokens"].as_u64()
                {
                    counts["reasoning_tokens"] = json!(n);
                }
                let call = json!({"model":body["model"],"images":images,"elapsed_ms":start.elapsed().as_millis(),
            "da3":body.get("vln").is_some(),"usage":counts,"thinking":if expert {V::Null}else{json!(thinking)},"independent":review,
            "max_tokens":body.get("max_tokens").unwrap_or(&body["max_completion_tokens"]),"timeout_s":if seconds==0 {V::Null} else {json!(seconds)},"reasoning_effort":body["reasoning_effort"],
            "image_storage_full":storage_full,"attempt":index+1,"http_status":http,"curl_exit":code,"retry_after_s":if retry {delay} else {0},
            "timeout":timeout,"finish_reason":finish});
                append(&self.folder, call.clone())?;
                self.calls.push(call);
                self.write_usage()?;
                if retry {
                    let notice = format!(
                        "HTTP {http}, curl {exit}. Retrying in {delay}s (attempt {}/3).",
                        index + 2
                    );
                    self.log.send(notice)?;
                    std::thread::sleep(std::time::Duration::from_secs(delay));
                    self.log
                        .send(format!("Retrying {} ({}/3).", body["model"], index + 2))?;
                    continue;
                }
                if timeout {
                    ensure!(seconds != 0, "DeepSeek connection timed out");
                    return Ok(None);
                }
                ensure!(
                    out.status.success() && (200..300).contains(&http) && choice.is_object(),
                    "{} request failed (HTTP {http}, curl {exit})",
                    body["model"]
                );
                ensure!(finish == "stop", "Incomplete model response");

                return Ok(Some(
                    choice["message"]["content"]
                        .as_str()
                        .unwrap_or("")
                        .to_owned(),
                ));
            }
            unreachable!()
        })();
        fs::remove_file(path)?;
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vehicle_precedes_numbered_frames_once() {
        for simulated in [true, false] {
            let expected: &[&[u8]] = if simulated {
                &[
                    include_bytes!("../vehicle_camera.png"),
                    include_bytes!("../vehicle_top.png"),
                    include_bytes!("../vehicle_side.png"),
                ]
            } else {
                &[include_bytes!("../vehicle.png")]
            };
            let mut first = crate::mind::mission_prefix("Go next door", simulated);
            first.push(Part::Text(json!({"image_id":1})));
            let turns = [
                Turn(first, None),
                Turn(vec![Part::Text(json!({"image_id":2}))], None),
            ];
            for review in [false, true] {
                let mut bytes = vec![b'['];
                assert_eq!(
                    messages(&mut bytes, "system", &turns, review).unwrap(),
                    expected.len()
                );
                bytes.push(b']');
                let body: V = serde_json::from_slice(&bytes).unwrap();
                for turn in &body.as_array().unwrap()[1..] {
                    let last = turn["content"].as_array().unwrap().last().unwrap();
                    assert_eq!(
                        last["text"]
                            .as_str()
                            .unwrap()
                            .ends_with("**ENSURE WHERE YOU ARE!!!**"),
                        !review
                    );
                }
                let parts = &body[1]["content"];
                for (index, bytes) in expected.iter().enumerate() {
                    let j = 1 + 2 * index;
                    let label: V =
                        serde_json::from_str(parts[j]["text"].as_str().unwrap()).unwrap();
                    assert!(label.get("vehicle_reference").is_some());
                    assert!(label.get("image_id").is_none());
                    let url = parts[j + 1]["image_url"]["url"].as_str().unwrap();
                    let data = STANDARD
                        .decode(url.strip_prefix("data:image/png;base64,").unwrap())
                        .unwrap();
                    assert_eq!(data, *bytes);
                }
                assert_eq!(
                    parts[1 + 2 * expected.len()]["text"],
                    json!({"image_id":1}).to_string()
                );
                assert_eq!(
                    body[2]["content"][0]["text"],
                    json!({"image_id":2}).to_string()
                );
            }
        }
    }
}

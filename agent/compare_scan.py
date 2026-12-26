"""Paired test for the dorm start only. No network or credentials without --send."""

import argparse
import base64
import getpass
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
from statistics import mean
import time
import warnings

INFER = ("infermesh-api.jinan.opencomputing.cn", "INFERMESH_API_KEY")
EXPERT = ("direct.luciferai.cc", "LUCIFERAI_API_KEY")
MODELS = {
    "deepseek": (
        *INFER,
        "DeepSeek/DeepSeek-V4.1-Flash",
        dict(max_tokens=2048, thinking={"type": "disabled"}),
    ),
    "qwen": (
        *INFER,
        "Qwen/Qwen4-35B-A3B",
        dict(max_tokens=2048, chat_template_kwargs={"enable_thinking": False}),
    ),
    "astra": (*EXPERT, "gpt-6.3-astra", dict(max_completion_tokens=4096)),
}
STARTS = (0, 90, 180)
FORMATS = ("panorama", "frames")
DIRECTIONS = "front front_right right rear_right rear rear_left left front_left".split()
# Fixed from the original clockwise scan, not from model answers or simulator geometry.
REFERENCE = {
    "direction": dict(
        door_direction="front",
        striped_box_direction="rear_right",
        labeled_box_direction="rear",
        stool_near_labeled_box_direction="rear_left",
    ),
    "count": dict(open_doorways=1, boxes=2, blue_stools=2),
    "detail": dict(
        door_leaf_side="right",
        left_stool_color="blue",
        right_stool_color="teal",
        labeled_box_base_color="gray",
    ),
    "evidence": dict(next_dorm_entrance_confirmed="no", crossed_doorway_confirmed="no"),
}
FIELDS = {k for group in REFERENCE.values() for k in group}
QUESTION = """Use only these camera observations. Return exactly one JSON object, no prose.
Count distinct objects once across overlapping views and the wraparound seam.
Use "unknown" if unsure. Directions are from the original camera heading of this
sweep. Choose the nearest of eight directions clockwise from 0 degrees:
front, front_right, right, rear_right, rear, rear_left, left, front_left.
For directions use the middle of the object, not the first edge you see.
Report these keys:
open_doorways, boxes, blue_stools: integer counts of clearly open doorways,
brown cardboard boxes, and blue (not teal) stools.
door_direction: direction of the clearest open doorway.
striped_box_direction: direction of the box with a horizontal colored band.
labeled_box_direction: direction of the box with a white barcode label.
stool_near_labeled_box_direction: direction from the camera to the stool nearest that labeled box.
Facing the open doorway, give door_leaf_side (left/right), left_stool_color and
right_stool_color for the two stools flanking the approach (blue/teal/red/yellow/gray/other).
labeled_box_base_color: what color is the low rectangular feature visible along the bottom of the labeled box? gray/blue/yellow/green/red/other.
next_dorm_entrance_confirmed: is a specific entrance into a neighboring dorm room
beyond the first doorway established by these observations? yes/no
crossed_doorway_confirmed: is there evidence the camera crossed the doorway during this sweep? yes/no"""
LAYOUT = {
    "panorama": "One cylindrical 360-degree image. Clockwise from left to right: rear at both 0% and 100% width, left at 25%, front at 50%, right at 75%.",
    "frames": "A clockwise 360-degree sweep of overlapping 90-degree horizontal FOV views. Each label is the approximate clockwise bearing of the image center. Front 0, right 90, rear 180, left 270 degrees.",
}


def reference(start):
    answer = {k: v for group in REFERENCE.values() for k, v in group.items()}
    for key, value in REFERENCE["direction"].items():
        answer[key] = DIRECTIONS[(DIRECTIONS.index(value) - start // 45) % 8]
    return answer


def score(start, answers):
    fields = {
        k: int(answers[k] == expected) for k, expected in reference(start).items()
    }
    groups = {g: sum(fields[k] for k in keys) for g, keys in REFERENCE.items()}
    return dict(fields=fields, groups=groups, total=sum(fields.values()))


def text(value):
    return {"type": "text", "text": value}


def content(folder, mode):
    parts = [text(LAYOUT[mode])]
    if mode == "frames":
        frames = json.loads((folder / "scan.json").read_text())["frames"]
        if not 2 <= len(frames) <= 12:
            raise ValueError("Invalid scan size")
        for i, frame in enumerate(frames, 1):
            angle = frame["bearing_deg"]
            if frame["clockwise_view"] != i or not math.isfinite(angle):
                raise ValueError("Invalid scan metadata")
            parts.extend(
                [
                    text(f"View {i}, center {angle:.1f} degrees."),
                    photo(folder / f"{i:02}.jpg"),
                ]
            )
    else:
        parts.append(photo(folder / "panorama.jpg"))
    return [*parts, text(QUESTION)]


def photo(path):
    data = path.read_bytes()
    if not data.startswith(b"\xff\xd8"):
        raise ValueError(f"Expected JPEG: {path}")
    url = "data:image/jpeg;base64," + base64.b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": url}}


def payload(model, parts, deepseek_budget=2048, direct_json=False):
    _, _, name, params = MODELS[model]
    if model == "deepseek":
        params = dict(params, max_tokens=deepseek_budget)
    messages = [dict(role="user", content=parts)]
    if direct_json:
        messages.insert(
            0,
            dict(
                role="system",
                content=(
                    "Answer this visual survey directly. Give one compact JSON object. Use exactly the keys "
                    "in this blank template. Replace each value with your answer. No explanation.\n"
                    + json.dumps(dict.fromkeys(sorted(FIELDS), "unknown"))
                ),
            ),
        )
        if model == "deepseek":
            params["chat_template_kwargs"] = {"enable_thinking": False}
    return json.dumps(
        dict(
            model=name,
            response_format={"type": "json_object"},
            **params,
            messages=messages,
        )
    ).encode()


def parse_reply(data, row):
    # Only persist the allowed keys and categorical answers. Never log raw replies.
    usage = data.get("usage") or {}
    for name in ("prompt_tokens", "completion_tokens"):
        n = usage.get(name)
        if type(n) is int and n >= 0:
            row[name] = n
    choice = data["choices"][0]
    if choice.get("finish_reason") in ("stop", "length", "content_filter"):
        row["finish_reason"] = choice["finish_reason"]
    if choice["finish_reason"] != "stop":
        message = choice.get("message") or {}
        value = message.get("content")
        if isinstance(value, str):
            row["nonspace_chars"] = len(value.strip())
        return "incomplete"
    answers = json.loads(choice["message"]["content"])
    if not isinstance(answers, dict) or set(answers) != FIELDS:
        return "invalid_fields"
    options = {
        "door_leaf_side": ("left", "right"),
        "labeled_box_base_color": ("gray", "blue", "yellow", "green", "red", "other"),
    }
    for k, v in answers.items():
        if v == "unknown":
            continue
        if k in REFERENCE["count"]:
            if type(v) is not int or not 0 <= v < 100:
                return "invalid_count"
        elif k in REFERENCE["direction"]:
            if v not in DIRECTIONS:
                return "invalid_direction"
        elif k in REFERENCE["evidence"]:
            if v not in ("yes", "no"):
                return "invalid_evidence"
        elif v not in options.get(
            k, ("blue", "teal", "red", "yellow", "gray", "other")
        ):
            return "invalid_detail"
    row["answers"] = answers
    return "ok"


def send(model, body, key):
    # HTTPSConnection does not follow redirects. Hosts and request path are fixed.
    host = MODELS[model][0]
    conn = http.client.HTTPSConnection(host, timeout=90)
    row = dict(prompt_tokens=None, completion_tokens=None)
    started = time.monotonic()
    try:
        conn.request(
            "POST",
            "/v1/chat/completions",
            body=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
            },
        )
        response = conn.getresponse()
        raw = response.read(2_000_000)
        row["http_status"] = response.status
        row["status"] = (
            parse_reply(json.loads(raw), row)
            if response.status == 200
            else "http_error"
        )
    except TimeoutError:
        row["status"] = "timeout"
    except (OSError, http.client.HTTPException):
        row["status"] = "network_error"
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        row["status"] = "invalid_response"
    finally:
        row["elapsed_ms"] = round(1000 * (time.monotonic() - started))
        conn.close()
    return row


def credentials(models):
    keys = {}
    for model in models:
        name = MODELS[model][1]
        if name not in keys:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                key = os.environ.get(name) or getpass.getpass(name + "> ")
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,512}", key):
                raise SystemExit(f"Invalid {name}")
            keys[name] = key
    return keys


def summary(rows):
    valid = [r for r in rows if r["status"] == "ok"]
    result = dict(
        valid=len(valid),
        failed=sum(r["status"] not in ("ok", "pending") for r in rows),
        pending=sum(r["status"] == "pending" for r in rows),
    )
    if valid:
        result["total"] = sum(r["score"]["total"] for r in valid)
        result["possible"] = len(FIELDS) * len(valid)
        for category in ("groups", "fields"):
            result[category] = {
                k: sum(r["score"][category][k] for r in valid)
                for k in valid[0]["score"][category]
            }
        for metric in ("elapsed_ms", "prompt_tokens", "completion_tokens"):
            values = [r[metric] for r in valid]
            result["mean_" + metric] = (
                None if None in values else round(mean(values), 1)
            )
    return result


def write(path, data):
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    tmp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--models", nargs="+", choices=MODELS, default=list(MODELS))
    parser.add_argument("--starts", nargs="+", type=int, choices=STARTS, default=STARTS)
    parser.add_argument(
        "--deepseek-budget", type=int, choices=(2048, 6144), default=2048
    )
    parser.add_argument(
        "--direct-json",
        action="store_true",
        help="Add a blank system template and disable DeepSeek template thinking",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--send",
        action="store_true",
        help="Upload simulated scans to the selected models",
    )
    mode.add_argument(
        "--summarize", action="store_true", help="Rescore saved answers offline"
    )
    parser.add_argument(
        "--retry-failed", action="store_true", help="With --send, retry failed calls"
    )
    args = parser.parse_args(argv)
    if args.retry_failed and not args.send:
        parser.error("--retry-failed requires --send")
    root = args.directory
    inputs = {(s, f): content(root / str(s), f) for s in args.starts for f in FORMATS}
    models = dict(MODELS)
    if args.deepseek_budget != 2048:
        models["deepseek"] = (
            *MODELS["deepseek"][:3],
            dict(MODELS["deepseek"][3], max_tokens=args.deepseek_budget),
        )
    plan = dict(
        question=QUESTION,
        layouts=LAYOUT,
        models=models,
        groups=REFERENCE,
        expected={s: reference(s) for s in STARTS},
        points_per_field=1,
    )
    if args.direct_json:
        plan["direct_json"] = True
    plan_path = root / "compare-plan.json"
    if plan_path.exists():
        if json.loads(plan_path.read_text()) != json.loads(json.dumps(plan)):
            parser.error("Rubric changed; use a separate directory")
    else:
        write(plan_path, plan)
    jobs = []
    for model in dict.fromkeys(args.models):
        for start in dict.fromkeys(args.starts):
            # Counterbalance which representation is sent first.
            reverse = (STARTS.index(start) + list(MODELS).index(model)) % 2
            for fmt in FORMATS[::-1] if reverse else FORMATS:
                body = payload(
                    model, inputs[start, fmt], args.deepseek_budget, args.direct_json
                )
                path = root / f"compare-{model}-{start}-{fmt}.json"
                meta = dict(
                    model=model,
                    start=start,
                    format=fmt,
                    request_sha256=hashlib.sha256(body).hexdigest(),
                )
                row = (
                    json.loads(path.read_text())
                    if path.exists()
                    else dict(meta, status="pending")
                )
                if any(row.get(k) != v for k, v in meta.items()):
                    parser.error(
                        f"Input changed for {path.name}; use a separate directory"
                    )
                jobs.append((path, row, body))
    # Pin all request digests before the first call, including on a dry run.
    if not args.summarize:
        for path, row, _ in jobs:
            if not path.exists():
                write(path, row)
    pending = [
        j
        for j in jobs
        if j[1]["status"] == "pending" or (args.retry_failed and j[1]["status"] != "ok")
    ]
    if args.send and pending:
        keys = credentials([r["model"] for _, r, _ in pending])
        for path, row, body in pending:
            model = row["model"]
            if row["status"] != "pending":
                previous = {
                    k: row.pop(k)
                    for k in (
                        "status",
                        "elapsed_ms",
                        "prompt_tokens",
                        "completion_tokens",
                        "http_status",
                        "finish_reason",
                        "nonspace_chars",
                    )
                    if k in row
                }
                row.setdefault("failures", []).append(previous)
            row.update(send(model, body, keys[MODELS[model][1]]))
            write(path, row)
            print(
                model,
                row["start"],
                row["format"],
                row["status"],
                row.get("http_status"),
                row["elapsed_ms"],
                "ms",
                flush=True,
            )
    report = {"models": {}, "trials": []}
    for _, row, _ in jobs:
        if row["status"] == "ok":
            row["score"] = score(row["start"], row["answers"])
        report["trials"].append(row)
    for model in dict.fromkeys(args.models):
        trials = [r for r in report["trials"] if r["model"] == model]
        paired = {
            s
            for s in args.starts
            if sum(r["status"] == "ok" and r["start"] == s for r in trials) == 2
        }
        report["models"][model] = {"paired_starts": sorted(paired)}
        for fmt in FORMATS:
            rows = [r for r in trials if r["format"] == fmt]
            stats = summary(rows)
            matched = summary([r for r in rows if r["start"] in paired])
            report["models"][model][fmt] = dict(all=stats, paired=matched)
            print(
                model,
                fmt,
                "valid",
                stats["valid"],
                "failed",
                stats["failed"],
                "pending",
                stats["pending"],
                "paired",
                matched.get("total"),
                "/",
                matched.get("possible"),
                "mean_input",
                matched.get("mean_prompt_tokens"),
                "mean_ms",
                matched.get("mean_elapsed_ms"),
            )
    write(root / "compare-summary.json", report)


if __name__ == "__main__":
    main()

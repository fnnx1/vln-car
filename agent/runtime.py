"""Desktop-only navigation loop. No hardware or board transport."""

import argparse
import time
from agent.metrics import summarize
import base64
import getpass
import json
import os
import tempfile
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw

from agent.prompts import ROUTE_RECALL, SYNTHETIC as PROMPT

INFERMESH_MODELS = {
    "deepseek": "DeepSeek/DeepSeek-V4.1-Flash",
    "qwen": "Qwen/Qwen4-35B-A3B",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


INFERMESH = urllib.request.build_opener(NoRedirect)
THINKING = {"type": "enabled"}
REASONING_EFFORT = "high"
MAX_OUTPUT_TOKENS = 32768


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False)


def text_part(obj):
    return {"type": "text", "text": encode(obj)}


def image_part(path):
    data = base64.b64encode(path.read_bytes()).decode()
    return {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}


def timeline(ctx, images):
    """Keep the task and unchanged event/image pairs byte-stable across turns."""
    frames = dict(zip(ctx["image_ids"], images, strict=True))
    events = {e["image_id"]: e for e in ctx["history"]}
    parts = [text_part({"task": ctx["task"]})]
    for number in sorted(events.keys() | frames.keys()):
        # An event and its image can be omitted independently.
        parts.append(text_part(events.get(number, {"image_id": number})))
        if number in frames:
            parts.append(image_part(frames[number]))
    parts.append(
        text_part({k: v for k, v in ctx.items() if k not in ("task", "history")})
    )
    return parts


def dialogue_messages(system, dialogue, *, remind=True):
    """Expand immutable image paths in the worker, keeping base64 out of mission memory."""
    messages = [dict(role="system", content=system)]
    for parts, reply in dialogue:
        content = [
            image_part(p) if isinstance(p, Path) else text_part(p) for p in parts
        ]
        if remind:
            content.append({"type": "text", "text": ROUTE_RECALL})
        messages.append(dict(role="user", content=content))
        if reply is not None:
            messages.append(dict(role="assistant", content=encode(reply)))
    return messages


def cloud(
    key,
    ctx,
    images,
    layout=timeline,
    system=PROMPT,
    *,
    thinking=THINKING,
    reasoning_effort=REASONING_EFFORT,
    max_tokens=None,
    executor="deepseek",
):
    if "_dialogue" in ctx:
        messages = dialogue_messages(
            system, ctx["_dialogue"], remind=not ctx.get("_independent")
        )
    else:
        content = [
            *layout(ctx, images),
            {
                "type": "text",
                "text": "Return one JSON object using only the current capabilities.",
            },
        ]
        messages = [
            dict(role="system", content=system),
            dict(role="user", content=content),
        ]
    if max_tokens is None:
        max_tokens = 4096 if executor == "qwen" else MAX_OUTPUT_TOKENS
    body = dict(
        model=INFERMESH_MODELS[executor],
        response_format={"type": "json_object"},
        max_tokens=max_tokens,
        messages=messages,
    )
    if executor == "qwen":
        body["chat_template_kwargs"] = dict(enable_thinking=thinking == THINKING)
    else:
        if thinking is not None:
            body["thinking"] = thinking
            body["chat_template_kwargs"] = dict(enable_thinking=thinking == THINKING)
        if reasoning_effort is not None:
            body["reasoning_effort"] = reasoning_effort
    req = urllib.request.Request(
        "https://infermesh-api.jinan.opencomputing.cn/v1/chat/completions",
        encode(body).encode(),
        {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    timeout = None if executor == "deepseek" else (90 if thinking == THINKING else 40)
    with INFERMESH.open(req, timeout=timeout) as resp:
        result = json.load(resp)
    for choice in result.get("choices", []):
        choice.get("message", {}).pop("reasoning_content", None)
    return result


def capabilities(event, streak, attempts):
    caps = dict(observe=True, ask_user=True)
    if event in ("HARDWARE_ERROR", "PATH_BLOCKED"):
        return caps
    caps.update(move_to=True, rotate=True, finish=True)
    if event == "INSUFFICIENT_TEXTURE" and streak >= 3 and attempts < 3:
        caps["manual_move"] = dict(
            directions=list("WASD"), max_duration_ms=300, attempts_left=3 - attempts
        )
    return caps


def validate(reply, ctx, *, percent=False):
    if not isinstance(reply, dict) or not isinstance(reply.get("action"), dict):
        raise ValueError("Missing action")
    a = reply["action"]
    k = a.get("type")
    cap = ctx["capabilities"]
    if not isinstance(k, str) or k not in cap:
        raise ValueError("Action unavailable")
    field = "point_pct" if percent else "point"
    fields = {
        "move_to": {"image_id", field},
        "rotate": {"degrees"},
        "rotate_left": {"duration_ms"},
        "rotate_right": {"duration_ms"},
        "manual_move": {"direction", "duration_ms"},
        "ask_user": {"message"},
    }
    valid = set(a) == fields.get(k, set()) | {"type"}
    if valid and k == "move_to":
        p = a[field]
        types = (int, float) if percent else (int,)
        scale = 1 if percent else 10
        ymin, ymax = (58, 91) if percent else (600, 950)
        valid = (
            type(a["image_id"]) is int
            and a["image_id"] == ctx["current_image_id"]
            and isinstance(p, list)
            and len(p) == 2
            and all(type(v) in types for v in p)
            and 25 * scale <= p[0] <= 75 * scale
            and ymin <= p[1] <= ymax
        )
    elif valid and k == "manual_move":
        valid = (
            a["direction"] in cap[k]["directions"]
            and type(a["duration_ms"]) is int
            and 0 < a["duration_ms"] <= cap[k]["max_duration_ms"]
        )
    elif k in ("rotate_left", "rotate_right"):
        if not (
            valid
            and type(a["duration_ms"]) is int
            and cap[k]["min_ms"] <= a["duration_ms"] <= cap[k]["max_ms"]
        ):
            raise ValueError(
                "Rotation action must contain only type and integer duration_ms "
                "within the allowed range. Remove image_id and point_pct."
            )
    elif valid and k == "rotate":
        valid = type(a["degrees"]) is int and abs(a["degrees"]) == 30
    elif valid and k == "ask_user":
        valid = isinstance(a["message"], str) and bool(a["message"].strip())
    if not valid:
        raise ValueError("Invalid arguments or image ID")
    return a


class Simulation:
    def __init__(self, weak):
        self.weak, self.steps, self.offset = weak, 0, 0

    def capture(self, path):
        im = Image.new("RGB", (640, 480), "#d6dce3")
        draw = ImageDraw.Draw(im)
        draw.rectangle((0, 160, 639, 479), fill="#99948e")
        if not self.weak:
            for y in range(180, 480, 45):
                draw.line((0, y, 639, y), fill="#696560")
        x = 320 + self.offset
        w = 50 + 45 * self.steps
        draw.rectangle((x - w, 140, x + w, 140 + w), fill="#b78146", outline="black")
        draw.rectangle((x - w // 2, 150, x + w // 2, 150 + w // 3), fill="white")
        im.save(path)

    def execute(self, a):
        k = a["type"]
        if k == "move_to":
            if self.weak:
                return "INSUFFICIENT_TEXTURE"
            self.steps += 1
            return "WAYPOINT_REACHED"
        if k == "manual_move":
            self.weak = False
            return "JOG_COMPLETED"
        if k == "rotate":
            self.offset -= a["degrees"] * 4
            return "ROTATION_COMPLETED"
        return "OBSERVED"


def scripted(ctx, images):
    i = ctx["current_image_id"]
    action = dict(type="move_to", image_id=i, point=[500, 750])
    if "manual_move" in ctx["capabilities"]:
        action = dict(type="manual_move", direction="D", duration_ms=150)
    elif sum(e["event"] == "WAYPOINT_REACHED" for e in ctx["history"]) >= 2:
        action = dict(type="finish")
    return encode(
        dict(
            action=action,
            observation="Simulated route",
            context_advice=dict(
                omit_images=[i - 1],
                omit_events=[i - 1] if i <= 4 else [],
                recall_images=[1] if i == 4 else [],
            ),
        )
    )


def run(root, decide, weak=True, limit=10):
    root.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="runtime-", dir=root))
    print(folder)

    def log(kind, **data):
        with (folder / "history.jsonl").open("a", encoding="utf8") as f:
            print(encode(dict(kind=kind, **data)), file=f)

    calls = []

    def record(kind, usage=None, **data):
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        call = dict(
            usage=usage if isinstance(usage, dict) else None,
            elapsed_ms=elapsed,
            images=len(ids),
        )
        calls.append(call)
        log(kind, **data, usage=call["usage"], metrics=summarize([call]))
        total = summarize(calls)
        (folder / "usage.json").write_text(encode(total) + "\n", encoding="utf8")
        if usage:
            print("Total", encode(total))

    sim = Simulation(weak)
    events, hidden, omitted = [], set(), set()
    event, streak, attempts, previous = "TASK_STARTED", 0, 0, None
    log("start", system=PROMPT, weak=weak)

    def image(i):
        return folder / f"{i:04}.png"

    for i in range(1, limit + 2):
        sim.capture(image(i))
        fact = dict(event_id=i, image_id=i, event=event, previous_action=previous)
        events.append(fact)
        log("event", **fact)
        if i > limit:
            break
        ids = sorted(set(range(1, i + 1)) - hidden)
        ctx = dict(
            task="Reach the white-labeled box",
            motion_state="STOPPED",
            event=event,
            current_image_id=i,
            image_ids=ids,
            consecutive_failures=streak,
            capabilities=capabilities(event, streak, attempts),
            history=[e for e in events if e["event_id"] not in omitted],
        )
        print(i, event, flush=True)
        for retry in range(2):
            log("request", context=ctx)
            started = time.perf_counter()
            usage = None
            try:
                result = decide(ctx, [image(j) for j in ids])
                if isinstance(result, dict):
                    usage = result.get("usage")
                    raw = result["choices"][0]["message"]["content"]
                else:
                    raw = result
            except (OSError, ValueError, KeyError, IndexError, TypeError) as err:
                record(
                    "error",
                    usage,
                    error=type(err).__name__,
                    code=getattr(err, "code", None),
                )
                print(
                    type(err).__name__,
                    getattr(err, "code", None),
                    getattr(err, "reason", ""),
                )
                return "API_ERROR"
            record("response", usage, content=raw)
            try:
                reply = json.loads(raw)
                action = validate(reply, ctx)
                break
            except (ValueError, TypeError) as err:
                ctx["validation_error"] = (
                    f"{err}. Choose only from {list(ctx['capabilities'])}."
                )
                log("rejected", reason=str(err))
        else:
            log("stop", reason="INVALID_RESPONSE")
            return "INVALID_RESPONSE"
        advice = reply.get("context_advice")
        if isinstance(advice, dict):

            def selected(key):
                values = advice.get(key)
                return (
                    {v for v in values if type(v) is int and 0 < v < i}
                    if isinstance(values, list)
                    else set()
                )

            hidden.update(selected("omit_images"))
            hidden.difference_update(selected("recall_images"))
            omitted.update(selected("omit_events"))
        k = action["type"]
        log("accepted", action_id=i, action=action)
        print(action)
        if k in ("finish", "ask_user"):
            log("stop", reason=k)
            return k
        previous = dict(
            action_id=i,
            action=action,
            model_note=str(reply.get("observation", ""))[:500],
        )
        event = sim.execute(action)
        if event != "OBSERVED":
            streak = streak + 1 if event == "INSUFFICIENT_TEXTURE" else 0
        attempts += k == "manual_move"
    log("stop", reason="LIMIT")
    return "LIMIT"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--clear", action="store_true")
    parser.add_argument(
        "--executor",
        choices=INFERMESH_MODELS,
        default=os.getenv("VLN_EXECUTOR", "deepseek"),
    )
    args = parser.parse_args()
    decide = scripted
    if args.cloud:
        key = os.getenv("INFERMESH_API_KEY") or getpass.getpass(
            "InferMesh API key (hidden) "
        )
        decide = lambda ctx, images: cloud(key, ctx, images, executor=args.executor)
    print(run(Path("runs/experiments/runtime"), decide, weak=not args.clear))

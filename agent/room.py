"""One desktop mission. Only a stopped camera frame goes to the VLM."""
import base64
import io
import json
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from agent.prompts import ROOM as PROMPT, NO_PROGRESS, model_event, reminders
from agent.runtime import (RETRY_MAX_OUTPUT_TOKENS, RETRY_THINKING, cloud, encode,
                           summarize, validate)

TURN_MS = {"min_ms": 300, "max_ms": 1800}


def pixels(point_pct, size):
    return [round(v * n / 100, 3) for v, n in zip(point_pct, size, strict=True)]


def validate_model_reply(reply, ctx):
    """Validate both the executable action and the persistent plan."""
    if not isinstance(reply, dict):
        raise ValueError("response must be a JSON object")
    action = validate(reply, ctx, percent=True)
    route = reply.get("plan")
    fields = ("global_plan", "current_state", "remaining_plan")
    if (not isinstance(route, dict) or set(route) != set(fields)
            or not all(isinstance(v, str) and v.strip() for v in route.values())):
        raise ValueError("plan must contain exactly three nonempty strings")
    return action, route


class Progress:
    """Camera-only hints. A completed waypoint does not prove physical translation."""
    def __init__(self):
        self.turns = self.steps = self.stalls = self.refreshes = 0
        self.last_result = None
        self.views = {}

    def update(self, i, frame, previous, event):
        action = (previous or {}).get("type")
        turning = action in ("rotate_left", "rotate_right")
        self.turns = self.turns + 1 if turning else 0
        self.refreshes = self.refreshes + 1 if action == "observe" else 0
        if action == "move_to":
            self.views.clear()
            self.steps = 0
            self.last_result = model_event(event)
            self.stalls = self.stalls + 1 if event == NO_PROGRESS else 0
        elif action:
            self.steps += 1

        # Ignore the mostly uniform foreground floor. Allow small horizontal shifts.
        view = frame.convert("RGB").resize((64, 48)).crop((0, 0, 64, 32))
        best, match = 12, None
        if turning and max(ImageStat.Stat(view).stddev) > 18:
            center = view.crop((8, 0, 56, 32))
            for j, old in self.views.items():
                if i - j < 3:
                    continue
                for x in range(17):
                    diff = ImageChops.difference(center, old.crop((x, 0, x+48, 32)))
                    error = sum(ImageStat.Stat(diff).mean) / 3
                    if error < best:
                        best, match = error, j
        self.views[i] = view
        if len(self.views) > 48:
            del self.views[next(iter(self.views))]
        return dict(consecutive_rotations=self.turns, stalled_moves=self.stalls,
                    consecutive_refreshes=self.refreshes, steps_since_move_request=self.steps,
                    last_move_result=self.last_result,
                    possible_view_revisit=[match, i] if match else [])


class Mission:
    def __init__(self, key):
        self.key = key
        self.folder = Path(tempfile.mkdtemp(prefix="room-", dir=Path(__file__).resolve().parents[1]/"runs"))
        print(self.folder.resolve(), flush=True)
        self.pool = ThreadPoolExecutor(1)
        self.phase = "等待开始"
        self.lines, self.events, self.images, self.calls = [], [], [], []
        self.progress = Progress()
        self.previous = None
        self.route = None
        self.references = []
        self.owner = None

    def log(self, message, **data):
        line = time.strftime("%H:%M:%S") + "  " + message
        self.lines.append(line)
        del self.lines[:-160]
        print(line, flush=True)
        with (self.folder/"history.jsonl").open("a", encoding="utf8") as f:
            print(encode(dict(line=line, **data)), file=f)

    def end(self, msg):
        self.phase = "已结束"
        self.log(msg)
        self.key = None
        self.pool.shutdown(wait=False, cancel_futures=True)

    def plan(self, jpg, event):
        i = len(self.events)+1
        path = self.folder/f"{i:04}.png"
        with Image.open(io.BytesIO(base64.b64decode(jpg))) as frame:
            self.size = frame.size
            upright = frame.rotate(180)
            upright.save(path)
            progress = self.progress.update(i, upright, self.previous, event)
        revisit = progress["possible_view_revisit"]
        if revisit:
            self.log(f"疑似重复视角 · 图{revisit[0]} 与图{i}")
        if progress["consecutive_rotations"] >= 3:
            self.log(f"连续转向 {self.progress.turns} 次 · 重新评估路线")
        self.images.append(path)
        self.events.append(dict(image_id=i, event=model_event(event), previous_action=self.previous))
        # Batch recent frames to keep the request prefix stable between trims.
        if len(self.images) > 8:
            del self.images[:3]
        ids = {1, *self.references, *(int(frame.stem) for frame in self.images)}
        if revisit and len(ids) < 12:
            ids.add(revisit[0])
        ids = sorted(ids)
        self.frames = [self.folder/f"{j:04}.png" for j in ids]
        self.retry = False
        self.ctx = dict(task=self.task, plan=self.route, event=model_event(event), progress=progress,
                        reference_ids=self.references,
                        history=[self.events[j-1] for j in ids], current_image_id=i, motion_state="STOPPED",
                        image_ids=ids, capabilities=dict(move_to=True, finish=True,
                                                                      rotate_left=TURN_MS, rotate_right=TURN_MS,
                                                                      observe=True, ask_user=True))
        # Tell the model while the outgoing frames are still available for pinning.
        notes = reminders(progress, event, trimming=len(self.images) == 8)
        if notes:
            self.ctx["reminders"] = notes
        self.log(f"#{i:02}  停车观察 · {event}", context=self.ctx)
        self.request()

    def request(self):
        self.phase = "模型决策中"
        self.started = time.monotonic()
        options = (dict(thinking=RETRY_THINKING, reasoning_effort=None,
                        max_tokens=RETRY_MAX_OUTPUT_TOKENS) if self.retry else {})
        self.future = self.pool.submit(cloud, self.key, self.ctx, self.frames.copy(),
                                       system=PROMPT, **options)

    def tick(self, data, state):
        now = time.monotonic()
        if self.phase == "已结束":
            return
        if not self.owner:
            if not data.get("startAgent"):
                return
            self.owner = data["session"]
            self.task = data["task"].strip()
            self.log(self.task, system=PROMPT)
            self.plan(data["jpg"], "任务开始")
        elif (data["session"] != self.owner or data.get("cancelAgent")
              or now-self.last > 1 or data.get("cmd")):
            self.end("中止 · 人工操作或相机中断")
        elif self.phase == "模型决策中" and self.future.done():
            result = self.future.result()
            call = dict(usage=result.get("usage"), images=len(self.frames),
                        elapsed_ms=round((now-self.started)*1000))
            self.calls.append(call)
            (self.folder/"usage.json").write_text(encode(summarize(self.calls)))
            choice = result["choices"][0]
            try:
                reply = json.loads(choice["message"]["content"])
            except json.JSONDecodeError:
                content = choice["message"].get("content") or ""
                self.log("响应 JSON 无法解析", finish_reason=choice.get("finish_reason"),
                         content_length=len(content), **call)
                if self.retry:
                    raise
                self.retry = True
                self.ctx["validation_error"] = (
                    "The previous response was truncated or was not valid JSON. "
                    "Return only a compact complete JSON object, with no markdown or explanation.")
                self.log("保持停车 · 关闭思考后重试一次")
                return self.request()
            try:
                a, route = validate_model_reply(reply, self.ctx)
            except (ValueError, TypeError, KeyError) as exc:
                self.log(f"响应校验失败 · {exc}", reply=reply, **call)
                if self.retry:
                    raise
                self.retry = True
                self.ctx["validation_error"] = (
                    f"Your previous JSON response was rejected: {exc}. The robot is stopped. "
                    "Return a corrected complete JSON object. action must be authorized and "
                    "plan must be an object with exactly three nonempty string fields: "
                    "global_plan, current_state, remaining_plan. Do not use an array.")
                self.log("保持停车 · 格式纠正重试一次")
                return self.request()
            self.retry = False
            self.ctx.pop("validation_error", None)
            self.log(f"{reply.get('observation','')} · {call['elapsed_ms']} ms · {summarize([call])['total_tokens']} tokens",
                     reply=reply, **call)
            if not self.route or route["global_plan"] != self.route["global_plan"]:
                self.log("路线 · " + route["global_plan"])
            refs = reply.get("reference_ids")
            if isinstance(refs, list):
                self.references = sorted({j for j in refs[:3] if type(j) is int
                                          and j != 1 and j in self.ctx["image_ids"]})
            self.route = route
            self.log("状态 · " + route["current_state"])
            self.log("剩余 · " + route["remaining_plan"])
            self.previous = a
            if a["type"] in ("rotate_left", "rotate_right"):
                self.direction = "l" if a["type"] == "rotate_left" else "r"
                self.phase = "转向观察"
                self.deadline = now + a["duration_ms"] / 1000
                label = "原地左转" if self.direction == "l" else "原地右转"
                self.log(f"{label} · {a['duration_ms']} ms")
                return dict(op="turn", id=state["id"], dir=self.direction)
            if a["type"] == "move_to":
                x, y = a["point_pct"]
                point = pixels(a["point_pct"], self.size)
                self.log(f"选点 [{x}%, {y}%] → {point} px", pixels=point)
                self.phase = "跟踪执行"
                self.deadline = now+15
                return dict(op="target", seq=state["seq"], p=point)
            if a["type"] == "observe":
                self.plan(data["jpg"], "重新观察")
            else:
                self.end(a.get("message", "模型判断抵达 · finish"))
        elif self.phase == "转向观察":
            if not state["error"] and state["turn"] == self.direction and now < self.deadline:
                return dict(op="hold", id=state["id"], tick=state["seq"])
            self.event = state["error"] or ("旋转结束，转角待确认" if state["active"] else state["msg"])
            self.log(self.event, floor=state)
            self.phase = "停车中"
            self.after = now + .6
            return dict(op="stop")
        elif self.phase == "跟踪执行":
            if state["error"] or not state["xy"] or now >= self.deadline:
                self.event = "单步超时" if now >= self.deadline else state["error"] or state["msg"]
                self.log(f"{self.event} · {state['steps']} 步", floor=state)
                self.phase = "停车中"
                self.after = now+.6
                return dict(op="stop")
            if state["valid"] >= 8:
                return dict(op="hold", id=state["id"], tick=state["seq"])
        elif self.phase == "停车中" and now >= self.after and not state["active"]:
            self.plan(data["jpg"], self.event)
        self.last = now

    def step(self, data, state):
        try:
            cmd = self.tick(data, state)
        except Exception as exc:
            self.end(f"异常停车 · {type(exc).__name__} {getattr(exc,'code','')}")
            cmd = None
        self.last = time.monotonic()
        if self.phase == "已结束" and state["active"]:
            cmd = dict(op="stop")
        state["agent"] = dict(phase=self.phase, lines=self.lines, cmd=cmd)

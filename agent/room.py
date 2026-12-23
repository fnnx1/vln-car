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
from agent.runtime import (FOLLOWUP_MAX_OUTPUT_TOKENS, FOLLOWUP_THINKING,
                           RETRY_MAX_OUTPUT_TOKENS, RETRY_THINKING, cloud, encode,
                           summarize, validate)

TURN_MS = {"min_ms": 300, "max_ms": 1800}
TASK_MODEL_FIELDS = ("goal", "reference_frame", "target_and_order",
                     "success_evidence", "constraints_and_unknowns")


def pixels(point_pct, size):
    return [round(v * n / 100, 3) for v, n in zip(point_pct, size, strict=True)]


def validate_model_reply(reply, ctx, task_model=None):
    """Validate action, plan, and initial or explicitly revised task interpretation."""
    if not isinstance(reply, dict):
        raise ValueError("response must be a JSON object")
    action = validate(reply, ctx, percent=True)
    route = reply.get("plan")
    fields = ("global_plan", "current_state", "remaining_plan")
    if (not isinstance(route, dict) or set(route) != set(fields)
            or not all(isinstance(v, str) and v.strip() for v in route.values())):
        raise ValueError("plan must contain exactly three nonempty strings")
    if task_model is None:
        understanding = reply.get("task_model")
        if (not isinstance(understanding, dict) or set(understanding) != set(TASK_MODEL_FIELDS)
                or not all(isinstance(v, str) and v.strip() for v in understanding.values())):
            raise ValueError("initial task_model must contain exactly five nonempty strings")
        if "task_model_update" in reply or "task_model_update_reason" in reply:
            raise ValueError("initial response must use task_model, not task_model_update")
        task_model = dict(understanding)
    else:
        if "task_model" in reply:
            raise ValueError("later responses must preserve task_model and use task_model_update")
        update = reply.get("task_model_update")
        reason = reply.get("task_model_update_reason")
        if update is None and reason is None:
            pass
        elif (isinstance(update, dict) and update
              and set(update).issubset(TASK_MODEL_FIELDS)
              and all(isinstance(v, str) and v.strip() for v in update.values())
              and isinstance(reason, str) and reason.strip()):
            task_model = dict(task_model, **update)
        else:
            raise ValueError("task_model_update requires changed fields and a nonempty reason")
    return action, route, task_model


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
        self.task_model = None
        self.references = []
        self.owner = None
        self.last_frame_received = None
        self.motion_feedback = None
        self.motion_source_seq = None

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

    def plan(self, jpg, event, state=None, motion_feedback=None):
        received = time.monotonic()
        interval = (None if self.last_frame_received is None
                    else round(received-self.last_frame_received, 3))
        self.last_frame_received = received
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
        motion = self.motion_feedback if motion_feedback is None else motion_feedback
        self.events.append(dict(
            image_id=i, board_frame_seq=(state or {}).get("seq"),
            received_at_monotonic_s=round(received, 3), dt_since_previous_s=interval,
            event=model_event(event), previous_action=self.previous, motion_feedback=motion))
        # Batch recent frames to keep the request prefix stable between trims.
        if len(self.images) > 8:
            del self.images[:3]
        ids = {1, *self.references, *(int(frame.stem) for frame in self.images)}
        if revisit and len(ids) < 12:
            ids.add(revisit[0])
        ids = sorted(ids)
        self.frames = [self.folder/f"{j:04}.png" for j in ids]
        self.retry = False
        self.ctx = dict(task=self.task, task_model=self.task_model, plan=self.route,
                        event=model_event(event), progress=progress,
                        reference_ids=self.references,
                        history=[self.events[j-1] for j in ids], current_image_id=i,
                        frame_timing_s={"received_at_monotonic_s": round(received, 3),
                                        "dt_since_previous_s": interval},
                        motion_state="STOPPED",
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
        if self.retry:
            options = dict(thinking=RETRY_THINKING, reasoning_effort=None,
                           max_tokens=RETRY_MAX_OUTPUT_TOKENS)
        elif self.task_model is None:
            options = {}  # Initial task understanding uses the larger low-effort budget.
        else:
            options = dict(thinking=FOLLOWUP_THINKING, reasoning_effort=None,
                           max_tokens=FOLLOWUP_MAX_OUTPUT_TOKENS)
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
            self.plan(data["jpg"], "任务开始", state)
        elif (data["session"] != self.owner or data.get("cancelAgent")
              or now-self.last > 1 or data.get("cmd")):
            self.end("中止 · 人工操作或相机中断")
        elif self.phase == "模型决策中" and self.future.done():
            result = self.future.result()
            choice = result["choices"][0]
            call = dict(usage=result.get("usage"), images=len(self.frames),
                        elapsed_ms=round((now-self.started)*1000),
                        finish_reason=choice.get("finish_reason"))
            self.calls.append(call)
            (self.folder/"usage.json").write_text(encode(summarize(self.calls)))
            try:
                reply = json.loads(choice["message"]["content"])
            except json.JSONDecodeError:
                content = choice["message"].get("content") or ""
                self.log("响应 JSON 无法解析", content_length=len(content), **call)
                if self.retry:
                    raise
                self.retry = True
                self.ctx["validation_error"] = (
                    "The previous response was truncated or was not valid JSON. "
                    "Return only a compact complete JSON object, with no markdown or explanation.")
                self.log("保持停车 · 关闭思考后重试一次")
                return self.request()
            try:
                a, route, task_model = validate_model_reply(reply, self.ctx, self.task_model)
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
            if self.task_model is None:
                self.log("任务理解 · " + encode(task_model))
            elif task_model != self.task_model:
                self.log("任务理解修订 · " + str(reply.get("task_model_update_reason", "")),
                         update=reply.get("task_model_update"))
            self.task_model = task_model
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
                self.motion_source_seq = None
                self.direction = "l" if a["type"] == "rotate_left" else "r"
                self.phase = "转向观察"
                self.deadline = now + a["duration_ms"] / 1000
                label = "原地左转" if self.direction == "l" else "原地右转"
                self.log(f"{label} · {a['duration_ms']} ms")
                return dict(op="turn", id=state["id"], dir=self.direction)
            if a["type"] == "move_to":
                self.motion_source_seq = state["seq"]
                x, y = a["point_pct"]
                point = pixels(a["point_pct"], self.size)
                self.log(f"选点 [{x}%, {y}%] → {point} px", pixels=point)
                self.phase = "跟踪执行"
                self.deadline = now+15
                return dict(op="target", seq=state["seq"], p=point)
            if a["type"] == "observe":
                observation_feedback = self.feedback(state, "Observation only", a, None)
                self.plan(data["jpg"], "重新观察", state, observation_feedback)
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
            self.motion_feedback = self.feedback(state, self.event, self.previous,
                                                 self.motion_source_seq)
            self.plan(data["jpg"], self.event, state, self.motion_feedback)
        self.last = now

    @staticmethod
    def feedback(state, event, action, source_seq=None):
        """Report controller/tracker outputs without presenting commands as odometry."""
        flow = state.get("ground_flow")
        if (not action or action.get("type") != "move_to" or not isinstance(flow, dict)
                or source_seq is None or flow.get("source_seq") != source_seq):
            flow = None
        selected_point = None
        if flow is not None:
            flow = flow.copy()
            measured = flow.pop("selected_point", None)
            if isinstance(measured, dict):
                selected_point = dict(
                    image_id=action.get("image_id"),
                    percent_xy=action.get("point_pct"),
                    pixel_xy=measured.get("pixel_xy"),
                    ground_cm_xy=measured.get("ground_cm_xy"))
        return dict(
            action=action, outcome=model_event(event), controller_active=bool(state.get("active")),
            tracking_steps=state.get("steps"), valid_features=state.get("valid"),
            active_target_pixel=state.get("dot"), active_target_ground_cm=state.get("xy"),
            selected_point=selected_point, ground_flow=flow, turn_command=state.get("turn"),
            final_wheel_command=state.get("wheels"), wheel_speed_measured=False,
            frame_age_ms=state.get("age"))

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

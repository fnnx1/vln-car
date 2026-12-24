"""One desktop mission. Only a stopped camera frame goes to the VLM."""
import base64
import io
import json
import math
import tempfile
import time
import unicodedata
from urllib.error import URLError
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat

from agent.prompts import ROOM as PROMPT, REVIEW, NO_PROGRESS, WAYPOINT, model_event, reminders
from agent.runtime import (THINKING, FOLLOWUP_MAX_OUTPUT_TOKENS, FOLLOWUP_THINKING,
                           RETRY_MAX_OUTPUT_TOKENS, RETRY_THINKING, cloud, encode,
                           summarize, validate)

MAX_RETRIES = 3
TURN_MS = {"min_ms": 300, "max_ms": 1800}
TASK_MODEL_FIELDS = ("goal", "reference_frame", "target_and_order",
                     "success_evidence", "constraints_and_unknowns")


def pixels(point_pct, size):
    return [round(v * n / 100, 3) for v, n in zip(point_pct, size, strict=True)]


# Only normalize free text. Protocol keys, action names and numbers stay exact.
_TEXT_SYMBOLS = str.maketrans({
    **{chr(n): "-" for n in range(0x2010, 0x2016)},
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2192": "->", "\u2190": "<-", "\u2194": "<->", "\u2212": "-",
    "\u00b0": " deg", "\u00d7": "x", "\u2248": "~", "\u2264": "<=",
    "\u2265": ">=", "\u00b1": "+/-", "\u00b7": ".", "\u2022": "-",
    "\u3002": ".", "\u3001": ",",
})


SUMMARY_FIELDS = ("evidence", "alternative", "uncertainty", "next_check")


def check_summary(value):
    if (not isinstance(value, dict) or set(value) != set(SUMMARY_FIELDS)
            or not all(isinstance(v, str) and v.strip() and v.isascii() for v in value.values())):
        raise ValueError("Expected decision_summary with English ASCII strings: " + ", ".join(SUMMARY_FIELDS))


def normalize_reply_text(reply):
    for obj, fields in (
        (reply, ("observation", "task_model_update_reason")),
        (reply.get("plan"), ("global_plan", "current_state", "remaining_plan")),
        (reply.get("task_model"), TASK_MODEL_FIELDS),
        (reply.get("task_model_update"), TASK_MODEL_FIELDS),
        (reply.get("action"), ("message",)),
        (reply.get("decision_summary"), SUMMARY_FIELDS),
    ):
        if isinstance(obj, dict):
            for field in fields:
                value = obj.get(field)
                if isinstance(value, str) and not value.isascii():
                    obj[field] = unicodedata.normalize("NFKC", value).translate(_TEXT_SYMBOLS)


def validate_model_reply(reply, ctx, task_model=None):
    """Validate action, plan, and initial or explicitly revised task interpretation."""
    if not isinstance(reply, dict):
        raise ValueError("response must be a JSON object")
    allowed = {"decision_summary", "observation", "plan", "action", "reference_ids",
               "task_model", "task_model_update", "task_model_update_reason"}
    if set(reply) - allowed:
        raise ValueError("response contains unknown fields")
    normalize_reply_text(reply)
    observation = reply.get("observation")
    if "observation" not in reply:
        raise ValueError("Missing observation: describe visible evidence")
    if not isinstance(observation, str):
        raise ValueError("observation must be a string")
    if not observation.strip():
        raise ValueError("observation is empty")
    if not observation.isascii():
        raise ValueError("observation must be nonempty English ASCII text")
    references = reply.get("reference_ids")
    if references is not None and (
            not isinstance(references, list) or any(type(i) is not int for i in references)):
        raise ValueError("reference_ids must contain only integer image IDs")
    action = validate(reply, ctx, percent=True)
    if action.get("type") == "ask_user" and not action["message"].isascii():
        raise ValueError("ask_user.message must use English ASCII text")
    route = reply.get("plan")
    fields = ("global_plan", "current_state", "remaining_plan")
    if (not isinstance(route, dict) or set(route) != set(fields)
            or not all(isinstance(v, str) and v.strip() for v in route.values())):
        raise ValueError("plan must contain exactly three nonempty strings")
    if not all(v.isascii() for v in route.values()):
        raise ValueError("plan text must use English ASCII text")
    if task_model is None:
        understanding = reply.get("task_model")
        if (not isinstance(understanding, dict) or set(understanding) != set(TASK_MODEL_FIELDS)
                or not all(isinstance(v, str) and v.strip() for v in understanding.values())):
            raise ValueError("initial task_model must contain exactly five nonempty strings")
        if not all(v.isascii() for v in understanding.values()):
            raise ValueError("task_model text must use English ASCII text")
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
            if not all(v.isascii() for v in update.values()) or not reason.isascii():
                raise ValueError("task_model_update text must use English ASCII text")
            task_model = dict(task_model, **update)
        else:
            raise ValueError("task_model_update requires changed fields and a nonempty reason")
    if ctx.get("summary_required") or "decision_summary" in reply:
        check_summary(reply.get("decision_summary"))
    return action, route, task_model


def summarize_move(action, motion, event, result_id):
    selected = (motion or {}).get("selected_point") or {}
    flow = (motion or {}).get("ground_flow") or {}
    status = ("REACHED" if event == WAYPOINT else
              "STALLED" if event.startswith(NO_PROGRESS) else "UNCONFIRMED")
    measured = selected.get("pixel_xy")
    result = dict(source_image_id=action["image_id"], result_image_id=result_id,
                  status=status, event=event, requested_pct=action["point_pct"],
                  reported_pixel=measured, target_cm_xy=selected.get("ground_cm_xy"),
                  estimated_net_cm=None, latest_fit_valid=flow.get("latest_valid"))
    x, y = flow.get("right_cm"), flow.get("forward_cm")
    if x is not None and y is not None:
        result.update(estimated_net_cm=round(math.hypot(x, y), 2),
                      estimated_right_cm=round(x, 2), estimated_forward_cm=round(y, 2))
    return result


def mark_selection(path, summary):
    with Image.open(path) as original:
        image = original.convert("RGB")
    point = summary["reported_pixel"] or pixels(summary["requested_pct"], image.size)
    x, y = map(round, point)
    draw = ImageDraw.Draw(image)
    draw.ellipse((x-6, y-6, x+6, y+6), fill="red", outline="white", width=2)
    draw.text((4, 3), f"#{summary['source_image_id']} -> #{summary['result_image_id']} "
              + summary["status"], fill="white", stroke_width=2, stroke_fill="black")
    marked = path.with_suffix(".marked.png")
    image.save(marked)
    return marked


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
            self.stalls = self.stalls + 1 if model_event(event) == NO_PROGRESS else 0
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


def review_trigger(progress, image_id, last_review):
    # Leave two ordinary decisions between automatic reviews.
    if image_id - last_review < 3:
        return None
    if progress["stalled_moves"] >= 2:
        return "Repeated stalled approaches"
    if progress["possible_view_revisit"]:
        return "Possible return to an earlier view"
    if progress["consecutive_rotations"] >= 3:
        return "Repeated turns without a new waypoint"
    return None


class Mission:
    def __init__(self, key):
        self.key = key
        self.folder = Path(tempfile.mkdtemp(prefix="room-", dir=Path(__file__).resolve().parents[1]/"runs"))
        print(self.folder.resolve(), flush=True)
        self.pool = ThreadPoolExecutor(1)
        self.phase = "Waiting"
        self.lines, self.events, self.images, self.calls = [], [], [], []
        self.last_review = 0
        self.dialogue = []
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
        self.phase = "Finished"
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
            self.log(f"Possible repeated view: images {revisit[0]} and {i}")
        if progress["consecutive_rotations"] >= 3:
            self.log(f"{self.progress.turns} consecutive turns; reconsidering the route")
        self.images.append(path)
        motion = self.motion_feedback if motion_feedback is None else motion_feedback
        self.events.append(dict(
            image_id=i, board_frame_seq=(state or {}).get("seq"),
            received_at_monotonic_s=round(received, 3), dt_since_previous_s=interval,
            event=model_event(event), previous_action=self.previous, motion_feedback=motion))
        if i > 1 and (self.previous or {}).get("type") == "move_to":
            summary = summarize_move(self.previous, motion, model_event(event), i)
            self.events[-1]["motion_summary"] = summary
            source = summary["source_image_id"] - 1
            self.images[source] = mark_selection(self.images[source], summary)
            self.log(f"Move #{source+1} -> #{i}: {summary['status']} | "
                     f"estimated net cm: {summary['estimated_net_cm']}")
        failures = [e["motion_summary"] for e in self.events
                    if "motion_summary" in e and e["motion_summary"]["status"] != "REACHED"]
        ids = list(range(1, i + 1))
        self.timeout_retried = False
        self.frames = self.images.copy()
        self.retry = False
        self.ctx = dict(task=self.task, task_model=self.task_model, plan=self.route,
                        event=model_event(event), progress=progress, failure_memory=failures,
                        reference_ids=self.references,
                        history=self.events.copy(), current_image_id=i,
                        frame_timing_s={"received_at_monotonic_s": round(received, 3),
                                        "dt_since_previous_s": interval},
                        motion_state="STOPPED",
                        image_ids=ids, capabilities=dict(move_to=True, finish=True,
                                                                      rotate_left=TURN_MS, rotate_right=TURN_MS,
                                                                      observe=True, ask_user=True))
        if self.task_model is not None:
            reason = review_trigger(progress, i, self.last_review)
            if reason:
                self.last_review = i
                self.ctx["route_review"] = reason
                self.log("Thinking enabled automatically: " + reason)
            else:
                self.ctx["capabilities"]["request_analysis"] = True
        notes = reminders(progress, event)
        if notes:
            self.ctx["reminders"] = notes
        self.log(f"#{i:02}  Stopped for observation: {model_event(event)}", context=self.ctx)
        self.request()

    def turn_parts(self):
        ctx = self.ctx
        if "analysis_question" in ctx:
            # Same view as the provisional decision. Only permissions and question change.
            return [{k: ctx[k] for k in ("current_image_id", "analysis_question",
                    "capabilities", "validation_errors", "correction", "independent_review", "summary_required") if k in ctx}]
        i = ctx["current_image_id"]
        parts = [{"task": self.task}] if i == 1 else []
        event = ctx["history"][-1]
        if "motion_summary" in event:
            source = event["motion_summary"]["source_image_id"]
            parts.extend([{"marked_copy_of_image_id": source}, self.frames[source-1]])
        parts.extend([event, self.folder/f"{i:04}.png",
                      {k: v for k, v in ctx.items() if k not in ("task", "history", "image_ids")}])
        return parts

    def request(self):
        self.phase = "Deciding"
        self.started = time.monotonic()
        reviewing = "analysis_question" in self.ctx or "route_review" in self.ctx
        self.independent = reviewing and "independent_review" not in self.ctx
        if self.independent:
            # Reopen originals. self.frames contains marked copies after move_to.
            parts = [{"task": self.task}]
            for event in self.ctx["history"]:
                parts.extend([event, self.folder/f"{event['image_id']:04}.png"])
            self.pending_parts = parts
            self.log("Independent review: original frames and motion only")
            payload = {"_independent": True, "_dialogue": [(parts, None)]}
            self.future = self.pool.submit(cloud, self.key, payload, [], system=REVIEW,
                                           thinking=FOLLOWUP_THINKING, reasoning_effort=None,
                                           max_tokens=FOLLOWUP_MAX_OUTPUT_TOKENS)
            return
        self.ctx["summary_required"] = reviewing or self.task_model is None
        if self.retry:
            options = dict(thinking=RETRY_THINKING, reasoning_effort=None,
                           max_tokens=RETRY_MAX_OUTPUT_TOKENS)
        elif "analysis_question" in self.ctx or "route_review" in self.ctx:
            options = dict(thinking=THINKING, reasoning_effort=None)
        elif self.task_model is None:
            options = {}  # Initial task understanding uses the larger low-effort budget.
        else:
            options = dict(thinking=FOLLOWUP_THINKING, reasoning_effort=None,
                           max_tokens=FOLLOWUP_MAX_OUTPUT_TOKENS)
        self.pending_parts = self.turn_parts()
        payload = dict(self.ctx, _dialogue=[*self.dialogue, (self.pending_parts, None)])
        self.future = self.pool.submit(cloud, self.key, payload, self.frames.copy(),
                                       system=PROMPT, **options)

    def retry_response(self, error, call):
        errors = [*self.ctx.get("validation_errors", []), error]
        self.log(f"Response validation failed: {error}", validation_errors=errors, **call)
        if len(errors) > MAX_RETRIES:
            return self.end("Stopped: response retry limit reached. No action executed.")
        self.retry = True
        self.ctx = dict(self.ctx, validation_errors=errors, correction=(
            "The robot remains stopped. Fix all listed errors together. Return one complete "
            "JSON object with observation (nonempty ASCII English), plan (global_plan, "
            "current_state, remaining_plan as strings) and one authorized action object. "
            + ("Include task_model with these nonempty string fields: "
               + ", ".join(TASK_MODEL_FIELDS) if self.task_model is None
               else "Preserve the existing task_model without re-emitting it.")))
        self.log(f"Staying stopped. Retrying response {len(errors)}/{MAX_RETRIES}")
        self.request()

    def tick(self, data, state):
        now = time.monotonic()
        if self.phase == "Finished":
            return
        if not self.owner:
            if not data.get("startAgent"):
                return
            self.owner = data["session"]
            self.task = data["task"].strip()
            self.log("Task: " + self.task, system=PROMPT)
            self.plan(data["jpg"], "Task started", state)
        elif (data["session"] != self.owner or data.get("cancelAgent")
              or now-self.last > 1 or data.get("cmd")):
            self.end("Aborted: manual input or camera interruption")
        elif self.phase == "Deciding" and self.future.done():
            try:
                result = self.future.result()
            except OSError as exc:
                timed_out = isinstance(exc.reason if isinstance(exc, URLError) else exc, TimeoutError)
                if not self.independent and not timed_out:
                    raise
                if self.independent:
                    self.log("Independent review unavailable: " + type(exc).__name__)
                result = {"choices": [{"message": {}, "finish_reason":
                                       "timeout" if timed_out else "unavailable"}]}
            choice = result["choices"][0]
            call = dict(usage=result.get("usage"), review=self.ctx.get("route_review") or self.ctx.get("analysis_question"), images=sum(isinstance(p, Path) for parts, _ in self.dialogue
                                    for p in parts) + sum(isinstance(p, Path) for p in self.pending_parts),
                        elapsed_ms=round((now-self.started)*1000),
                        finish_reason=choice.get("finish_reason"))
            if self.independent:
                call.update(images=len(self.ctx["history"]), review="Independent assessment")
            self.calls.append(call)
            (self.folder/"usage.json").write_text(encode(summarize(self.calls)))
            if not self.independent and call["finish_reason"] == "timeout":
                self.log("Model request timed out while stopped", **call)
                if self.timeout_retried:
                    return self.end("Stopped: model timed out again. No action executed.")
                self.timeout_retried = True
                self.retry = True
                self.log("Staying stopped. Retrying once without thinking on the same view.")
                return self.request()
            if self.independent:
                try:
                    assessment = json.loads(choice["message"].get("content") or "")
                    normalize_reply_text({"decision_summary": assessment})
                    check_summary(assessment)
                except (ValueError, TypeError):
                    assessment = None
                self.ctx = dict(self.ctx, independent_review=assessment)
                self.log("Independent review: " + (encode(assessment) if assessment else
                         "invalid report discarded"), independent_review=assessment, **call)
                return self.request()
            try:
                reply = json.loads(choice["message"].get("content") or "")
                a, route, task_model = validate_model_reply(reply, self.ctx, self.task_model)
            except json.JSONDecodeError as exc:
                return self.retry_response(f"Invalid JSON at character {exc.pos}: {exc.msg}", call)
            except (ValueError, TypeError, KeyError) as exc:
                return self.retry_response(str(exc), call)
            self.dialogue.append((self.pending_parts, reply))
            if a["type"] == "request_analysis":
                # Keep the fast pass provisional. Only the final decision commits memory.
                self.last_review = self.ctx["current_image_id"]
                caps = self.ctx["capabilities"].copy()
                del caps["request_analysis"]
                self.retry = False
                self.ctx = dict(self.ctx, capabilities=caps, analysis_question=reply["observation"])
                self.ctx.pop("validation_errors", None)
                self.ctx.pop("correction", None)
                self.log("Thinking enabled: " + reply["observation"], reply=reply, **call)
                return self.request()
            if self.task_model is None:
                self.log("Task understanding: " + encode(task_model))
            elif task_model != self.task_model:
                self.log("Task understanding updated: " + str(reply.get("task_model_update_reason", "")),
                         update=reply.get("task_model_update"))
            self.task_model = task_model
            self.retry = False
            self.ctx = {k: v for k, v in self.ctx.items() if k not in ("validation_errors", "correction")}
            self.log(f"{reply['observation']} | {call['elapsed_ms']} ms | {summarize([call])['total_tokens']} tokens",
                     reply=reply, **call)
            if "decision_summary" in reply:
                self.log("Decision summary: " + encode(reply["decision_summary"]))
            if not self.route or route["global_plan"] != self.route["global_plan"]:
                self.log("Route: " + route["global_plan"])
            refs = reply.get("reference_ids")
            if isinstance(refs, list):
                self.references = sorted({j for j in refs[:3] if type(j) is int
                                          and j != 1 and j in self.ctx["image_ids"]})
            self.route = route
            self.log("State: " + route["current_state"])
            self.log("Remaining: " + route["remaining_plan"])
            self.previous = a
            if a["type"] in ("rotate_left", "rotate_right"):
                self.motion_source_seq = None
                self.direction = "l" if a["type"] == "rotate_left" else "r"
                self.phase = "Inspecting turn"
                self.deadline = now + a["duration_ms"] / 1000
                label = "Rotate left" if self.direction == "l" else "Rotate right"
                self.log(f"{label} | {a['duration_ms']} ms")
                return dict(op="turn", id=state["id"], dir=self.direction)
            if a["type"] == "move_to":
                self.motion_source_seq = state["seq"]
                x, y = a["point_pct"]
                point = pixels(a["point_pct"], self.size)
                self.log(f"Selected floor point [{x}%, {y}%] -> {point} px", pixels=point)
                self.phase = "Moving"
                self.deadline = now+15
                return dict(op="target", seq=state["seq"], p=point)
            if a["type"] == "observe":
                observation_feedback = self.feedback(state, "Observation only", a, None)
                self.plan(data["jpg"], "Observation refresh", state, observation_feedback)
            else:
                self.end(a.get("message", "Model declared task complete (finish)"))
        elif self.phase == "Inspecting turn":
            if not state["error"] and state["turn"] == self.direction and now < self.deadline:
                return dict(op="hold", id=state["id"], tick=state["seq"])
            self.event = state["error"] or ("Rotation ended; heading change is unconfirmed" if state["active"] else state["msg"])
            self.log(model_event(self.event), floor=state)
            self.phase = "Stopping"
            self.after = now + .6
            return dict(op="stop")
        elif self.phase == "Moving":
            if state["error"] or not state["xy"] or now >= self.deadline:
                self.event = "Step timeout" if now >= self.deadline else state["error"] or state["msg"]
                self.log(f"{model_event(self.event)} | {state['steps']} steps", floor=state)
                self.phase = "Stopping"
                self.after = now+.6
                return dict(op="stop")
            if state["valid"] >= 8:
                return dict(op="hold", id=state["id"], tick=state["seq"])
        elif self.phase == "Stopping" and now >= self.after and not state["active"]:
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
            self.end(f"Emergency stop: {type(exc).__name__} {getattr(exc,'code','')}")
            cmd = None
        self.last = time.monotonic()
        if self.phase == "Finished" and state["active"]:
            cmd = dict(op="stop")
        state["agent"] = dict(phase=self.phase, lines=self.lines, cmd=cmd)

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

from agent.prompts import (
    ROOM as PROMPT,
    REVIEW,
    NO_PROGRESS,
    WAYPOINT,
    model_event,
    reminders,
)
from agent.runtime import cloud, encode, summarize, validate

MAX_RETRIES = 3
TURN_MS = {"min_ms": 300, "max_ms": 1800}
TASK_MODEL_FIELDS = (
    "goal",
    "reference_frame",
    "target_and_order",
    "success_evidence",
    "constraints_and_unknowns",
)


def pixels(point_pct, size):
    return [round(v * n / 100, 3) for v, n in zip(point_pct, size, strict=True)]


# Only normalize free text. Protocol keys, action names and numbers stay exact.
_TEXT_SYMBOLS = str.maketrans(
    {
        **{chr(n): "-" for n in range(0x2010, 0x2016)},
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2192": "->",
        "\u2190": "<-",
        "\u2194": "<->",
        "\u2212": "-",
        "\u00b0": " deg",
        "\u00d7": "x",
        "\u2248": "~",
        "\u2264": "<=",
        "\u2265": ">=",
        "\u00b1": "+/-",
        "\u00b7": ".",
        "\u2022": "-",
        "\u3002": ".",
        "\u3001": ",",
    }
)


REPLY_GUIDES = json.loads(Path(__file__).with_name("reply_guides.json").read_text())
CLEARANCE_DOUBTS = (
    Path(__file__).with_name("clearance_doubts.txt").read_text().splitlines()
)
SUMMARY_FIELDS = ("evidence", "alternative", "uncertainty", "next_check")


def check_summary(value):
    if (
        not isinstance(value, dict)
        or set(value) != set(SUMMARY_FIELDS)
        or not all(
            isinstance(v, str) and v.strip() and v.isascii() for v in value.values()
        )
    ):
        raise ValueError(
            "Expected decision_summary with English ASCII strings: "
            + ", ".join(SUMMARY_FIELDS)
        )


def normalize_reply_text(reply):
    for obj, fields in (
        (reply, ("observation", "task_model_update_reason")),
        (reply.get("plan_update"), ("global_plan", "current_state", "remaining_plan")),
        (reply.get("plan"), ("global_plan", "current_state", "remaining_plan")),
        (reply.get("task_model"), TASK_MODEL_FIELDS),
        (reply.get("task_model_update"), TASK_MODEL_FIELDS),
        (reply.get("action"), ("message",)),
        (reply.get("turn_clearance"), ("sides", "rear")),
        (reply.get("decision_summary"), SUMMARY_FIELDS),
    ):
        if isinstance(obj, dict):
            for field in fields:
                value = obj.get(field)
                if isinstance(value, str) and not value.isascii():
                    obj[field] = unicodedata.normalize("NFKC", value).translate(
                        _TEXT_SYMBOLS
                    )


def disputed_clearance(reply):
    action, clearance = reply.get("action"), reply.get("turn_clearance")
    if (
        not isinstance(action, dict)
        or action.get("type") not in ("rotate_left", "rotate_right", "scan_clockwise")
        or not isinstance(clearance, dict)
    ):
        return False
    for key in ("sides", "rear"):
        claim = clearance.get(key)
        if isinstance(claim, str) and any(
            word in claim.lower() for word in CLEARANCE_DOUBTS if word
        ):
            return True
    return False


def validate_model_reply(reply, ctx, task_model=None):
    """Validate action, plan, and initial or explicitly revised task interpretation."""
    if not isinstance(reply, dict):
        raise ValueError("response must be a JSON object")
    allowed = {
        "turn_clearance",
        "localized",
        "decision_summary",
        "observation",
        "plan",
        "plan_update",
        "action",
        "reference_ids",
        "task_model",
        "task_model_update",
        "task_model_update_reason",
    }
    if "full_plan" in reply:
        raise ValueError("Use plan, not full_plan")
    if set(reply) - allowed:
        raise ValueError("response contains unknown fields")
    normalize_reply_text(reply)
    if disputed_clearance(reply):
        raise ValueError(
            "Turn clearance is in doubt. Stay stopped. Use request_analysis if available or ask_user."
        )
    observation = reply.get("observation")
    initial = ctx.get("plan") is None
    action = validate(reply, ctx, percent=True)
    if (
        initial
        or ctx.get("previously_uncertain")
        or "observation" in reply
        or action["type"]
        in (
            "request_analysis",
            "finish",
            "rotate_left",
            "rotate_right",
            "scan_clockwise",
        )
    ):
        if (
            not isinstance(observation, str)
            or not observation.strip()
            or not observation.isascii()
        ):
            raise ValueError("observation must be nonempty English ASCII text")
    references = reply.get("reference_ids")
    if "reference_ids" in reply and (
        not isinstance(references, list)
        or len(references) > 3
        or any(
            type(i) is not int or not 1 <= i <= ctx["current_image_id"]
            for i in references
        )
    ):
        raise ValueError(
            "reference_ids must contain up to three observed integer image IDs"
        )
    if action.get("type") == "ask_user" and not action["message"].isascii():
        raise ValueError("ask_user.message must use English ASCII text")
    route = reply.get("plan", ctx.get("plan"))
    if "plan_update" in reply:
        patch = reply["plan_update"]
        if initial or "plan" in reply or not isinstance(patch, dict) or not patch:
            raise ValueError("Invalid plan_update or conflicting plan")
        route = {**route, **patch}
    fields = ("global_plan", "current_state", "remaining_plan")
    if (
        not isinstance(route, dict)
        or set(route) != set(fields)
        or not all(isinstance(v, str) and v.strip() for v in route.values())
    ):
        raise ValueError("plan must contain exactly three nonempty strings")
    if not all(v.isascii() for v in route.values()):
        raise ValueError("plan text must use English ASCII text")
    state_supplied = "plan" in reply or "current_state" in reply.get("plan_update", {})
    if (state_supplied or "localized" in reply) and type(
        reply.get("localized")
    ) is not bool:
        raise ValueError(
            "Include top-level localized (true or false) with current_state. "
            "If unsure what you passed or which way you face, set false."
        )
    if (
        ctx.get("recovery_only")
        and action["type"] != "request_analysis"
        and reply.get("localized") is not False
    ):
        raise ValueError("Keep localized=false until a new view.")
    if reply.get("localized") is False and action["type"] not in (
        "rotate_left",
        "rotate_right",
        "scan_clockwise",
        "ask_user",
        "request_analysis",
    ):
        raise ValueError(
            "Location uncertain. Keep localized=false. Rotate toward a known landmark "
            "if safe, otherwise stay stopped and request analysis or help."
        )
    state_required = (
        ctx.get("state_update_required")
        or ctx.get("previously_uncertain")
        or "localized" in reply
    )
    if action["type"] == "finish" or (
        state_required and action["type"] != "request_analysis"
    ):
        if not state_supplied:
            raise ValueError(
                "Explicitly supply plan_update.current_state or current_state in a complete plan"
            )
    if action["type"] == "finish" and route["remaining_plan"] != "None":
        raise ValueError("Set remaining_plan to None at finish")
    if action["type"] in ("rotate_left", "rotate_right", "scan_clockwise"):
        clearance = reply.get("turn_clearance")
        if (
            not isinstance(clearance, dict)
            or set(clearance) != {"sides", "rear"}
            or not all(
                isinstance(v, str) and v.strip() and v.isascii()
                for v in clearance.values()
            )
        ):
            raise ValueError(
                "For rotation supply top-level turn_clearance with sides and rear evidence "
                "as two strings. If either is unknown, stay stopped, request analysis or ask for help."
            )
    elif "turn_clearance" in reply:
        raise ValueError("Omit turn_clearance unless rotating")
    if task_model is None:
        understanding = reply.get("task_model")
        if (
            not isinstance(understanding, dict)
            or set(understanding) != set(TASK_MODEL_FIELDS)
            or not all(isinstance(v, str) and v.strip() for v in understanding.values())
        ):
            raise ValueError(
                "initial task_model must contain exactly five nonempty strings"
            )
        if not all(v.isascii() for v in understanding.values()):
            raise ValueError("task_model text must use English ASCII text")
        if "task_model_update" in reply or "task_model_update_reason" in reply:
            raise ValueError(
                "initial response must use task_model, not task_model_update"
            )
        task_model = dict(understanding)
    else:
        if "task_model" in reply:
            raise ValueError(
                "later responses must preserve task_model and use task_model_update"
            )
        update = reply.get("task_model_update")
        reason = reply.get("task_model_update_reason")
        if update is None and reason is None:
            pass
        elif (
            isinstance(update, dict)
            and update
            and set(update).issubset(TASK_MODEL_FIELDS)
            and all(isinstance(v, str) and v.strip() for v in update.values())
            and isinstance(reason, str)
            and reason.strip()
        ):
            if not all(v.isascii() for v in update.values()) or not reason.isascii():
                raise ValueError("task_model_update text must use English ASCII text")
            task_model = dict(task_model, **update)
        else:
            raise ValueError(
                "task_model_update requires changed fields and a nonempty reason"
            )
    if ctx.get("summary_required") or "decision_summary" in reply:
        check_summary(reply.get("decision_summary"))
    return action, route, task_model


def summarize_move(action, motion, event, result_id):
    selected = (motion or {}).get("selected_point") or {}
    flow = (motion or {}).get("ground_flow") or {}
    status = (
        "REACHED"
        if event == WAYPOINT
        else "STALLED"
        if event.startswith(NO_PROGRESS)
        else "UNCONFIRMED"
    )
    measured = selected.get("pixel_xy")
    result = dict(
        source_image_id=action["image_id"],
        result_image_id=result_id,
        status=status,
        event=event,
        requested_pct=action["point_pct"],
        reported_pixel=measured,
        target_cm_xy=selected.get("ground_cm_xy"),
        estimated_net_cm=None,
        latest_fit_valid=flow.get("latest_valid"),
    )
    x, y = flow.get("right_cm"), flow.get("forward_cm")
    if x is not None and y is not None:
        result.update(
            estimated_net_cm=round(math.hypot(x, y), 2),
            estimated_right_cm=round(x, 2),
            estimated_forward_cm=round(y, 2),
        )
    return result


def visual_event(text):
    if text == WAYPOINT:
        return "Local waypoint reached"
    if text and text.startswith(NO_PROGRESS):
        return NO_PROGRESS
    if text and " cm" in text:
        return "Check the selected floor point and the latest view"
    return text


def visual_waypoint(summary):
    return {
        key: summary[key]
        for key in ("source_image_id", "result_image_id", "status", "requested_pct")
    }


def visual_frame(event):
    # Offline comparison retains raw feedback locally, as in Rust.
    frame = dict(
        image_id=event["image_id"],
        event=visual_event(event.get("event")),
        previous_action=event.get("previous_action"),
    )
    if "motion_summary" in event:
        frame["motion_summary"] = visual_waypoint(event["motion_summary"])
    return frame


def mark_selection(path, summary):
    with Image.open(path) as original:
        image = original.convert("RGB")
    point = summary["reported_pixel"] or pixels(summary["requested_pct"], image.size)
    x, y = map(round, point)
    draw = ImageDraw.Draw(image)
    draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill="red", outline="white", width=2)
    draw.text(
        (4, 3),
        f"#{summary['source_image_id']} -> #{summary['result_image_id']} "
        + summary["status"],
        fill="white",
        stroke_width=2,
        stroke_fill="black",
    )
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
        view = frame.convert("RGB").resize((64, 36)).crop((0, 0, 64, 32))
        best, match = 12, None
        if turning and max(ImageStat.Stat(view).stddev) > 18:
            center = view.crop((8, 0, 56, 32))
            for j, old in self.views.items():
                if i - j < 3:
                    continue
                for x in range(17):
                    diff = ImageChops.difference(center, old.crop((x, 0, x + 48, 32)))
                    error = sum(ImageStat.Stat(diff).mean) / 3
                    if error < best:
                        best, match = error, j
        self.views[i] = view
        if len(self.views) > 48:
            del self.views[next(iter(self.views))]
        return dict(
            consecutive_rotations=self.turns,
            stalled_moves=self.stalls,
            consecutive_refreshes=self.refreshes,
            steps_since_move_request=self.steps,
            last_move_result=self.last_result,
            possible_view_revisit=[match, i] if match else [],
        )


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


def mission_prefix(task):
    parts = [{"task": task}]
    for name, label in (
        ("camera", "Exterior and front camera"),
        ("top", "Top view and body offsets"),
        ("side", "Side view and ground blind area"),
    ):
        parts.extend(
            [
                {"vehicle_reference": label},
                Path(__file__).with_name(f"vehicle_{name}.png"),
            ]
        )
    return parts


class Mission:
    def __init__(self, key):
        self.key = key
        root = Path(__file__).resolve().parents[1] / "runs/experiments/navigation"
        root.mkdir(parents=True, exist_ok=True)
        self.folder = Path(tempfile.mkdtemp(prefix="room-", dir=root))
        print(self.folder.resolve(), flush=True)
        self.pool = ThreadPoolExecutor(1)
        self.phase = "Waiting"
        self.lines, self.events, self.images, self.calls = [], [], [], []
        self.last_review = 0
        self.dialogue = []
        self.progress = Progress()
        self.previous = None
        self.uncertain = False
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
        with (self.folder / "history.jsonl").open("a", encoding="utf8") as f:
            print(encode(dict(line=line, **data)), file=f)

    def end(self, msg):
        self.phase = "Finished"
        self.log(msg)
        self.key = None
        self.pool.shutdown(wait=False, cancel_futures=True)

    def plan(self, jpg, event, state=None, motion_feedback=None):
        received = time.monotonic()
        interval = (
            None
            if self.last_frame_received is None
            else round(received - self.last_frame_received, 3)
        )
        self.last_frame_received = received
        i = len(self.events) + 1
        path = self.folder / f"{i:04}.png"
        with Image.open(io.BytesIO(base64.b64decode(jpg))) as frame:
            self.size = frame.size
            upright = frame.rotate(180)
            upright.save(path)
            progress = self.progress.update(i, upright, self.previous, event)
        revisit = progress["possible_view_revisit"]
        if revisit:
            self.log(f"Possible repeated view: images {revisit[0]} and {i}")
        if progress["consecutive_rotations"] >= 3:
            self.log(
                f"{self.progress.turns} consecutive turns; reconsidering the route"
            )
        self.images.append(path)
        motion = self.motion_feedback if motion_feedback is None else motion_feedback
        self.events.append(
            dict(
                image_id=i,
                board_frame_seq=(state or {}).get("seq"),
                received_at_monotonic_s=round(received, 3),
                dt_since_previous_s=interval,
                event=model_event(event),
                previous_action=self.previous,
                motion_feedback=motion,
            )
        )
        if i > 1 and (self.previous or {}).get("type") == "move_to":
            summary = summarize_move(self.previous, motion, model_event(event), i)
            self.events[-1]["motion_summary"] = summary
            source = summary["source_image_id"] - 1
            self.images[source] = mark_selection(self.images[source], summary)
            self.log(
                f"Move #{source + 1} -> #{i}: {summary['status']} | "
                f"estimated net cm: {summary['estimated_net_cm']}"
            )
        failures = [
            e["motion_summary"]
            for e in self.events
            if "motion_summary" in e and e["motion_summary"]["status"] != "REACHED"
        ]
        ids = list(range(1, i + 1))
        self.frames = self.images.copy()
        self.ctx = dict(
            task=self.task,
            task_model=self.task_model,
            plan=self.route,
            event=model_event(event),
            progress=progress,
            failure_memory=failures,
            reference_ids=self.references,
            history=self.events.copy(),
            current_image_id=i,
            frame_timing_s={
                "received_at_monotonic_s": round(received, 3),
                "dt_since_previous_s": interval,
            },
            motion_state="STOPPED",
            image_ids=ids,
            capabilities=dict(
                move_to=True,
                finish=True,
                rotate_left=TURN_MS,
                rotate_right=TURN_MS,
                observe=True,
                ask_user=True,
            ),
        )
        if self.task_model is not None:
            reason = review_trigger(progress, i, self.last_review)
            if reason:
                self.last_review = i
                self.ctx["route_review"] = reason
                self.log("Automatic review: " + reason)
            else:
                self.ctx["capabilities"]["request_analysis"] = True
        previous_type = (self.previous or {}).get("type")
        rotated = previous_type in ("rotate_left", "rotate_right")
        if self.uncertain:
            self.ctx["previously_uncertain"] = True
        self.ctx["state_update_required"] = i > 1 and (
            "route_review" in self.ctx
            or self.uncertain
            or rotated
            or self.events[-1].get("motion_summary", {}).get("status")
            in ("STALLED", "UNCONFIRMED")
        )
        notes = reminders(progress, event)
        if previous_type == "move_to":
            notes.append(
                "Before claiming passage, match the same edges and floor contacts across views. Check both rear corners. If unsure, seek a safe confirming view."
            )
        elif rotated:
            notes.append(
                "Compare overlapping landmarks with the pre-turn view. Record any correction. If still uncertain, name the new evidence another safe turn would reveal."
            )
        if notes:
            self.ctx["reminders"] = notes
        self.log(
            f"#{i:02}  Stopped for observation: {model_event(event)}", context=self.ctx
        )
        self.request()

    def turn_parts(self):
        ctx = self.ctx
        if "analysis_question" in ctx:
            # Same view as the provisional decision. Only permissions and question change.
            return [
                {
                    k: ctx[k]
                    for k in (
                        "current_image_id",
                        "analysis_question",
                        "capabilities",
                        "validation_errors",
                        "correction",
                        "independent_review",
                        "summary_required",
                        "state_update_required",
                        "previously_uncertain",
                        "recovery_only",
                        "reply_guide",
                    )
                    if k in ctx
                }
            ]
        i = ctx["current_image_id"]
        parts = mission_prefix(self.task) if i == 1 else []
        event = visual_frame(ctx["history"][-1])
        if "motion_summary" in event:
            source = event["motion_summary"]["source_image_id"]
            parts.extend([{"marked_copy_of_image_id": source}, self.frames[source - 1]])
        context = {
            k: v
            for k, v in ctx.items()
            if k not in ("task", "history", "image_ids", "frame_timing_s")
        }
        context["event"] = event["event"]
        context["progress"] = dict(
            ctx["progress"],
            last_move_result=visual_event(ctx["progress"]["last_move_result"]),
        )
        context["failure_memory"] = [visual_waypoint(m) for m in ctx["failure_memory"]]
        parts.extend([event, self.folder / f"{i:04}.png", context])
        return parts

    def request(self):
        self.phase = "Deciding"
        self.started = time.monotonic()
        reviewing = "analysis_question" in self.ctx or "route_review" in self.ctx
        self.independent = reviewing and "independent_review" not in self.ctx
        if self.independent:
            # Reopen originals. self.frames contains marked copies after move_to.
            parts = mission_prefix(self.task)
            for event in self.ctx["history"]:
                parts.extend(
                    [visual_frame(event), self.folder / f"{event['image_id']:04}.png"]
                )
            self.pending_parts = parts
            self.log("Independent review: original frames and motion only")
            payload = {"_independent": True, "_dialogue": [(parts, None)]}
            self.future = self.pool.submit(cloud, self.key, payload, [], system=REVIEW)
            return
        self.ctx["summary_required"] = reviewing or self.task_model is None
        guide = (
            "initial"
            if self.task_model is None
            else "review"
            if reviewing
            else "reassess"
            if self.ctx.get("state_update_required")
            else "routine"
        )
        self.ctx["reply_guide"] = REPLY_GUIDES[guide]
        caps = self.ctx.get("capabilities", {})
        if caps and caps.keys() <= {"request_analysis", "ask_user"}:
            self.ctx["reply_guide"] = dict(
                REPLY_GUIDES[guide],
                instruction=(
                    "Stay stopped. Request analysis if available or ask for help. Omit turn_clearance."
                ),
            )
        elif self.ctx.get("recovery_only"):
            self.ctx["reply_guide"] = dict(
                REPLY_GUIDES[guide], recovery=REPLY_GUIDES["recovery"]
            )
        self.pending_parts = self.turn_parts()
        payload = dict(self.ctx, _dialogue=[*self.dialogue, (self.pending_parts, None)])
        self.future = self.pool.submit(
            cloud, self.key, payload, self.frames.copy(), system=PROMPT
        )

    def retry_response(self, error, call):
        errors = [*self.ctx.get("validation_errors", []), error]
        self.log(
            f"Response validation failed: {error}", validation_errors=errors, **call
        )
        if len(errors) > MAX_RETRIES:
            return self.end(
                "Stopped: response retry limit reached. No action executed."
            )
        self.ctx = dict(
            self.ctx,
            validation_errors=errors,
            correction=(
                "The robot remains stopped. Fix all listed errors together. Return one complete "
                "JSON object with one authorized action. Initially include observation and plan (global_plan, "
                "current_state, remaining_plan as strings). Later follow state_update_required and summary_required. "
                + (
                    "Include task_model with these nonempty string fields: "
                    + ", ".join(TASK_MODEL_FIELDS)
                    if self.task_model is None
                    else "Preserve the existing task_model without re-emitting it."
                )
            ),
        )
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
        elif (
            data["session"] != self.owner
            or data.get("cancelAgent")
            or now - self.last > 1
            or data.get("cmd")
        ):
            self.end("Aborted: manual input or camera interruption")
        elif self.phase == "Deciding" and self.future.done():
            try:
                result = self.future.result()
            except OSError as exc:
                timed_out = isinstance(
                    exc.reason if isinstance(exc, URLError) else exc, TimeoutError
                )
                if not self.independent and not timed_out:
                    raise
                if self.independent:
                    self.log("Independent review unavailable: " + type(exc).__name__)
                result = {
                    "choices": [
                        {
                            "message": {},
                            "finish_reason": "timeout" if timed_out else "unavailable",
                        }
                    ]
                }
            choice = result["choices"][0]
            call = dict(
                usage=result.get("usage"),
                review=self.ctx.get("route_review")
                or self.ctx.get("analysis_question"),
                images=sum(
                    isinstance(p, Path) for parts, _ in self.dialogue for p in parts
                )
                + sum(isinstance(p, Path) for p in self.pending_parts),
                elapsed_ms=round((now - self.started) * 1000),
                finish_reason=choice.get("finish_reason"),
            )
            if self.independent:
                call.update(
                    images=len(self.ctx["history"]) + 1, review="Independent assessment"
                )
            self.calls.append(call)
            (self.folder / "usage.json").write_text(encode(summarize(self.calls)))
            if not self.independent and call["finish_reason"] == "timeout":
                self.log("Model request timed out while stopped", **call)
                return self.end("Stopped: network timeout. No action executed.")
            if self.independent:
                try:
                    assessment = json.loads(choice["message"].get("content") or "")
                    normalize_reply_text({"decision_summary": assessment})
                    check_summary(assessment)
                except (ValueError, TypeError):
                    assessment = None
                self.ctx = dict(self.ctx, independent_review=assessment)
                self.log(
                    "Independent review: "
                    + (
                        encode(assessment) if assessment else "invalid report discarded"
                    ),
                    independent_review=assessment,
                    **call,
                )
                return self.request()
            reply = None
            try:
                reply = json.loads(choice["message"].get("content") or "")
                a, route, task_model = validate_model_reply(
                    reply, self.ctx, self.task_model
                )
            except json.JSONDecodeError as exc:
                return self.retry_response(
                    f"Invalid JSON at character {exc.pos}: {exc.msg}", call
                )
            except (ValueError, TypeError, KeyError) as exc:
                if isinstance(reply, dict) and reply.get("localized") is False:
                    caps = {
                        k: v
                        for k, v in self.ctx["capabilities"].items()
                        if k not in ("move_to", "finish", "observe")
                    }
                    self.ctx = dict(self.ctx, recovery_only=True, capabilities=caps)
                if isinstance(reply, dict) and disputed_clearance(reply):
                    caps = {
                        k: v
                        for k, v in self.ctx["capabilities"].items()
                        if k in ("request_analysis", "ask_user")
                    }
                    self.ctx = dict(self.ctx, capabilities=caps)
                return self.retry_response(str(exc), call)
            self.dialogue.append((self.pending_parts, reply))
            if a["type"] == "request_analysis":
                # Keep the analysis request provisional. Only the final decision commits memory.
                self.last_review = self.ctx["current_image_id"]
                caps = self.ctx["capabilities"].copy()
                del caps["request_analysis"]
                self.ctx = dict(
                    self.ctx,
                    capabilities=caps,
                    analysis_question=reply["observation"],
                    state_update_required=True,
                )
                self.ctx.pop("validation_errors", None)
                self.ctx.pop("correction", None)
                self.log(
                    "Review requested: " + reply["observation"], reply=reply, **call
                )
                return self.request()
            if self.task_model is None:
                self.log("Task understanding: " + encode(task_model))
            elif task_model != self.task_model:
                self.log(
                    "Task understanding updated: "
                    + str(reply.get("task_model_update_reason", "")),
                    update=reply.get("task_model_update"),
                )
            self.task_model = task_model
            self.ctx = {
                k: v
                for k, v in self.ctx.items()
                if k not in ("validation_errors", "correction")
            }
            self.log(
                f"{reply.get('observation', 'Action')} | {call['elapsed_ms']} ms | {summarize([call])['total_tokens']} tokens",
                reply=reply,
                **call,
            )
            if "decision_summary" in reply:
                self.log("Decision summary: " + encode(reply["decision_summary"]))
            if not self.route or route["global_plan"] != self.route["global_plan"]:
                self.log("Route: " + route["global_plan"])
            refs = reply.get("reference_ids")
            if isinstance(refs, list):
                self.references = refs.copy()
            self.uncertain = reply.get("localized") is False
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
                self.log(
                    f"Selected floor point [{x}%, {y}%] -> {point} px", pixels=point
                )
                self.phase = "Moving"
                self.deadline = now + 15
                return dict(op="target", seq=state["seq"], p=point)
            if a["type"] == "observe":
                observation_feedback = self.feedback(state, "Observation only", a, None)
                self.plan(
                    data["jpg"], "Observation refresh", state, observation_feedback
                )
            else:
                self.end(a.get("message", "Model declared task complete (finish)"))
        elif self.phase == "Inspecting turn":
            if (
                not state["error"]
                and state["turn"] == self.direction
                and now < self.deadline
            ):
                return dict(op="hold", id=state["id"], tick=state["seq"])
            self.event = state["error"] or (
                "Rotation ended; heading change is unconfirmed"
                if state["active"]
                else state["msg"]
            )
            self.log(model_event(self.event), floor=state)
            self.phase = "Stopping"
            self.after = now + 0.6
            return dict(op="stop")
        elif self.phase == "Moving":
            if state["error"] or not state["xy"] or now >= self.deadline:
                self.event = (
                    "Step timeout"
                    if now >= self.deadline
                    else state["error"] or state["msg"]
                )
                self.log(
                    f"{model_event(self.event)} | {state['steps']} steps", floor=state
                )
                self.phase = "Stopping"
                self.after = now + 0.6
                return dict(op="stop")
            if state["valid"] >= 8:
                return dict(op="hold", id=state["id"], tick=state["seq"])
        elif self.phase == "Stopping" and now >= self.after and not state["active"]:
            self.motion_feedback = self.feedback(
                state, self.event, self.previous, self.motion_source_seq
            )
            self.plan(data["jpg"], self.event, state, self.motion_feedback)
        self.last = now

    @staticmethod
    def feedback(state, event, action, source_seq=None):
        """Report controller/tracker outputs without presenting commands as odometry."""
        flow = state.get("ground_flow")
        if (
            not action
            or action.get("type") != "move_to"
            or not isinstance(flow, dict)
            or source_seq is None
            or flow.get("source_seq") != source_seq
        ):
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
                    ground_cm_xy=measured.get("ground_cm_xy"),
                )
        return dict(
            action=action,
            outcome=model_event(event),
            controller_active=bool(state.get("active")),
            tracking_steps=state.get("steps"),
            valid_features=state.get("valid"),
            active_target_pixel=state.get("dot"),
            active_target_ground_cm=state.get("xy"),
            selected_point=selected_point,
            ground_flow=flow,
            turn_command=state.get("turn"),
            final_wheel_command=state.get("wheels"),
            wheel_speed_measured=False,
            frame_age_ms=state.get("age"),
        )

    def step(self, data, state):
        try:
            cmd = self.tick(data, state)
        except Exception as exc:
            self.end(f"Emergency stop: {type(exc).__name__} {getattr(exc, 'code', '')}")
            cmd = None
        self.last = time.monotonic()
        if self.phase == "Finished" and state["active"]:
            cmd = dict(op="stop")
        state["agent"] = dict(phase=self.phase, lines=self.lines, cmd=cmd)

"""Offline tests for model inputs. No API key or simulator server required."""
import base64
import io
import json
import re
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from agent import room, runtime
from agent.prompts import NO_PROGRESS, WAYPOINT, model_event, reminders


class PromptTests(unittest.TestCase):
    def setUp(self):
        self.progress = room.Progress()
        self.frame = Image.new("RGB", (64, 48))
        self.i = 0

    def notes(self, action, event=""):
        self.i += 1
        p = self.progress.update(self.i, self.frame, dict(type=action), event)
        return " ".join(reminders(p, event))

    def test_stall_and_recovery(self):
        self.assertFalse(self.notes("move_to", NO_PROGRESS))
        self.assertIn("stalled", self.notes("move_to", NO_PROGRESS))
        self.assertIn("stalled", self.notes("rotate_right"))
        self.assertIn("5 cm", self.notes("move_to", WAYPOINT))
        self.assertFalse(self.notes("move_to", NO_PROGRESS))

    def test_repeated_actions(self):
        self.assertFalse(self.notes("rotate_left"))
        self.assertFalse(self.notes("rotate_right"))
        self.assertIn("loop", self.notes("rotate_left"))
        self.assertFalse(self.notes("observe"))
        self.assertIn("refreshes", self.notes("observe"))
        self.assertFalse(self.notes("rotate_right"))

    def test_revisit_before_turn_threshold(self):
        self.frame.paste("white", (0, 0, 32, 48))
        for _ in range(3):
            self.notes("observe")
        self.assertIn("loop", self.notes("rotate_right"))

    def test_prompt_protocols(self):
        self.assertTrue(room.PROMPT.isascii() and runtime.PROMPT.isascii())
        self.assertIn("All model-generated text values must be in English", room.PROMPT)
        self.assertIn("All model-generated text", runtime.PROMPT)
        self.assertIn("task_model_update", room.PROMPT)
        self.assertIn("previous_action", room.PROMPT)
        self.assertIn("(0,0) is top left", room.PROMPT)
        self.assertIn("do not require exhaustive confirmation", room.PROMPT)
        self.assertIn("There is no reliable wheel-speed feedback", room.PROMPT)
        self.assertIn("90 degrees", room.PROMPT)
        self.assertIn("pixel row 240) it is about 1.93 m", room.PROMPT)
        self.assertIn("at 55% about 1.03 m", room.PROMPT)
        self.assertIn("22 cm wide", room.PROMPT)
        self.assertIn("wheel slip", room.PROMPT)
        self.assertIn("Insufficient cumulative progress", room.PROMPT)
        self.assertIn("Keep occluded candidates", room.PROMPT)
        self.assertIn("narrowest gap", room.PROMPT)
        self.assertIn("x=36..64%", room.PROMPT)
        self.assertIn("earlier candidate", room.PROMPT)
        self.assertIn("nearest left and right", runtime.ROUTE_RECALL)
        self.assertNotIn("finish", self.notes("move_to", WAYPOINT))
        self.assertEqual(runtime.REASONING_EFFORT, "low")
        self.assertEqual(runtime.MAX_OUTPUT_TOKENS, 4096)
        self.assertEqual(runtime.FOLLOWUP_THINKING, {"type": "disabled"})
        self.assertEqual(runtime.FOLLOWUP_MAX_OUTPUT_TOKENS, 2048)
        self.assertEqual(runtime.RETRY_MAX_OUTPUT_TOKENS, 2048)
        self.assertEqual(runtime.RETRY_THINKING, {"type": "disabled"})
        self.assertEqual(model_event("累计进度不足"), "Insufficient cumulative progress")
        self.assertEqual(model_event("任务开始"), "Task started")
        self.assertEqual(model_event("重新观察"), "Observation refresh")
        self.assertTrue(model_event("未知中文事件").isascii())
        self.assertNotIn("manual_move", room.PROMPT)
        self.assertNotIn("point_pct", runtime.PROMPT)
        ctx = dict(current_image_id=9, capabilities={"move_to": True})
        reply = dict(action=dict(type="move_to", image_id=9, point_pct=[50, 70]))
        runtime.validate(reply, ctx, percent=True)
        with self.assertRaises(ValueError):
            runtime.validate(reply, ctx)
        for y in (56, 81):
            reply["action"]["point_pct"] = [50, y]
            runtime.validate(reply, ctx, percent=True)
        for y in (55, 82):
            reply["action"]["point_pct"] = [50, y]
            with self.assertRaises(ValueError):
                runtime.validate(reply, ctx, percent=True)
        reply["action"]["point_pct"] = [50, 70]
        reply["action"]["image_id"] = 8
        with self.assertRaises(ValueError):
            runtime.validate(reply, ctx, percent=True)

    def test_room_rejects_array_plan(self):
        ctx = {
            "current_image_id": 6,
            "capabilities": {"rotate_left": {"min_ms": 300, "max_ms": 1800}},
        }
        reply = {
            "action": {"type": "rotate_left", "duration_ms": 450},
            "observation": "The floor is visible.",
            "plan": ["old plan", "state", "next"],
            "task_model": {field: "brief fact" for field in room.TASK_MODEL_FIELDS},
        }
        with self.assertRaisesRegex(ValueError, "exactly three"):
            room.validate_model_reply(reply, ctx)

    def test_model_generated_text_is_english_ascii(self):
        ctx = dict(current_image_id=1, capabilities={"finish": True})
        reply = {
            "observation": "The target is likely reached.",
            "plan": dict(global_plan="Reach the box.", current_state="Likely at the goal.",
                         remaining_plan="None"),
            "action": dict(type="finish"),
            "task_model": {field: "English task fact" for field in room.TASK_MODEL_FIELDS},
        }
        room.validate_model_reply(reply, ctx)
        invalid = dict(reply, observation="已到达")
        with self.assertRaisesRegex(ValueError, "English ASCII"):
            room.validate_model_reply(invalid, ctx)
        invalid = dict(reply, reference_ids=["中文图片"])
        with self.assertRaisesRegex(ValueError, "integer image IDs"):
            room.validate_model_reply(invalid, ctx)

    def test_long_navigation_fields_survive_validation(self):
        self.assertNotRegex(room.PROMPT, r"\d+ words")
        text = "Landmark near the corridor. " * 30
        reply = dict(observation=text, action=dict(type="observe"),
                     plan=dict(global_plan=text, current_state=text, remaining_plan=text),
                     task_model={k: text for k in room.TASK_MODEL_FIELDS})
        _, route, model = room.validate_model_reply(
            reply, dict(current_image_id=1, capabilities={"observe": True}))
        self.assertEqual(route["current_state"], text)
        self.assertEqual(model["goal"], text)

    def test_missing_action_then_typographic_plan(self):
        ctx = dict(current_image_id=8, capabilities={"rotate_left": room.TURN_MS})
        reply = dict(observation="Robot’s view…", plan=dict(
            global_plan="A → B", current_state="≈45° left — unclear",
            remaining_plan="Inspect “B”"))
        with self.assertRaisesRegex(ValueError, "Missing action"):
            room.validate_model_reply(reply, ctx, {})
        reply["action"] = dict(type="rotate_left", duration_ms=450)
        _, plan, _ = room.validate_model_reply(reply, ctx, {})
        self.assertEqual(plan["current_state"], "~45 deg left - unclear")
        self.assertTrue(json.dumps(reply, ensure_ascii=False).isascii())
        reply["action"]["type"] = "ｒotate_left"
        with self.assertRaisesRegex(ValueError, "Action unavailable"):
            room.validate_model_reply(reply, ctx, {})

    def test_web_statuses_and_logs_use_ascii_text(self):
        root = Path(__file__).resolve().parents[1]
        paths = (
            "agent/room.py", "agent/runtime.py", "point/index.html", "point/server.py", "point/ground.py",
            "point/survey.py", "sim/server.py", "sim/room.js",
            "native/src/main.rs", "native/src/control.rs", "native/src/http.rs",
            "native/src/sim.rs", "native/src/vision.rs",
        )
        for relative in paths:
            with self.subTest(path=relative):
                self.assertTrue((root/relative).read_text(encoding="utf8").isascii())
        html = (root/"sim/index.html").read_text(encoding="utf8")
        html = re.sub(r"(<textarea\b[^>]*>).*?(</textarea>)", r"\1USER_TASK\2", html,
                      flags=re.DOTALL)
        self.assertTrue(html.isascii())

    def test_summary_is_required_on_thinking_turns(self):
        ctx = dict(current_image_id=2, capabilities={"observe": True}, summary_required=True)
        reply = dict(observation="No change", action={"type":"observe"},
                     plan=dict(global_plan="Go", current_state="Here", remaining_plan="Wait"))
        with self.assertRaisesRegex(ValueError, "decision_summary"):
            room.validate_model_reply(reply, ctx, {})
        report = {k:"Image 1" for k in room.SUMMARY_FIELDS}
        room.validate_model_reply(dict(reply, decision_summary=report), ctx, {})
        with self.assertRaises(ValueError):
            room.check_summary(dict(report, action={"type":"finish"}))

    def test_task_model_is_initialized_then_updated_only_explicitly(self):
        ctx = {
            "current_image_id": 1,
            "capabilities": {"observe": True},
        }
        route = {"global_plan": "G", "current_state": "S", "remaining_plan": "R"}
        model = {field: f"initial {field}" for field in room.TASK_MODEL_FIELDS}
        reply = {"observation": "The view is unchanged.", "action": {"type": "observe"},
                 "plan": route, "task_model": model}
        _, _, saved = room.validate_model_reply(reply, ctx)
        self.assertEqual(saved, model)

        later_ctx = dict(ctx, current_image_id=2)
        later = {"observation": "The view is unchanged.", "action": {"type": "observe"},
                 "plan": route}
        _, _, unchanged = room.validate_model_reply(later, later_ctx, saved)
        self.assertEqual(unchanged, saved)
        later["task_model_update"] = {"constraints_and_unknowns": "New visual evidence"}
        later["task_model_update_reason"] = "Image 2 resolves an earlier uncertainty."
        _, _, revised = room.validate_model_reply(later, later_ctx, saved)
        self.assertEqual(revised["constraints_and_unknowns"], "New visual evidence")
        self.assertEqual(revised["goal"], saved["goal"])
        later["task_model"] = model
        with self.assertRaisesRegex(ValueError, "preserve task_model"):
            room.validate_model_reply(later, later_ctx, saved)

    def test_request_uses_expensive_initial_then_fast_followups(self):
        mission = room.Mission.__new__(room.Mission)
        mission.key, mission.ctx, mission.frames = "not-a-real-key", {}, []
        mission.dialogue, mission.turn_parts = [], Mock(return_value=[])
        mission.pool, mission.task_model, mission.retry = Mock(), None, False
        mission.request()
        initial = mission.pool.submit.call_args.kwargs
        self.assertEqual(initial, {"system": room.PROMPT})
        mission.task_model = {field: "fact" for field in room.TASK_MODEL_FIELDS}
        mission.request()
        followup = mission.pool.submit.call_args.kwargs
        self.assertEqual(followup["thinking"], runtime.FOLLOWUP_THINKING)
        self.assertIsNone(followup["reasoning_effort"])
        self.assertEqual(followup["max_tokens"], runtime.FOLLOWUP_MAX_OUTPUT_TOKENS)
        mission.retry = True
        mission.request()
        retry = mission.pool.submit.call_args.kwargs
        self.assertEqual(retry["thinking"], runtime.RETRY_THINKING)
        self.assertEqual(retry["max_tokens"], runtime.RETRY_MAX_OUTPUT_TOKENS)

    def test_history_keeps_frame_timing_and_motion_feedback(self):
        frame = io.BytesIO()
        self.frame.save(frame, "JPEG")
        mission = room.Mission.__new__(room.Mission)
        mission.folder, mission.task = Path(tempfile.mkdtemp()), "Reach the box"
        mission.progress, mission.route, mission.previous = room.Progress(), None, {"type": "move_to"}
        mission.events, mission.images, mission.references = [], [], []
        mission.task_model = {field: "fixed fact" for field in room.TASK_MODEL_FIELDS}
        mission.motion_feedback, mission.last_frame_received = {"tracking_steps": 9}, 1.0
        mission.last_review = 0
        mission.log, mission.request = Mock(), Mock()
        with patch("agent.room.time.monotonic", return_value=2.25):
            mission.plan(base64.b64encode(frame.getvalue()), "累计进度不足", {"seq": 42, "age": 30})
        event = mission.ctx["history"][0]
        self.assertEqual(event["dt_since_previous_s"], 1.25)
        self.assertEqual(event["board_frame_seq"], 42)
        self.assertEqual(event["motion_feedback"]["tracking_steps"], 9)
        self.assertEqual(mission.ctx["task_model"], mission.task_model)

    def test_flow_feedback_is_bound_to_matching_move_and_frame(self):
        state = dict(
            active=False, steps=12, valid=15, xy=[3.0, 55.0], dot=[340, 210],
            turn=None, wheels=[1500] * 4, age=40,
            ground_flow=dict(source_seq=42, last_valid_seq=61, forward_cm=8.5,
                             right_cm=-1.2, yaw_right_deg=2.0, latest_valid=True))
        move = dict(type="move_to", image_id=7, point_pct=[45.0, 70.0])
        state["ground_flow"]["selected_point"] = dict(
            pixel_xy=[288.0, 336.0], ground_cm_xy=[1.5, 51.2])
        feedback = room.Mission.feedback(state, "Stopped", move, 42)
        self.assertEqual(feedback["ground_flow"]["forward_cm"], 8.5)
        self.assertEqual(feedback["active_target_pixel"], [340, 210])
        self.assertEqual(feedback["active_target_ground_cm"], [3.0, 55.0])
        self.assertEqual(feedback["selected_point"], dict(
            image_id=7, percent_xy=[45.0, 70.0],
            pixel_xy=[288.0, 336.0], ground_cm_xy=[1.5, 51.2]))
        self.assertEqual(room.pixels([45.0, 70.0], (640, 480)), [288.0, 336.0])
        self.assertIsNone(room.Mission.feedback(state, "Stopped", move, 43)["ground_flow"])
        self.assertIsNone(room.Mission.feedback(state, "Stopped", move, 43)["selected_point"])
        self.assertIsNone(room.Mission.feedback(
            state, "Observation only", dict(type="observe"), None)["ground_flow"])
        self.assertIsNone(room.Mission.feedback(
            state, "Turn ended", dict(type="rotate_right"), None)["ground_flow"])

    def test_cloud_thinking_and_retry_budgets(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return b'{"choices":[{"message":{"content":"{}","reasoning_content":"private"}}]}'

        ctx, calls, timeouts = {}, [], []

        def capture(request, timeout):
            timeouts.append(timeout)
            calls.append(json.loads(request.data))
            return Response()

        with patch("agent.runtime.urllib.request.urlopen", capture):
            result = runtime.cloud("test-key", ctx, [], layout=lambda *_: [])
            runtime.cloud("test-key", ctx, [], layout=lambda *_: [],
                          thinking=runtime.FOLLOWUP_THINKING, reasoning_effort=None,
                          max_tokens=runtime.FOLLOWUP_MAX_OUTPUT_TOKENS)
            runtime.cloud("test-key", ctx, [], layout=lambda *_: [],
                          thinking=runtime.RETRY_THINKING, reasoning_effort=None,
                          max_tokens=runtime.RETRY_MAX_OUTPUT_TOKENS)
        self.assertEqual(result["choices"][0]["message"], {"content": "{}"})
        for call in calls:
            parts = call["messages"][-1]["content"]
            self.assertEqual(parts[-1]["text"], runtime.ROUTE_RECALL)
            self.assertEqual(sum(p.get("text") == runtime.ROUTE_RECALL for p in parts), 1)
        self.assertEqual(timeouts, [90, 40, 40])
        self.assertEqual(calls[0]["reasoning_effort"], "low")
        self.assertEqual(calls[0]["thinking"], {"type": "enabled"})
        self.assertEqual(calls[0]["max_tokens"], 4096)
        self.assertEqual(calls[1]["thinking"], {"type": "disabled"})
        self.assertNotIn("reasoning_effort", calls[1])
        self.assertEqual(calls[1]["max_tokens"], 2048)
        self.assertEqual(calls[2]["thinking"], {"type": "disabled"})
        self.assertEqual(calls[2]["max_tokens"], 2048)

    def test_room_context_translates_board_events(self):
        buffer = io.BytesIO()
        self.frame.save(buffer, "JPEG")
        m = room.Mission.__new__(room.Mission)
        m.folder = Path(tempfile.mkdtemp())
        m.task = "走到箱子"
        m.progress, m.route, m.previous = room.Progress(), None, {"type": "move_to"}
        m.events, m.images, m.references = [], [], []
        m.task_model, m.motion_feedback, m.last_frame_received = None, None, None
        m.log, m.request = Mock(), Mock()
        m.plan(base64.b64encode(buffer.getvalue()), "累计进度不足")
        self.assertEqual(m.ctx["event"], "Insufficient cumulative progress")
        self.assertEqual(m.ctx["history"][0]["event"], "Insufficient cumulative progress")
        self.assertEqual(m.ctx["progress"]["last_move_result"], "Insufficient cumulative progress")

    def test_first_frame_submits_initial_request(self):
        buffer = io.BytesIO()
        self.frame.save(buffer, "JPEG")
        with tempfile.TemporaryDirectory() as folder, patch(
                "agent.room.tempfile.mkdtemp", return_value=folder), patch(
                "agent.room.cloud", return_value={}) as cloud:
            m = room.Mission(None)
            self.addCleanup(m.pool.shutdown)
            state = dict(active=False, seq=1)
            m.step(dict(startAgent=True, session="test", task="Navigate",
                        jpg=base64.b64encode(buffer.getvalue())), state)
            self.assertEqual(state["agent"]["phase"], "Deciding")
            m.future.result(timeout=2)
            cloud.assert_called_once()
            self.assertNotIn("max_tokens", cloud.call_args.kwargs)
            self.assertFalse(m.retry)

    def test_automatic_review(self):
        p = dict(consecutive_rotations=3, possible_view_revisit=[], stalled_moves=0)
        self.assertTrue(room.review_trigger(p, 4, 0))
        self.assertIsNone(room.review_trigger(p, 5, 4))
        self.assertTrue(room.review_trigger(dict(p, consecutive_rotations=0, stalled_moves=2), 7, 4))
        m = room.Mission.__new__(room.Mission)
        m.pool, m.task_model, m.retry = Mock(), {}, False
        m.key, m.frames, m.dialogue = None, [], []
        m.ctx = dict(route_review="Repeated turns", current_image_id=4, history=[{"image_id":4}])
        m.folder = Path(".")
        m.task, m.log = "Navigate", Mock()
        m.request()
        self.assertEqual(m.pool.submit.call_args.kwargs["system"], room.REVIEW)
        self.assertIn(m.folder/"0004.png", m.pending_parts)

    def test_fast_pass_can_request_thinking_once_without_motion(self):
        buf = io.BytesIO()
        self.frame.save(buf, "JPEG")
        data = dict(startAgent=True, session="test", task="Navigate",
                    jpg=base64.b64encode(buf.getvalue()))
        state = dict(active=False, seq=1)
        report = {k: "Image 1" for k in room.SUMMARY_FIELDS}
        def response(kind, **fields):
            reply = dict(observation="Same chair in images 1 and 2?",
                         action=dict(type=kind), plan=dict(global_plan="Go",
                         current_state="Stopped", remaining_plan="Check"), **fields)
            return dict(choices=[dict(message=dict(content=json.dumps(reply)))])
        with tempfile.TemporaryDirectory() as folder, patch(
                "agent.room.tempfile.mkdtemp", return_value=folder), patch(
                "agent.room.cloud", side_effect=[
                    response("observe", decision_summary=report, task_model={k:"fact" for k in room.TASK_MODEL_FIELDS}),
                    response("request_analysis"),
                    dict(choices=[dict(message=dict(content=json.dumps(report)))]),
                    response("finish", decision_summary=report)]) as cloud:
            m = room.Mission(None)
            self.addCleanup(m.pool.shutdown)
            for _ in range(4):
                m.step(data, state)
                self.assertIsNone(state["agent"]["cmd"])
                m.future.result(timeout=2)
            initial, fast, independent, deep = cloud.call_args_list
            self.assertEqual(independent.kwargs["system"], room.REVIEW)
            parts, answer = independent.args[1]["_dialogue"][0]
            self.assertIsNone(answer)
            self.assertEqual(parts, [{"task":"Navigate"}, m.events[0], m.folder/"0001.png",
                                     m.events[1], m.folder/"0002.png"])
            self.assertEqual(deep.args[1]["independent_review"], report)
            self.assertTrue(deep.args[1]["summary_required"])
            self.assertNotIn("request_analysis", initial.args[1]["capabilities"])
            self.assertTrue(fast.args[1]["capabilities"]["request_analysis"])
            self.assertNotIn("request_analysis", deep.args[1]["capabilities"])
            self.assertEqual(deep.kwargs["thinking"]["type"], "enabled")
            messages = [runtime.dialogue_messages(room.PROMPT, call.args[1]["_dialogue"])
                        for call in (initial, fast, deep)]
            first, second, third = messages
            self.assertEqual(second[:len(first)], first)
            self.assertEqual(third[:len(second)], second)
            self.assertEqual([m["role"] for m in third],
                             ["system", "user", "assistant", "user", "assistant", "user"])
            self.assertEqual(json.loads(third[4]["content"])["action"]["type"], "request_analysis")
            self.assertEqual(json.dumps(third).count("data:image/png"), 2)
            self.assertEqual(fast.args[2], deep.args[2])
            self.assertEqual(m.previous["type"], "observe")
            self.assertIn("analysis_question", deep.args[1])
            m.step(data, state)
            self.assertEqual(m.phase, "Finished")
            self.assertEqual(len(m.calls), 4)
            self.assertEqual(len(m.events), 2)

    def test_timeout_reuses_frame_and_stops_after_one_retry(self):
        from urllib.error import URLError
        buf = io.BytesIO()
        self.frame.save(buf, "JPEG")
        data = dict(startAgent=True, session="test", task="Navigate",
                    jpg=base64.b64encode(buf.getvalue()))
        state = dict(active=False, seq=1)
        with tempfile.TemporaryDirectory() as folder, patch(
                "agent.room.tempfile.mkdtemp", return_value=folder), patch(
                "agent.room.cloud", side_effect=[TimeoutError(), URLError(TimeoutError())]) as cloud:
            m = room.Mission(None)
            self.addCleanup(m.pool.shutdown)
            for _ in range(3):
                m.step(data, state)
                self.assertIsNone(state["agent"]["cmd"])
                m.future.exception(timeout=2)
            self.assertEqual(m.phase, "Finished")
            self.assertEqual(cloud.call_count, 2)
            first, retry = cloud.call_args_list
            self.assertEqual(first.args[1]["_dialogue"], retry.args[1]["_dialogue"])
            self.assertEqual(retry.kwargs["thinking"], {"type":"disabled"})
            self.assertEqual([c["finish_reason"] for c in m.calls], ["timeout"]*2)

    def test_cumulative_corrections_while_stopped(self):
        buf = io.BytesIO()
        self.frame.save(buf, "JPEG")
        data = dict(startAgent=True, session="test", task="Navigate",
                    jpg=base64.b64encode(buf.getvalue()))
        state = dict(active=False, seq=1)
        valid = dict(observation="Clear.", decision_summary={k:"Fact" for k in room.SUMMARY_FIELDS}, action=dict(type="finish"),
                     plan=dict(global_plan="Go", current_state="Here", remaining_plan="None"),
                     task_model={k: "fact" for k in room.TASK_MODEL_FIELDS})
        def response(obj):
            return dict(choices=[dict(message=dict(content=json.dumps(obj)))])
        with tempfile.TemporaryDirectory() as folder, patch(
                "agent.room.tempfile.mkdtemp", return_value=folder), patch(
                "agent.room.cloud", side_effect=[response(dict(valid, task_model={})),
                response(dict(valid, observation="")), response(valid)]) as cloud:
            m = room.Mission(None)
            self.addCleanup(m.pool.shutdown)
            for i in range(4):
                m.step(data, state)
                self.assertIsNone(state["agent"]["cmd"])
                m.future.result(timeout=2)
            self.assertEqual(m.phase, "Finished")
            self.assertIsNotNone(m.task_model)
            errors = cloud.call_args.args[1]["validation_errors"]
            self.assertIn("task_model", errors[0])
            self.assertIn("observation", errors[1])
            self.assertNotIn("validation_errors", m.ctx)
            self.assertEqual(len(m.images), 1)

    def test_full_history_and_marked_selection(self):
        buffer = io.BytesIO()
        self.frame.save(buffer, "JPEG")
        jpg = base64.b64encode(buffer.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            m = room.Mission.__new__(room.Mission)
            m.folder, m.task = Path(folder), "找到椅子"
            m.progress, m.route, m.previous = self.progress, None, None
            m.events, m.images, m.references = [], [], []
            m.task_model, m.motion_feedback, m.last_frame_received = None, None, None
            m.log, m.request = Mock(), Mock()
            for i in range(1, 16):
                m.plan(jpg, "test")
                parts = runtime.timeline(m.ctx, m.frames)
                if i == 7:
                    prefix = parts[:-1]
                if i == 8:
                    self.assertEqual(parts[:len(prefix)], prefix)
                    m.references = [2]
                self.assertNotIn("reminders", m.ctx)
            self.assertEqual(m.ctx["image_ids"], list(range(1, 16)))
            m.previous = dict(type="move_to", image_id=15, point_pct=[45, 70])
            m.plan(jpg, NO_PROGRESS, motion_feedback=dict(
                selected_point=dict(pixel_xy=[32, 35]),
                ground_flow=dict(right_cm=3, forward_cm=4)))
            parts = m.turn_parts()
            self.assertEqual(parts[0], {"marked_copy_of_image_id": 15})
            self.assertEqual(parts[1], m.frames[14])
            self.assertEqual(parts[3], m.folder/"0016.png")
            failure, = m.ctx["failure_memory"]
            self.assertEqual(failure["estimated_net_cm"], 5)
            self.assertEqual(failure["status"], "STALLED")
            self.assertEqual(failure["result_image_id"], 16)
            with Image.open(m.frames[14]) as marked:
                self.assertEqual(marked.getpixel((32, 35)), (255, 0, 0))
            for path in (m.folder/"0015.png", m.frames[-1]):
                with Image.open(path) as raw:
                    self.assertEqual(raw.getpixel((32, 35)), (0, 0, 0))
            m.previous = dict(type="move_to", image_id=16, point_pct=[45, 70])
            m.plan(jpg, WAYPOINT)
            self.assertEqual(m.ctx["failure_memory"], [failure])
            summary = m.ctx["history"][-1]["motion_summary"]
            self.assertEqual(summary["status"], "REACHED")
            self.assertIsNone(summary["estimated_net_cm"])
            self.assertEqual(len(m.ctx["history"]), 17)

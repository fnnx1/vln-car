"""Offline tests for model inputs. No API key or simulator server required."""
import base64
import io
import json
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
        return " ".join(reminders(p, event, False))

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
        self.assertIn("90 degrees", room.PROMPT)
        self.assertIn("22 cm wide", room.PROMPT)
        self.assertIn("wheel slip", room.PROMPT)
        self.assertIn("Insufficient cumulative progress", room.PROMPT)
        self.assertIn("briefly", room.PROMPT)
        self.assertEqual(runtime.REASONING_EFFORT, "low")
        self.assertEqual(runtime.MAX_OUTPUT_TOKENS, 1536)
        self.assertEqual(runtime.RETRY_MAX_OUTPUT_TOKENS, 640)
        self.assertEqual(runtime.RETRY_THINKING, {"type": "disabled"})
        self.assertEqual(model_event("累计进度不足"), "Insufficient cumulative progress")
        self.assertTrue(model_event("未知中文事件").isascii())
        self.assertNotIn("manual_move", room.PROMPT)
        self.assertNotIn("point_pct", runtime.PROMPT)
        ctx = dict(current_image_id=9, capabilities={"move_to": True})
        reply = dict(action=dict(type="move_to", image_id=9, point_pct=[44.84, 70]))
        runtime.validate(reply, ctx, percent=True)
        with self.assertRaises(ValueError):
            runtime.validate(reply, ctx)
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
            "plan": ["old plan", "state", "next"],
        }
        with self.assertRaisesRegex(ValueError, "exactly three"):
            room.validate_model_reply(reply, ctx)

    def test_cloud_thinking_and_retry_budgets(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self):
                return b'{"choices": []}'

        ctx, calls = {}, []

        def capture(request, timeout):
            calls.append(json.loads(request.data))
            return Response()

        with patch("agent.runtime.urllib.request.urlopen", capture):
            runtime.cloud("test-key", ctx, [], layout=lambda *_: [])
            runtime.cloud("test-key", ctx, [], layout=lambda *_: [],
                          thinking=runtime.RETRY_THINKING, reasoning_effort=None,
                          max_tokens=runtime.RETRY_MAX_OUTPUT_TOKENS)
        self.assertEqual(calls[0]["reasoning_effort"], "low")
        self.assertEqual(calls[0]["thinking"], {"type": "enabled"})
        self.assertEqual(calls[0]["max_tokens"], 1536)
        self.assertEqual(calls[1]["thinking"], {"type": "disabled"})
        self.assertNotIn("reasoning_effort", calls[1])
        self.assertEqual(calls[1]["max_tokens"], 640)

    def test_room_context_translates_board_events(self):
        buffer = io.BytesIO()
        self.frame.save(buffer, "JPEG")
        m = room.Mission.__new__(room.Mission)
        m.folder = Path(tempfile.mkdtemp())
        m.task = "走到箱子"
        m.progress, m.route, m.previous = room.Progress(), None, {"type": "move_to"}
        m.events, m.images, m.references = [], [], []
        m.log, m.request = Mock(), Mock()
        m.plan(base64.b64encode(buffer.getvalue()), "累计进度不足")
        self.assertEqual(m.ctx["event"], "Insufficient cumulative progress")
        self.assertEqual(m.ctx["history"][0]["event"], "Insufficient cumulative progress")
        self.assertEqual(m.ctx["progress"]["last_move_result"], "Insufficient cumulative progress")

    def test_pin_before_trim_and_keep_stable_prefix(self):
        buffer = io.BytesIO()
        self.frame.save(buffer, "JPEG")
        jpg = base64.b64encode(buffer.getvalue())
        with tempfile.TemporaryDirectory() as folder:
            m = room.Mission.__new__(room.Mission)
            m.folder, m.task = Path(folder), "找到椅子"
            m.progress, m.route, m.previous = self.progress, None, None
            m.events, m.images, m.references = [], [], []
            m.log, m.request = Mock(), Mock()
            for i in range(1, 10):
                m.plan(jpg, "test")
                parts = runtime.timeline(m.ctx, m.frames)
                if i == 7:
                    prefix = parts[:-1]
                if i == 8:
                    self.assertEqual(parts[:len(prefix)], prefix)
                    self.assertIn("reference_ids", json.loads(parts[-1]["text"])["reminders"][0])
                    m.references = [2]
                else:
                    self.assertNotIn("reminders", m.ctx)
            self.assertEqual(m.ctx["image_ids"], [1, 2, 4, 5, 6, 7, 8, 9])

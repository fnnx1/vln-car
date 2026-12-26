"""All tests are offline. No shell commands, hardware, or real keys."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent import compare_scan as scan


def response(answers, usage=None, finish="stop"):
    return json.dumps(
        dict(
            usage=usage,
            choices=[
                dict(finish_reason=finish, message=dict(content=json.dumps(answers)))
            ],
        )
    ).encode()


class ScanTest(unittest.TestCase):
    def test_reference(self):
        expected = scan.reference(0)
        self.assertEqual(len(expected), 13)
        self.assertEqual(scan.score(0, expected)["total"], 13)
        self.assertEqual(scan.reference(90)["door_direction"], "left")
        self.assertEqual(scan.reference(90)["striped_box_direction"], "front_right")
        self.assertEqual(scan.reference(180)["labeled_box_direction"], "front")
        self.assertEqual(
            scan.reference(180)["stool_near_labeled_box_direction"], "front_right"
        )
        self.assertEqual(
            scan.score(90, expected)["groups"],
            dict(direction=0, count=3, detail=4, evidence=2),
        )
        self.assertEqual(scan.score(0, dict(expected, boxes="unknown"))["total"], 12)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for s in scan.STARTS:
            d = self.root / str(s)
            d.mkdir()
            frames = [
                dict(clockwise_view=i, bearing_deg=(i - 1) * 45, board_frame_seq=i)
                for i in range(1, 10)
            ]
            (d / "scan.json").write_text(
                json.dumps(dict(frames=frames, unexpected="private text"))
            )
            for name in ["panorama", *(f"{i:02}" for i in range(1, 10))]:
                (d / f"{name}.jpg").write_bytes(
                    b"\xff\xd8" + name.encode() + b"\xff\xd9"
                )
        self.https = self.enterContext(
            patch.object(scan.http.client, "HTTPSConnection")
        )
        self.enterContext(
            patch.dict(
                scan.os.environ,
                {
                    "INFERMESH_API_KEY": "offline-executor",
                    "LUCIFERAI_API_KEY": "offline-expert",
                },
            )
        )
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = response(scan.reference(0))

    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            scan.main([str(self.root), *args])
        saved = "".join(p.read_text() for p in self.root.glob("compare-*.json"))
        for value in ["offline-executor", "offline-expert", "raw-reply"]:
            self.assertNotIn(value, saved + buf.getvalue())
        return json.loads((self.root / "compare-summary.json").read_text())

    def test_dry_run(self):
        with patch.object(scan, "credentials") as keys:
            report = self.run_cli()
            self.https.assert_not_called()
            keys.assert_not_called()
        self.assertTrue((self.root / "compare-plan.json").exists())
        self.assertEqual(len(report["trials"]), 18)
        self.assertTrue(
            all(t["status"] == "pending" and "score" not in t for t in report["trials"])
        )

    def test_requests_are_paired_and_contain_no_other_metadata(self):
        self.reply.read.return_value = response(
            scan.reference(0), {"prompt_tokens": 121}
        )
        report = self.run_cli("--send", "--starts", "0")
        self.assertEqual(self.conn.request.call_count, 6)
        expected = [
            ("deepseek", 1),
            ("deepseek", 9),
            ("qwen", 9),
            ("qwen", 1),
            ("astra", 1),
            ("astra", 9),
        ]
        for (model, n), connection, request in zip(
            expected, self.https.call_args_list, self.conn.request.call_args_list
        ):
            self.assertEqual(connection.args[0], scan.MODELS[model][0])
            self.assertEqual(request.args, ("POST", "/v1/chat/completions"))
            key = "offline-expert" if model == "astra" else "offline-executor"
            self.assertEqual(
                request.kwargs["headers"]["Authorization"], "Bearer " + key
            )
            body = json.loads(request.kwargs["body"])
            self.assertNotIn("private text", str(body))
            self.assertNotIn("offline-", str(body))
            self.assertEqual(body["model"], scan.MODELS[model][2])
            self.assertEqual(len(body["messages"]), 1)
            parts = body["messages"][0]["content"]
            self.assertEqual(parts[-1]["text"], scan.QUESTION)
            self.assertEqual(sum(p["type"] == "image_url" for p in parts), n)
            self.assertIn("45.0 degrees" if n > 1 else "50%", str(parts))
            stats = report["models"][model]["panorama"]["paired"]
            self.assertEqual(stats["total"], 13)
            self.assertEqual(stats["mean_prompt_tokens"], 121)
            self.assertIsNone(stats["mean_completion_tokens"])
        self.assertEqual(self.run_cli("--summarize", "--starts", "0"), report)
        self.assertEqual(self.run_cli("--send", "--starts", "0"), report)
        self.assertEqual(self.conn.request.call_count, 6)

    def test_failures_unpaired_retry_no_redirect_or_echo(self):
        flags = ["--send", "--models", "deepseek", "--starts", "0"]
        self.reply.status = 307
        self.reply.read.return_value = b"raw-reply"
        bad = self.run_cli(*flags)
        self.assertEqual([r["http_status"] for r in bad["trials"]], [307, 307])
        self.assertEqual(self.conn.request.call_count, 2)
        self.run_cli(*flags)
        self.assertEqual(self.conn.request.call_count, 2)
        self.reply.status = 200
        self.reply.read.side_effect = [
            response(scan.reference(0)),
            response({"raw-reply": "offline-expert"}),
            response(scan.reference(0)),
        ]
        mixed = self.run_cli(*flags, "--retry-failed")
        stats = mixed["models"]["deepseek"]
        self.assertEqual(stats["paired_starts"], [])
        self.assertEqual(stats["panorama"]["all"]["total"], 13)
        self.assertNotIn("total", stats["frames"]["all"])
        self.assertNotIn("score", mixed["trials"][1])
        done = self.run_cli(*flags, "--retry-failed")
        self.assertEqual(self.conn.request.call_count, 5)
        self.assertEqual(done["models"]["deepseek"]["paired_starts"], [0])
        self.assertEqual(len(done["trials"][1]["failures"]), 2)

    def test_malformed_response(self):
        for raw in [
            b"raw-reply",
            response(dict(scan.reference(0), boxes=True)),
            response(dict(scan.reference(0), left_stool_color="offline-executor")),
            response(scan.reference(0), finish="length"),
        ]:
            self.reply.read.return_value = raw
            result = scan.send("astra", b"input", "offline-expert")
            self.assertNotEqual(result["status"], "ok")
            self.assertNotIn("answers", result)
            self.assertNotIn("offline-", str(result))

    def test_changed_inputs_stop_before_upload(self):
        self.run_cli("--starts", "90", "--models", "astra")
        (self.root / "90" / "01.jpg").write_bytes(b"\xff\xd8changed")
        with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
            self.run_cli("--send", "--starts", "90")
        self.https.assert_not_called()

    def test_direct_json_is_paired_without_answers(self):
        self.run_cli("--send", "--direct-json", "--models", "deepseek", "--starts", "0")
        calls = [json.loads(c.kwargs["body"]) for c in self.conn.request.call_args_list]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["messages"][0], calls[1]["messages"][0])
        for body in calls:
            self.assertFalse(body["chat_template_kwargs"]["enable_thinking"])
            self.assertEqual(body["thinking"]["type"], "disabled")
            blank = json.loads(body["messages"][0]["content"].splitlines()[-1])
            self.assertEqual(blank, dict.fromkeys(scan.FIELDS, "unknown"))
        with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
            self.run_cli("--send", "--models", "deepseek", "--starts", "0")
        self.assertEqual(self.conn.request.call_count, 2)


if __name__ == "__main__":
    unittest.main()

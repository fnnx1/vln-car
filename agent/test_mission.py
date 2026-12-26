"""Black-box Rust simulator protocol tests. No network, keys or hardware."""

import base64
import io
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
AGENT = ROOT / "agent/target/release/vln-agent"
GUIDES = json.loads((ROOT / "agent/reply_guides.json").read_text())
VEHICLE = [
    (ROOT / f"agent/vehicle_{name}.png").read_bytes()
    for name in ("camera", "top", "side")
]
BODY = dict(
    camera="Facing aisle",
    center="Behind lens",
    rear="On clear floor",
    supporting_evidence="Image 1 and prior travel.",
    uncertainty="Range approximate.",
)
FIRST = GUIDES["initial"]["example"]
EXPERT = dict(
    task_model=FIRST["task_model"],
    plan=FIRST["plan"],
    assessment=FIRST["decision_summary"],
)


def jpeg():
    im = Image.new("RGB", (640, 360))
    for i in range(1, 20):
        im.paste((i * 51 % 256, 0, i * 123 % 256), (i * 32, 0, i * 32 + 32, 360))
    buffer = io.BytesIO()
    im.save(buffer, "JPEG")
    return base64.b64encode(buffer.getvalue()).decode()


class RustMission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(
            [
                "cargo",
                "build",
                "--manifest-path",
                "agent/Cargo.toml",
                "--locked",
                "--release",
            ],
            cwd=ROOT,
            check=True,
        )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.navigation = self.path / "runs/experiments/navigation"
        # Fail closed if the wrong endpoint or authorization header is used.
        curl = self.path / "curl"
        curl.write_text("""#!/usr/bin/python3
import json, sys, pathlib
p = pathlib.Path('.')
n = len(list(p.glob('*.request')))
data = json.load(open(sys.argv[sys.argv.index('-T')+1]))
url = sys.argv[-1]
auth = sys.stdin.read().strip()
if data['model'] == 'gpt-6.3-astra':
    assert url == 'https://direct.luciferai.cc/v1/chat/completions'
    assert auth == 'Authorization: Bearer offline-expert'
    assert 'thinking' not in data and n == 0
elif data['model'] == 'deepseek-flash':
    assert url == 'https://api.deepseek.com/chat/completions'
    assert auth == 'Authorization: Bearer offline-official'
    assert 'chat_template_kwargs' not in data
    assert data['thinking']['type']=='enabled' and data['reasoning_effort']=='high'
    assert data['max_tokens']==32768 and '--max-time' not in sys.argv
else:
    assert data['model'] in ('DeepSeek/DeepSeek-V4.1-Flash','Qwen/Qwen4-35B-A3B')
    assert url == 'https://infermesh-api.jinan.opencomputing.cn/v1/chat/completions'
    assert auth == 'Authorization: Bearer offline-executor'
    if data['model'].startswith('DeepSeek/'):
        assert data['thinking'] == {'type':'enabled'}
        assert data['chat_template_kwargs'] == {'enable_thinking':True}
        assert data['reasoning_effort'] == 'high'
        assert data['max_tokens'] == 32768
        assert '--max-time' not in sys.argv
        assert sys.argv[sys.argv.index('--connect-timeout')+1] == '15'
(p/f'{n}.request').write_text(json.dumps(data))
failure=p/f'{n}.failure'
if failure.exists():
    code,http=map(int,failure.read_text().split())
    error=p/f'{n}.error'
    print(error.read_text() if error.exists() else '')
    print(f'{http:03}',end='')
    sys.exit(code)
content=(p/f'{n}.answer').read_text()
print(json.dumps(dict(choices=[dict(message=dict(content=content),finish_reason='stop')])))
print('200',end='')
""")
        curl.chmod(0o700)
        self.proc = subprocess.Popen(
            [AGENT, "--sim"],
            cwd=self.path,
            env={"PATH": str(self.path)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self.close)
        self.frame = dict(
            session="a",
            cancel_epoch=1,
            id=7,
            seq=0,
            active=False,
            task="去隔壁",
            jpg=jpeg(),
            infermeshKey="offline-executor",
            expertKey="offline-expert",
        )

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()

    def step(self, **kwargs):
        self.frame.update(kwargs)
        self.frame["seq"] += 1
        print(json.dumps(self.frame), file=self.proc.stdin, flush=True)
        result = json.loads(self.proc.stdout.readline())
        self.frame.pop("infermeshKey", None)
        self.frame.pop("expertKey", None)
        return result

    def play(self, answers):
        for i, answer in enumerate(answers):
            (self.path / f"{i}.answer").write_text(json.dumps(answer))
        for _ in range(350):
            state = self.step()
            self.assertIsNone(state["cmd"])
            if state["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.assertEqual(state["phase"], "Finished")
        requests = [
            json.loads(f.read_text()) for f in sorted(self.path.glob("*.request"))
        ]
        self.assertEqual(len(requests), len(answers))
        for f in list(self.navigation.rglob("*.json*")) + list(
            self.path.glob("*.request")
        ):
            self.assertNotIn("offline-expert", f.read_text())
            self.assertNotIn("offline-executor", f.read_text())
        return state, requests

    def test_transport_retry_same_view(self):
        (self.path / "1.failure").write_text("22 503")
        end = dict(
            action=dict(type="ask_user", message="Check clearance."),
            localized=False,
            plan_update=dict(current_state="At start."),
        )
        state, req = self.play([EXPERT, None, end])
        self.assertEqual(req[1], req[2])
        self.assertIn("ask_user", state["lines"][-1])
        self.assertFalse(list(self.path.rglob("request.tmp")))

    def test_storage_full_400(self):
        (self.path / "1.failure").write_text("0 400")
        (self.path / "1.error").write_text(
            "prepare inline images failed: upload inline image: put object failed: status=500 "
            "body=No space left on device (os error 28) offline-executor"
        )
        end = dict(
            action=dict(type="ask_user", message="Check clearance."),
            localized=False,
            plan_update=dict(current_state="At start."),
        )
        state, req = self.play([EXPERT, None, end])
        self.assertEqual(req[1], req[2])
        self.assertIn("ask_user", state["lines"][-1])
        log = next(self.path.rglob("history.jsonl"))
        self.assertIn('"image_storage_full":true', log.read_text())

    def test_generic_400_stops(self):
        (self.path / "1.failure").write_text("0 400")
        state, _ = self.play([EXPERT, None])
        self.assertIn("HTTP 400", state["lines"][-1])

    def test_retry_exhaustion(self):
        for i in range(1, 4):
            (self.path / f"{i}.failure").write_text("22 429")
        state, req = self.play([EXPERT, None, None, None])
        self.assertEqual(req[1:], [req[1]] * 3)
        self.assertIn("HTTP 429", state["lines"][-1])

    def test_no_retry_bad_auth(self):
        (self.path / "1.failure").write_text("22 401")
        state, _ = self.play([EXPERT, None])
        self.assertIn("HTTP 401", state["lines"][-1])

    def test_cancel_during_backoff(self):
        (self.path / "0.answer").write_text(json.dumps(EXPERT))
        (self.path / "1.failure").write_text("56 0")
        for _ in range(100):
            state = self.step()
            self.assertIsNone(state["cmd"])
            if "Retrying in" in " ".join(state["lines"]):
                break
            time.sleep(0.02)
        else:
            self.fail("No retry scheduled")
        state = self.step(cancel_epoch=2)
        self.assertEqual(state["phase"], "Finished")
        self.assertIsNone(state["cmd"])
        time.sleep(1.2)
        self.assertFalse((self.path / "2.request").exists())

    def test_one_expert_then_retry_and_next_view(self):
        retry = dict(action=dict(type="observe"))
        good = dict(
            retry, localized=True, plan_update=dict(current_state="In the room.")
        )
        end = dict(action=dict(type="ask_user", message="Please check the path."))
        state, req = self.play([EXPERT, retry, good, end])
        self.assertIn("ask_user", state["lines"][-1])
        self.assertEqual(
            [r["model"] for r in req],
            ["gpt-6.3-astra"] + ["DeepSeek/DeepSeek-V4.1-Flash"] * 3,
        )
        self.assertEqual(req[1]["thinking"]["type"], "enabled")
        ctx = [json.loads(r["messages"][-1]["content"][-2]["text"]) for r in req[1:]]
        self.assertTrue(ctx[0]["state_update_required"])
        self.assertEqual(ctx[0]["plan"], EXPERT["plan"])
        self.assertEqual(ctx[0]["current_image_id"], 1)
        self.assertTrue(ctx[1]["validation_errors"])
        self.assertEqual(ctx[2]["plan"]["current_state"], "In the room.")
        self.assertEqual(ctx[2]["current_image_id"], 2)
        self.assertNotIn("expert_assessment", ctx[2])

    def test_width_guides_only_on_current_executor_frame(self):
        self.frame.update(widthGuides=True)
        first = dict(
            action=dict(type="observe"),
            localized=True,
            plan_update=dict(current_state="At start."),
        )
        end = dict(action=dict(type="ask_user", message="Check the path."))
        _, requests = self.play([EXPERT, first, end])
        folder = next(self.path.rglob("history.jsonl")).parent
        legend = (ROOT / "agent/width_guides.txt").read_text().strip()
        self.assertTrue(legend.isascii())
        self.assertIn("NOT a target zone", legend)
        self.assertIn("center a copy", legend)
        self.assertIn("BOTH edges", legend)

        def photo(message):
            parts = [p for p in message["content"] if p["type"] == "image_url"]
            return base64.b64decode(parts[-1]["image_url"]["url"].split(",")[1])

        raw = (folder / "0001.jpg").read_bytes()
        guide = (folder / "0001.guide.jpg").read_bytes()
        self.assertNotEqual(raw, guide)
        self.assertEqual(photo(requests[0]["messages"][1]), raw)
        self.assertNotIn(legend, str(requests[0]))
        self.assertEqual(photo(requests[1]["messages"][1]), guide)
        self.assertEqual(photo(requests[2]["messages"][1]), raw)
        self.assertEqual(
            photo(requests[2]["messages"][-1]), (folder / "0002.guide.jpg").read_bytes()
        )
        for r in requests[1:]:
            texts = [
                item["text"]
                for msg in r["messages"]
                if msg["role"] == "user"
                for item in msg["content"]
                if item["type"] == "text"
            ]
            self.assertIn(legend, texts[-1])
            self.assertTrue(texts[-1].endswith("**ENSURE WHERE YOU ARE!!!**"))
            self.assertNotIn(legend, "".join(texts[:-1]))

    def test_official_executor(self):
        self.frame.update(executor="official", deepseekKey="offline-official")
        end = dict(
            action=dict(type="ask_user", message="Check clearance."),
            localized=False,
            plan_update=dict(current_state="At start."),
        )
        state, req = self.play([EXPERT, end])
        self.assertEqual(req[1]["model"], "deepseek-flash")
        self.assertNotIn("Cyan lines", str(req))
        self.assertFalse(list(self.path.rglob("*.guide.jpg")))
        self.assertEqual(state["outcome"], "unresolved")

    def test_qwen_executor_and_travel_gate(self):
        self.frame.update(executor="qwen", requireTravel=True)
        end = dict(
            action=dict(type="ask_user", message="Check rear clearance."),
            localized=False,
            observation="View uncertain.",
            plan_update=dict(current_state="At start."),
        )
        state, req = self.play([EXPERT, end])
        self.assertIn("ask_user", state["lines"][-1])
        self.assertEqual(req[1]["model"], "Qwen/Qwen4-35B-A3B")
        self.assertFalse(req[1]["chat_template_kwargs"]["enable_thinking"])
        self.assertNotIn("thinking", req[1])
        parts = req[1]["messages"][1]["content"]
        self.assertEqual(len(self.labeled_photos(parts)), len(VEHICLE) + 1)
        self.assertNotIn("finish", json.loads(parts[-2]["text"])["capabilities"])

    def test_invalid_expert_cannot_start_executor(self):
        state, _ = self.play(
            [dict(EXPERT, action=dict(type="rotate_right", duration_ms=600))]
        )
        self.assertIn("Invalid expert plan", state["lines"][-1])

    def test_plan_only_has_no_motion(self):
        self.frame.update(mode="plan", infermeshKey="")
        state, _ = self.play([EXPERT])
        self.assertIn("Expert assessment", state["lines"][-1])

    def start_scan(self):
        first = self.step(mode="scan", infermeshKey="", expertKey=None)
        self.assertEqual(first["cmd"], dict(op="turn", dir="r", id=7))
        self.assertEqual(first["sample"]["index"], 1)
        self.assertEqual(self.step(id=8, turn="r")["cmd"]["op"], "hold")

    def test_pause_scan_and_resume(self):
        self.start_scan()
        paused = self.step(pauseAgent=True, active=True)
        self.assertEqual(paused["phase"], "Paused")
        self.assertEqual(paused["cmd"], dict(op="stop", id=8))
        self.assertIsNone(
            self.step(pauseAgent=False, active=False, turn=None, id=9, cancel_epoch=2)[
                "cmd"
            ]
        )
        self.assertIsNone(self.step(resumeAgent=True)["cmd"])
        time.sleep(0.65)
        self.step(resumeAgent=False)
        restarted = self.step(resumeAgent=False)
        self.assertEqual(restarted["sample"]["index"], 1)
        self.assertEqual(restarted["cmd"], dict(op="turn", dir="r", id=9))
        self.assertFalse(list(self.path.glob("*.request")))

    def test_paused_cancel_wins(self):
        self.start_scan()
        self.step(pauseAgent=True, turn=None)
        self.assertEqual(self.step(resumeAgent=True, cancel=True)["phase"], "Finished")

    def test_pause_plan_does_not_launch_executor(self):
        (self.path / "0.answer").write_text(json.dumps(EXPERT))
        self.step(mode="plan", infermeshKey="")
        self.step(pauseAgent=True)
        time.sleep(0.65)
        result = self.step(pauseAgent=False, resumeAgent=True)
        self.assertEqual(result["phase"], "Finished")
        self.assertIsNone(result["cmd"])
        self.assertFalse((self.path / "1.request").exists())

    def test_pending_decision_not_executed_on_resume(self):
        self.frame.pop("expertKey")
        end = dict(
            action=dict(type="ask_user", message="Check clearance."),
            observation="Check fresh view.",
            localized=False,
            plan_update=dict(current_state="At start."),
        )
        (self.path / "0.answer").write_text(
            json.dumps(dict(FIRST, action=dict(type="observe")))
        )
        (self.path / "1.answer").write_text(json.dumps(end))
        self.assertEqual(self.step()["phase"], "Deciding")
        self.assertEqual(self.step(pauseAgent=True)["phase"], "Paused")
        self.step(pauseAgent=False, resumeAgent=True)
        for _ in range(180):
            result = self.step(resumeAgent=False)
            self.assertIsNone(result["cmd"])
            if result["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.assertIn(
            "Resumed after interruption", (self.path / "1.request").read_text()
        )
        self.assertIn("ask_user", result["lines"][-1])

    def test_scan_cancel_stops_owned_motion(self):
        self.start_scan()
        state = self.step(active=True, cancel_epoch=2)
        self.assertEqual(state["cmd"], dict(op="stop", id=8))
        self.assertEqual(state["phase"], "Finished")
        self.assertFalse(list(self.path.glob("*.request")))

    def test_scan_lost_ownership_does_not_command_other_session(self):
        self.start_scan()
        state = self.step(id=9, active=True)
        self.assertIsNone(state["cmd"])
        self.assertEqual(state["phase"], "Finished")

    def test_scan_stale_image_stops(self):
        self.start_scan()
        state = self.step(active=True, age=800)
        self.assertEqual(state["cmd"], dict(op="stop", id=8))
        self.assertIn("Stale", state["lines"][-1])

    @staticmethod
    def camera(degrees):
        """Render vertical color bands on a cylinder for the inverted sensor."""
        import math

        row = Image.new("RGB", (640, 1))
        for x in range(640):
            angle = math.radians(degrees) + math.atan((319 - x) / 320)
            row.putpixel(
                (x, 0), tuple(int(120 + 100 * math.sin(n * angle)) for n in (7, 17, 31))
            )
        buf = io.BytesIO()
        row.resize((640, 360)).save(buf, "JPEG", quality=92)
        return base64.b64encode(buf.getvalue()).decode()

    def sweep(self, first):
        self.assertEqual(first["cmd"], dict(op="turn", dir="r", id=7))
        requests = list(self.path.glob("*.request"))
        samples = [first["sample"]]
        self.assertEqual(self.step(id=8, turn="r")["cmd"]["op"], "hold")
        for degrees in range(8, 361, 8):
            state = self.step(active=True, jpg=self.camera(degrees))
            if "sample" in state:
                samples.append(state["sample"])
            if degrees < 360:
                self.assertEqual(
                    state["cmd"], dict(op="hold", id=8, tick=self.frame["seq"])
                )
        self.assertEqual(state["cmd"], dict(op="stop", id=8))
        self.assertEqual(state["phase"], "Stopping")
        self.assertEqual(list(self.path.glob("*.request")), requests)
        self.assertEqual(
            [s["index"] for s in samples], list(range(1, len(samples) + 1))
        )
        self.assertGreaterEqual(len(samples), 7)
        self.frame.update(id=9, turn=None, active=False, jpg=self.camera(1))
        return [base64.b64decode(s["jpg"]) for s in samples]

    @staticmethod
    def labeled_photos(parts):
        return [
            (
                json.loads(parts[i - 1]["text"]),
                base64.b64decode(part["image_url"]["url"].split(",")[1]),
            )
            for i, part in enumerate(parts)
            if part["type"] == "image_url"
        ]

    def test_finish_requires_sweep_and_stationary_reference(self):
        end = dict(
            action=dict(type="finish", status="confirmed"),
            localized=True,
            observation="The side and rear views agree with image 1.",
            plan_update=dict(
                current_state="Located in image 1.", remaining_plan="None"
            ),
        )
        self.sweep(self.step(scanFirst=True, jpg=self.camera(0)))
        state, requests = self.play(
            [
                EXPERT,
                end,
                dict(end, reference_ids=[1]),
                dict(end, reference_ids=[1], body_position=BODY),
            ]
        )
        ctx = json.loads(requests[3]["messages"][-1]["content"][-2]["text"])
        self.assertIn("body_position", ctx["validation_errors"][1])
        self.assertEqual(ctx["finish_scan_image_id"], 1)
        self.assertIn("reference_ids", ctx["validation_errors"][0])
        self.assertIn("finish", state["lines"][-1])
        self.assertEqual(state["outcome"], "confirmed")

    def test_no_finish_without_sweep(self):
        end = dict(
            action=dict(type="finish", status="confirmed"),
            localized=True,
            observation="I think I arrived.",
            plan_update=dict(current_state="Located.", remaining_plan="None"),
        )
        help_request = dict(
            end, action=dict(type="ask_user", message="Check clearance.")
        )
        state, requests = self.play([EXPERT, end, help_request])
        ctx = json.loads(requests[2]["messages"][-1]["content"][-2]["text"])
        self.assertTrue(ctx["finish_scan_required"])
        self.assertNotIn("finish", ctx["capabilities"])
        self.assertIn("sweep", ctx["validation_errors"][0])
        self.assertEqual(state["outcome"], "unresolved")
        self.assertIn("ask_user", state["lines"][-1])

    def test_startup_scan_handoff_and_retry(self):
        samples = self.sweep(self.step(scanFirst=True, jpg=self.camera(0)))
        retry = dict(action=dict(type="ask_user", message="Missing localization."))
        end = dict(
            retry,
            plan_update=dict(current_state="Facing the aisle."),
            localized=True,
            observation="The starting view has returned.",
        )
        state, requests = self.play([EXPERT, retry, end])
        self.assertIn("ask_user", state["lines"][-1])
        self.assertEqual([r["model"] for r in requests].count("gpt-6.3-astra"), 1)
        self.assertIs(requests[0]["stream"], False)
        expert, first, second = [r["messages"][1]["content"] for r in requests]
        run = next(self.navigation.iterdir())
        current = (run / "0001.jpg").read_bytes()
        scan = run / "scan-0001"
        photos = self.labeled_photos(expert)
        self.assertIn("vehicle_reference", photos[0][0])
        labels = [p[0] for p in photos[3:-1]]
        local = json.loads((scan / "scan.json").read_text())["frames"]
        self.assertEqual(
            [v["clockwise_view"] for v in labels], [v["clockwise_view"] for v in local]
        )
        self.assertTrue(
            all(set(v) == {"clockwise_view", "approx_direction"} for v in labels)
        )
        self.assertTrue(all("bearing_deg" in v for v in local))
        self.assertEqual([p[1] for p in photos], [*VEHICLE, *samples, current])
        self.assertTrue(all("image_id" not in label for label, _ in photos[:-1]))
        self.assertEqual(photos[-1][0]["image_id"], 1)
        self.assertEqual(first[:-2], second[:-2])
        self.assertTrue(json.loads(second[-2]["text"])["validation_errors"])
        executor = self.labeled_photos(first)
        self.assertEqual(
            [p[1] for p in executor],
            [*VEHICLE, (scan / "overview.jpg").read_bytes(), current],
        )
        self.assertIn("clockwise_overview", executor[3][0])
        self.assertEqual(executor[-1][0], photos[-1][0])
        ctx = json.loads(first[-2]["text"])
        self.assertEqual(ctx["plan"], EXPERT["plan"])
        self.assertNotIn("scan_clockwise", ctx["capabilities"])

    def test_probable_after_sweep(self):
        self.frame.update(jpg=self.camera(0), expertKey=None)
        request = dict(
            FIRST,
            body_position=BODY,
            action=dict(type="scan_clockwise"),
            turn_clearance=dict(
                sides="Both sides clear in image 1.", rear="Clear prior path."
            ),
        )
        (self.path / "0.answer").write_text(json.dumps(request))
        for _ in range(250):
            state = self.step()
            if state["cmd"] or state["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.sweep(state)
        action = dict(
            type="finish",
            status="probable",
            prior_evidence="Image 1 supports arrival.",
            uncertainty="Current angle obscures the target.",
            contradiction=False,
        )
        end = dict(
            action=action,
            body_position=BODY,
            localized=True,
            observation="Prior evidence remains consistent.",
            reference_ids=[1, 2],
            plan_update=dict(current_state="Located.", remaining_plan="None"),
        )
        state, req = self.play(
            [
                request,
                dict(end, reference_ids=[2]),
                dict(end, action=dict(action, contradiction=True)),
                end,
            ]
        )
        self.assertEqual(state["outcome"], "probable")
        ctx = json.loads(req[-1]["messages"][-1]["content"][-2]["text"])
        self.assertEqual(len(ctx["validation_errors"]), 2)

    def test_model_scan_and_independent_review(self):
        self.frame.update(jpg=self.camera(0), expertKey=None)
        request = dict(
            FIRST,
            body_position=BODY,
            action=dict(type="scan_clockwise"),
            turn_clearance=dict(
                sides="Both sides clear in image 1.", rear="Clear prior path."
            ),
        )
        (self.path / "0.answer").write_text(json.dumps(request))
        for _ in range(250):
            state = self.step()
            if state["cmd"] or state["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.sweep(state)
        question = dict(
            action=dict(type="request_analysis"), observation="Check the side aisle."
        )
        report = dict(
            FIRST["decision_summary"], evidence="Images 1 and 2 show the aisle."
        )
        end = GUIDES["review"]["example"]
        state, req = self.play([request, question, report, end])
        self.assertIn("ask_user", state["lines"][-1])
        self.assertEqual(len(req[2]["messages"]), 2)
        review = req[2]["messages"][1]["content"]
        self.assertNotIn(question["observation"], json.dumps(review))
        labels = [label for label, _ in self.labeled_photos(review)]
        self.assertIn("vehicle_reference", labels[0])
        self.assertEqual(labels[3]["image_id"], 1)
        self.assertIn("clockwise_overview", labels[4])
        self.assertEqual(labels[5]["image_id"], 2)
        self.assertEqual(labels[5]["previous_action"], request["action"])
        ctx = json.loads(req[3]["messages"][-1]["content"][-2]["text"])
        self.assertEqual(ctx["independent_review"], report)
        self.assertEqual(ctx["current_image_id"], 2)

    def test_unconfirmed_return_blocks_both_providers(self):
        self.sweep(self.step(scanFirst=True, jpg=self.camera(0)))
        # A matching final moving frame is insufficient if the settled camera
        # points somewhere else. Neither planner nor executor may be called.
        self.frame.update(jpg=self.camera(90))
        state, _ = self.play([])
        self.assertIn("Stopped:", state["lines"][-1])
        self.assertFalse(list(self.navigation.rglob("scan.json")))

    def check_scan_delivery(self, scan_format):
        # Only the launch packet selects the format. Trigger a same-frame retry,
        # one synthetic waypoint result and an independent review of image 2.
        samples = self.sweep(
            self.step(scanFirst=True, scanFormat=scan_format, jpg=self.camera(0))
        )
        self.frame.pop("scanFormat")
        retry = dict(action=dict(type="ask_user", message="Missing state."))
        move = dict(
            body_position=BODY,
            action=dict(type="move_to", image_id=1, point_pct=[50, 70]),
            localized=True,
            observation="Clear aisle in image 1.",
            plan_update=dict(current_state="Facing the aisle."),
        )
        question = dict(
            action=dict(type="request_analysis"),
            observation="Verify the new viewpoint.",
        )
        report = dict(
            FIRST["decision_summary"], evidence="Images 1 and 2 show the aisle."
        )
        answers = [EXPERT, retry, move, question, report, GUIDES["review"]["example"]]
        for i, answer in enumerate(answers):
            (self.path / f"{i}.answer").write_text(json.dumps(answer))

        panoramas = []
        targets = []
        for _ in range(250):
            state = self.step()
            if "panorama" in state:
                self.assertIn("Clockwise scan complete", " ".join(state["lines"]))
                panoramas.append(base64.b64decode(state["panorama"], validate=True))
            if state["cmd"]:
                self.assertEqual(state["cmd"]["op"], "target")
                targets.append(state["cmd"]["id"])
                self.frame.update(
                    id=11,
                    msg="Within 5 cm of the selected floor point",
                    jpg=self.camera(4),
                )
            if state["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.assertEqual(targets, [9])
        self.assertEqual(state["phase"], "Finished")
        self.assertIn("ask_user", state["lines"][-1])
        req = [json.loads(f.read_text()) for f in sorted(self.path.glob("*.request"))]
        self.assertEqual(len(req), len(answers))
        self.assertEqual([r["model"] for r in req].count("gpt-6.3-astra"), 1)
        for request in req:
            for message in request["messages"]:
                content = message["content"]
                text = (
                    content
                    if isinstance(content, str)
                    else " ".join(part.get("text", "") for part in content)
                )
                self.assertNotRegex(
                    text,
                    r"_cm|_deg|board_frame_seq|_monotonic_s|\d\s*(?:cm|m|deg(?:rees)?)\b",
                )
        route, first, corrected, followup, review, final = [
            r["messages"][1]["content"] for r in req
        ]
        self.assertEqual(first[:-2], corrected[:-2])
        self.assertTrue(json.loads(corrected[-2]["text"])["validation_errors"])
        self.assertEqual(json.loads(corrected[-2]["text"])["current_image_id"], 1)
        self.assertEqual(
            json.loads(req[-1]["messages"][-1]["content"][-2]["text"])[
                "independent_review"
            ],
            report,
        )

        run = next(self.navigation.iterdir())
        scan = run / "scan-0001"
        self.assertIn("Within 5 cm", (run / "history.jsonl").read_text())
        self.assertIn("Local waypoint reached", json.dumps(req[-1]))
        if scan_format == "panorama":
            panorama = (scan / "panorama.jpg").read_bytes()
            self.assertEqual(panoramas, [panorama])
            with Image.open(io.BytesIO(panorama)) as image:
                self.assertEqual((image.format, image.width), ("JPEG", 2048))
                image.load()
            expected = [panorama]
        else:
            self.assertFalse(panoramas)
            expected = samples
        for parts in (route, first, corrected, followup, review, final):
            photos = self.labeled_photos(parts)
            if parts is review:
                label, photo = photos.pop()
                self.assertEqual(label["image_id"], 2)
                self.assertEqual(photo, (run / "0002.jpg").read_bytes())
            self.assertIn("vehicle_reference", photos[0][0])
            self.assertEqual(photos[-1][0]["image_id"], 1)
            self.assertTrue(all("image_id" not in label for label, _ in photos[:-1]))
            self.assertEqual(
                [photo for _, photo in photos],
                [*VEHICLE, *expected, (run / "0001.jpg").read_bytes()],
            )
            if scan_format == "panorama":
                self.assertIn("clockwise_panorama", photos[3][0])
            else:
                labels = [label for label, _ in photos[3:-1]]
                self.assertEqual(
                    [v["clockwise_view"] for v in labels],
                    list(range(1, len(samples) + 1)),
                )
                self.assertEqual(labels[0]["approx_direction"], "front")
                self.assertIn("rear", [v["approx_direction"] for v in labels])
                angles = [
                    v["bearing_deg"]
                    for v in json.loads((scan / "scan.json").read_text())["frames"]
                ]
                self.assertEqual(angles[0], 0)
                self.assertTrue(all(a < b for a, b in zip(angles, angles[1:])))

    def test_panorama_handoff_retry_and_review(self):
        self.check_scan_delivery("panorama")

    def test_frames_handoff_retry_and_review(self):
        self.check_scan_delivery("frames")

    def test_panorama_unconfirmed_after_stop(self):
        self.sweep(self.step(scanFirst=True, scanFormat="panorama", jpg=self.camera(0)))
        self.frame.update(jpg=self.camera(90))
        for _ in range(150):
            state = self.step()
            self.assertNotIn("panorama", state)
            self.assertIsNone(state["cmd"])
            if state["phase"] == "Finished":
                break
            time.sleep(0.02)
        self.assertEqual(state["phase"], "Finished")
        self.assertIn("Stopped:", state["lines"][-1])
        self.assertFalse(list(self.path.glob("*.request")))
        self.assertFalse(list(self.navigation.rglob("panorama.jpg")))

    def test_invalid_scan_format_never_commands_motion(self):
        packet = dict(self.frame, scanFirst=True, scanFormat="invalid", seq=1)
        output, _ = self.proc.communicate(json.dumps(packet) + "\n", timeout=5)
        if output.strip():
            state = json.loads(output)
            self.assertEqual(state["phase"], "Finished")
            self.assertIsNone(state["cmd"])
        else:
            self.assertNotEqual(self.proc.returncode, 0)
        self.assertFalse(list(self.path.glob("*.request")))

    def lose_overlap(self, **opts):
        first = self.step(
            scanFirst=True, scanFormat="panorama", jpg=self.camera(0), **opts
        )
        self.assertEqual(first["cmd"]["op"], "turn")
        samples = [first["sample"]]
        for angle in range(8, 65, 8):
            state = self.step(id=8, turn="r", active=True, jpg=self.camera(angle))
            self.assertEqual(state["cmd"]["op"], "hold")
            if "sample" in state:
                samples.append(state["sample"])
        self.assertEqual(len(samples), 2)
        buf = io.BytesIO()
        Image.new("RGB", (640, 360)).save(buf, "JPEG")
        blank = base64.b64encode(buf.getvalue()).decode()
        for _ in range(2):
            self.assertIsNone(self.step(jpg=blank)["cmd"])
        stop = self.step(jpg=blank)
        self.assertEqual(stop["cmd"], dict(op="stop", id=8))
        self.assertEqual(stop["phase"], "Stopping")
        self.assertFalse(list(self.path.glob("*.request")))
        self.frame.update(id=9, turn=None, active=False, jpg=self.camera(72))
        return [base64.b64decode(s["jpg"]) for s in samples]

    def test_partial_scan_requires_stopped_recovery(self):
        samples = self.lose_overlap()
        bad = dict(
            action=dict(type="move_to", image_id=1, point_pct=[50, 70]),
            plan_update=dict(current_state="Facing the aisle."),
            localized=True,
        )
        help_reply = dict(
            action=dict(type="ask_user", message="Check rear clearance."),
            observation="Heading unknown.",
            localized=False,
            plan_update=dict(current_state="Unconfirmed heading at image 1."),
        )
        state, requests = self.play([EXPERT, bad, help_reply])
        self.assertIn("ask_user", state["lines"][-1])
        scan = next(self.navigation.glob("*/scan-0001"))
        self.assertFalse((scan / "panorama.jpg").exists())
        self.assertFalse((scan / "scan.json").exists())
        meta = json.loads((scan / "partial.json").read_text())
        self.assertFalse(meta["summary"]["complete"])
        self.assertEqual(meta["summary"]["scan_format"], "frames")
        self.assertEqual(meta["summary"]["requested_format"], "panorama")
        self.assertEqual(len(meta["summary"]["unmatched_seq_ranges"]), 1)
        for req in requests:
            photos = self.labeled_photos(req["messages"][1]["content"])
            self.assertEqual([data for _, data in photos[3:-1]], samples)
            self.assertFalse(any("bearing_deg" in label for label, _ in photos))
            self.assertEqual(photos[-1][0]["image_id"], 1)
            self.assertFalse(photos[-1][0]["preceding_scan"]["complete"])
        ctx = json.loads(requests[-1]["messages"][-1]["content"][-2]["text"])
        self.assertTrue(ctx["partial_scan"])
        self.assertTrue(ctx["validation_errors"])
        self.assertTrue(
            set(ctx["capabilities"]).isdisjoint({"move_to", "finish", "scan_clockwise"})
        )

    def test_partial_scan_cancel_during_stop_never_uploads(self):
        self.lose_overlap()
        self.assertEqual(self.step(cancel=True)["phase"], "Finished")
        self.assertFalse(list(self.path.glob("*.request")))

    def test_partial_scan_offline(self):
        self.lose_overlap(mode="scan", infermeshKey="", expertKey=None)
        state, _ = self.play([])
        self.assertIn("Partial clockwise scan", state["lines"][-1])
        self.assertTrue(list(self.navigation.rglob("partial.json")))

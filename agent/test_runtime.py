import json
import tempfile
import unittest
from pathlib import Path

from agent.runtime import capabilities, run, scripted, validate


class RuntimeTest(unittest.TestCase):
    def simulate(self, decide=scripted, weak=True):
        with tempfile.TemporaryDirectory() as tmp:
            result = run(Path(tmp), decide, weak)
            folder = next(Path(tmp).iterdir())
            records = [json.loads(line) for line in (folder/"history.jsonl").read_text().splitlines()]
            self.assertEqual(len(list(folder.glob("*.png"))), sum(r["kind"]=="event" for r in records))
            return result, records

    def test_clear(self):
        self.assertEqual(self.simulate(weak=False)[0], "finish")

    def test_recovery(self):
        result, records = self.simulate()
        self.assertEqual(result, "finish")
        requests = [r["context"] for r in records if r["kind"]=="request"]
        self.assertEqual([c["current_image_id"] for c in requests if "manual_move" in c["capabilities"]],[4])
        self.assertEqual(requests[3]["image_ids"],[3,4])
        self.assertEqual(requests[4]["image_ids"],[1,4,5])
        self.assertEqual(len([r for r in records if r["kind"]=="event"]),7)

    def test_invalid(self):
        for raw in ('invalid','{"action":{"type":"manual_move","direction":"A","duration_ms":100}}'):
            result, records = self.simulate(lambda *_: raw)
            self.assertEqual(result,"INVALID_RESPONSE")
            self.assertFalse(any(r["kind"]=="accepted" for r in records))

    def test_parameters(self):
        ctx = dict(current_image_id=2,capabilities=capabilities("INSUFFICIENT_TEXTURE",3,0))
        for a in [dict(type="move_to",image_id=1,point=[500,750]),
                  dict(type="move_to",image_id=2,point=[500,0]),
                  dict(type="manual_move",direction="A",duration_ms=301),
                  dict(type="rotate",degrees=360)]:
            with self.assertRaises(ValueError):
                validate(dict(action=a),ctx)

    def test_limits(self):
        self.assertNotIn("manual_move",capabilities("INSUFFICIENT_TEXTURE",3,3))
        self.assertNotIn("manual_move",capabilities("PATH_BLOCKED",4,0))
        self.assertEqual(self.simulate(lambda *_:'{"action":{"type":"observe"}}')[0],"LIMIT")

    def test_usage_includes_retries(self):
        replies = iter([("bad", 10, 0), ('{"action":{"type":"finish"}}', 0, 30)])

        def mock_api(*args):
            content, hit, miss = next(replies)
            return dict(choices=[dict(message=dict(content=content))],
                        usage=dict(prompt_tokens=hit+miss, completion_tokens=5,
                                   prompt_cache_hit_tokens=hit, prompt_cache_miss_tokens=miss))

        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run(Path(tmp), mock_api), "finish")
            folder = next(Path(tmp).iterdir())
            stats = json.loads((folder/"usage.json").read_text())
            self.assertEqual(stats["calls"], 2)
            self.assertEqual(stats["total_tokens"], 50)
            self.assertEqual(stats["cache_hit_percent"], 25)
            self.assertEqual(stats["estimated_usd_range"], [0.00001053, 0.00002106])
            records = [json.loads(line) for line in (folder/"history.jsonl").read_text().splitlines()]
            responses = [r for r in records if r["kind"] == "response"]
            self.assertEqual(responses[0]["metrics"]["cache_hit_percent"], 100)
            self.assertEqual(responses[1]["usage"]["prompt_tokens"], 30)

    def test_unknown_usage(self):
        from agent.metrics import summarize
        stats = summarize([dict(usage=None, images=1, elapsed_ms=20)])
        for key in ("total_tokens", "cache_hit_percent", "estimated_usd_range"):
            self.assertIsNone(stats[key])

    def test_stable_prefix_and_independent_omissions(self):
        from agent.runtime import timeline, image_part
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp)/str(i) for i in (1, 2)]
            for path in paths:
                path.write_bytes(path.name.encode())
            events = [dict(image_id=i, event_id=i) for i in (1, 2)]
            first = timeline(dict(task="test", history=events[:1], image_ids=[1]), paths[:1])
            ctx = dict(task="test", history=events, image_ids=[1, 2], current_image_id=2)
            second = timeline(ctx, paths)
            self.assertEqual(first[:-1], second[:len(first)-1])
            retry = timeline(dict(ctx, validation_error="retry"), paths)
            self.assertEqual(second[:-1], retry[:-1])
            parts = timeline(dict(ctx, history=events[1:]), paths)
            self.assertEqual(json.loads(parts[1]["text"]), {"image_id": 1})
            self.assertEqual(parts[2], image_part(paths[0]))
            parts = timeline(dict(ctx, image_ids=[2]), paths[1:])
            self.assertEqual(json.loads(parts[1]["text"]), events[0])
            self.assertEqual(parts[-2], image_part(paths[1]))

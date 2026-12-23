"""Paired DeepSeek layout benchmark on a fixed seven-frame synthetic replay."""
import getpass
import json
import os
import tempfile
import time
from pathlib import Path

from agent.metrics import summarize
from agent.runtime import cloud, encode, image_part, run, scripted, text_part, timeline, validate


def legacy(ctx, images):
    return [text_part(ctx)] + [image_part(path) for path in images]


def fixture(ctx, images):
    reply = json.loads(scripted(ctx, images))
    reply.pop("context_advice")
    return encode(reply)


def score(records):
    # Compare only action types. Point accuracy requires a different simulator.
    totals = {}
    for name in ("legacy", "timeline"):
        group = [r for r in records if r["layout"] == name]
        totals[name] = dict(summarize(group),
            valid=sum(r["action"] != "invalid" for r in group),
            matched=sum(r["action"] == r["expected"] for r in group))
    return totals


def main():
    key = os.getenv("DEEPSEEK_API_KEY") or getpass.getpass("DeepSeek API key: ")
    root = Path("runs")
    root.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=root))
    run(folder, fixture)
    history = next(folder.glob("*/history.jsonl"))
    records = [json.loads(line) for line in history.read_text().splitlines()]
    contexts = [r["context"] for r in records if r["kind"] == "request"]
    expected = [r["action"]["type"] for r in records if r["kind"] == "accepted"]
    results = []
    for i, ctx in enumerate(contexts):
        images = [history.parent / f"{n:04}.png" for n in ctx["image_ids"]]
        layouts = [legacy, timeline]
        if i % 2:
            layouts.reverse()
        for layout in layouts:
            start = time.perf_counter()
            result = cloud(key, ctx, images, layout)
            elapsed = round(1000 * (time.perf_counter() - start), 2)
            raw = result["choices"][0]["message"]["content"]
            try:
                action = validate(json.loads(raw), ctx)["type"]
            except (ValueError, TypeError):
                action = "invalid"
            name = layout.__name__
            call = dict(images=len(images), elapsed_ms=elapsed, usage=result.get("usage"))
            row = dict(layout=name, turn=i+1, action=action, expected=expected[i], content=raw, **call)
            results.append(row)
            with (folder/"benchmark.jsonl").open("a") as f:
                print(encode(row), file=f)
            print(i+1, name, action, summarize([call])["cache_hit_percent"], flush=True)
    totals = score(results)
    (folder/"summary.json").write_text(encode(totals)+"\n")
    print(folder, totals)


if __name__ == "__main__":
    main()

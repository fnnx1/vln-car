"""Simulator transport only. Rust owns the mission and all action decisions."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Mission:
    def __init__(self, key):
        self.phase = "Waiting"
        self.lines = []
        self.key = key
        self.proc = subprocess.Popen(
            [ROOT / "agent/target/release/vln-agent", "--sim"],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )

    def step(self, data, state):
        first = self.phase == "Waiting"
        packet = dict(state, jpg=data["jpg"], session=data["session"],
                      cancel=bool(data.get("cancelAgent") or (not first and data.get("cmd"))))
        if first:
            packet.update(key=self.key, task=data["task"])
            self.key = None
        try:
            self.proc.stdin.write(json.dumps(packet).encode() + b"\n")
            self.proc.stdin.flush()
            result = json.loads(self.proc.stdout.readline())
        except (OSError, ValueError):
            result = dict(phase="Finished", lines=self.lines + ["Agent process stopped"],
                          cmd={"op": "stop"})
        self.phase, self.lines = result["phase"], result["lines"]
        state["agent"] = result
        if self.phase == "Finished":
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc.wait()

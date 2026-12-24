"""Simulator transport only. Rust owns the mission and all action decisions."""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Mission:
    def __init__(self, key, expert_key, mode, scan_first, executor):
        self.phase = "Waiting"
        self.link_lost = False
        self.lines = []
        self.launch = dict(expertKey=expert_key, mode=mode, scanFirst=scan_first, executor=executor)
        self.launch["deepseekKey" if executor == "official" else "infermeshKey"] = key
        self.proc = subprocess.Popen(
            [ROOT / "agent/target/release/vln-agent", "--sim"],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )

    def close(self):
        if self.phase != "Finished":
            self.lines.append("Stopped: Simulation link expired")
            self.phase = "Finished"
        self.proc.stdin.close()
        self.proc.stdout.close()
        self.proc.wait()

    def step(self, data, state):
        first = self.phase == "Waiting"
        packet = dict(state, jpg=data["jpg"], session=data["session"],
                      pauseAgent=bool(data.get("pauseAgent") or self.link_lost),
                      resumeAgent=data.get("resumeAgent") is True,
                      cancel=bool(data.get("cancelAgent") or (not first and data.get("cmd"))))
        self.link_lost = False
        if first:
            packet.update(self.launch, task=data["task"], scanFormat=data.get("scanFormat", "auto"),
                          requireTravel=data.get("requireTravel") is True)
            self.launch = None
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
            self.close()

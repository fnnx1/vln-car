"""Loopback-only Three.js camera and virtual ZLink bridge, one scene at a time."""
import sys
import threading
import json
import os
import platform
import pty
import re
import subprocess
import tempfile
import time
import tty
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NEUTRAL = [0] * 4
FRAME = re.compile(b"".join(b"#%03dP([0-9]{4})T0000!" % i for i in range(6, 10)))


class Bus:
    def __init__(self, master):
        self.master = master
        os.set_blocking(master, False)
        self.buffer = b""
        self.wheels = NEUTRAL

    def read(self):
        while True:
            try:
                self.buffer += os.read(self.master, 4096)
            except BlockingIOError:
                break
        while len(self.buffer) >= 60:
            packet = FRAME.match(self.buffer)
            if not packet:
                raise ValueError("bad ZLink frame")
            self.wheels = [int(v) - 1500 for v in packet.groups()]
            self.buffer = self.buffer[60:]
        return self.wheels


class Simulator(ThreadingHTTPServer):
    def expire(self, now):
        if now >= self.until:
            self.command = None
            if self.mission and self.mission.phase != "Finished":
                self.mission.link_lost = True

    def service_actions(self):
        # A hidden or disconnected browser will no longer send /step.
        # Drop queued motion. The same session can resume from a fresh frame.
        with self.lock:
            self.expire(time.monotonic())


class Handler(SimpleHTTPRequestHandler):
    def log_request(self, *args):
        pass

    def do_POST(self):
        self.connection.settimeout(2)
        with self.server.lock:
            self.step()

    def step(self):
        if (self.path != "/step" or self.headers.get("Host") != ADDRESS
                or self.headers.get("Origin") != "http://"+ADDRESS):
            return self.send_error(403)
        n = int(self.headers.get("Content-Length", 0))
        if not 0 < n < 1_000_000:
            return self.send_error(400)
        data = json.loads(self.rfile.read(n))
        # Do not interleave two browser cameras in one tracking history.
        now = time.monotonic()
        self.server.expire(now)
        if now < self.server.until and self.server.owner != data["session"]:
            return self.send_error(409)
        if now >= self.server.until:
            if self.server.owner != data["session"] and self.server.mission:
                if self.server.mission.phase != "Finished":
                    self.server.mission.close()
                self.server.mission = None
            self.server.owner = data["session"]
            self.server.command = {"op": "stop"}
            if data.get("cmd", {}) and data["cmd"].get("op") != "stop":
                data.pop("cmd")
        if data.get("pauseAgent") or data.get("cancelAgent"):
            self.server.command = {"op": "stop"}
            data.pop("cmd", None)
        self.server.until = now + 1
        floor = self.server.floor
        floor.stdin.write(json.dumps(dict(jpg=data["jpg"], cmd=data.get("cmd") or self.server.command)).encode()+b"\n")
        floor.stdin.flush()
        state = json.loads(floor.stdout.readline())
        wheels = self.server.bus.read()
        state["wheels"] = wheels if state["active"] else NEUTRAL
        if self.server.agent:
            mission = self.server.mission
            if data.get("startAgent") and (not mission or mission.phase == "Finished"):
                mode = data.get("mode", "navigate")
                if mode not in ("navigate", "scan", "plan"):
                    return self.send_error(400)
                executor = data.get("executor", "deepseek")
                if executor not in ("official", "deepseek", "qwen"):
                    return self.send_error(400)
                if data.get("scanFormat", "auto") not in ("auto", "panorama", "frames"):
                    return self.send_error(400)
                needs_key = mode == "navigate"
                use_expert = mode == "plan" or (mode == "navigate" and data.get("expert") is True)
                if use_expert and not self.server.expert_key:
                    return self.send_error(400)
                if mode == "scan":
                    data["task"] = "Clockwise scan only"
                task = data.get("task")
                field = "deepseekKey" if executor == "official" else "infermeshKey"
                key = self.server.keys[field] or data.pop(field, "")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 500:
                    return self.send_error(400)
                if needs_key and (not isinstance(key, str) or not key.strip() or len(key)>512):
                    return self.send_error(400)
                if state["active"] or state["turn"] or state["xy"]:
                    return self.send_error(409)
                if needs_key:
                    self.server.keys[field] = key.strip()
                mission = self.server.mission = Mission(
                    self.server.keys[field] if needs_key else "",
                    self.server.expert_key if use_expert else None,
                    mode, data.get("scanFirst") is True, executor)
            if mission and mission.phase != "Finished":
                mission.step(data, state)
            else:
                state["agent"] = dict(phase="Finished" if mission else "Waiting",
                                      lines=mission.lines if mission else [], cmd=None)
            state["agent"]["keyReady"] = {k: bool(v) for k,v in self.server.keys.items()}
            state["agent"]["expertReady"] = bool(self.server.expert_key)
            self.server.command = state["agent"].pop("cmd")
            state["agent"]["hold"] = (self.server.command or {}).get("op") == "hold"
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    if platform.machine() != "x86_64":
        raise SystemExit("Desktop x86_64 simulation only")
    agent = "--agent" in sys.argv
    official = os.environ.pop("DEEPSEEK_API_KEY", "").strip()
    key = os.environ.pop("INFERMESH_API_KEY", "").strip()
    expert_key = os.environ.pop("LUCIFERAI_API_KEY", "").strip()
    if agent and "--prompt-key" in sys.argv and not key:
        import getpass
        if not sys.stdin.isatty():
            raise SystemExit("An interactive terminal is required for --prompt-key")
        key = getpass.getpass("InferMesh key (hidden) ").strip()
    port = 8787
    if agent:
        from agent.bridge import Mission
        subprocess.run(["cargo", "build", "--release", "--locked"], cwd=ROOT / "agent", check=True)
        (ROOT/"runs").mkdir(exist_ok=True)
        port = int(os.environ.get("VLN_SIM_PORT", 8796))
    ADDRESS = f"127.0.0.1:{port}"
    os.chdir(ROOT / "sim")
    for folder in [ROOT, ROOT / "native"]:
        subprocess.run(["cargo", "build", "--locked"], cwd=folder, check=True)
    with Simulator(("127.0.0.1", port), Handler) as server, tempfile.TemporaryDirectory() as tmp:
        master, slave = pty.openpty()
        tty.setraw(slave)
        Path(tmp, "motor").symlink_to(ROOT / "target/debug/vln-car")
        server.agent, server.mission = agent, None
        server.keys = dict(deepseekKey=official, infermeshKey=key) if agent else {}
        server.expert_key = expert_key if agent else ""
        server.bus = Bus(master)
        server.lock = threading.Lock()
        server.owner, server.until = None, 0
        with subprocess.Popen([ROOT/"native/target/debug/floor", "--room", os.ttyname(slave)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=tmp) as server.floor:
            print(f"http://{ADDRESS}/", flush=True)
            try:
                server.serve_forever(poll_interval=0.1)
            finally:
                if server.mission and server.mission.phase != "Finished":
                    server.mission.close()
                server.floor.stdin.close()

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
        if self.server.owner != data["session"]:
            if time.monotonic() < self.server.until:
                return self.send_error(409)
            self.server.owner = data["session"]
            self.server.command = None
            data["cmd"] = {"op": "stop"}
        self.server.until = time.monotonic() + 1
        floor = self.server.floor
        floor.stdin.write(json.dumps(dict(jpg=data["jpg"], cmd=data.get("cmd") or self.server.command)).encode()+b"\n")
        floor.stdin.flush()
        state = json.loads(floor.stdout.readline())
        wheels = self.server.bus.read()
        state["wheels"] = wheels if state["active"] else NEUTRAL
        if self.server.agent:
            mission = self.server.mission
            if data.get("startAgent") and (not mission or mission.phase == "Finished"):
                task = data.get("task")
                key = self.server.key or data.pop("key", "")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 500:
                    return self.send_error(400)
                if not isinstance(key, str) or not key.strip() or len(key)>512:
                    return self.send_error(400)
                if state["active"] or state["turn"] or state["xy"]:
                    return self.send_error(409)
                self.server.key = key.strip()
                mission = self.server.mission = Mission(self.server.key)
            if mission and mission.phase != "Finished":
                mission.step(data, state)
            else:
                state["agent"] = dict(phase="Finished" if mission else "Waiting",
                                      lines=mission.lines if mission else [], cmd=None)
            state["agent"]["needsKey"] = not self.server.key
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
    port = 8787
    if agent:
        from agent.bridge import Mission
        subprocess.run(["cargo", "build", "--release", "--locked"], cwd=ROOT / "agent", check=True)
        (ROOT/"runs").mkdir(exist_ok=True)
        key = os.environ.pop("DEEPSEEK_API_KEY", "").strip()
        port = int(os.environ.get("VLN_SIM_PORT", 8796))
    ADDRESS = f"127.0.0.1:{port}"
    os.chdir(ROOT / "sim")
    for folder in [ROOT, ROOT / "native"]:
        subprocess.run(["cargo", "build", "--locked"], cwd=folder, check=True)
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server, tempfile.TemporaryDirectory() as tmp:
        master, slave = pty.openpty()
        tty.setraw(slave)
        Path(tmp, "motor").symlink_to(ROOT / "target/debug/vln-car")
        server.agent, server.mission, server.key = agent, None, key if agent else ""
        server.bus = Bus(master)
        server.lock = threading.Lock()
        server.owner, server.until = None, 0
        with subprocess.Popen([ROOT/"native/target/debug/floor", "--room", os.ttyname(slave)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=tmp) as server.floor:
            print(f"http://{ADDRESS}/", flush=True)
            try:
                server.serve_forever()
            finally:
                server.floor.stdin.close()

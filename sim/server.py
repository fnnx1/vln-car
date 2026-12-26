"""Loopback-only Three.js camera and virtual ZLink bridge, one scene at a time."""

import sys
import threading
import json
import os
import platform
import pty
import re
import secrets
import signal
from contextlib import contextmanager
from urllib.parse import urlsplit
from http.client import HTTPConnection, HTTPException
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
            if not self.server.floor.stdin.closed:
                self.step()

    def step(self):
        if (
            self.path != "/step"
            or self.headers.get("Host") != ADDRESS
            or self.headers.get("Origin") != "http://" + ADDRESS
        ):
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
        floor.stdin.write(
            json.dumps(
                dict(jpg=data["jpg"], cmd=data.get("cmd") or self.server.command)
            ).encode()
            + b"\n"
        )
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
                use_expert = mode == "plan" or (
                    mode == "navigate" and data.get("expert") is True
                )
                if use_expert and not self.server.expert_available:
                    return self.send_error(400)
                if mode == "scan":
                    data["task"] = "Clockwise scan only"
                task = data.get("task")
                field = "deepseekKey" if executor == "official" else "infermeshKey"
                enhanced = needs_key and data.get("da3") is True
                if enhanced and (
                    data.get("widthGuides") is True or not self.server.proxy_enabled
                ):
                    return self.send_error(400)
                if self.server.proxy_enabled:
                    key = self.server.proxy_token
                else:
                    key = self.server.keys[field] or data.pop(field, "")
                if not isinstance(task, str) or not 1 <= len(task.strip()) <= 500:
                    return self.send_error(400)
                if needs_key and (
                    not isinstance(key, str) or not key.strip() or len(key) > 512
                ):
                    return self.send_error(400)
                if state["active"] or state["turn"] or state["xy"]:
                    return self.send_error(409)
                if needs_key and not enhanced:
                    self.server.keys[field] = key.strip()
                mission = self.server.mission = Mission(
                    key.strip() if needs_key else "",
                    (
                        "proxy"
                        if self.server.proxy_enabled and self.server.expert_available
                        else self.server.expert_key
                    )
                    if use_expert
                    else None,
                    mode,
                    data.get("scanFirst") is True,
                    executor,
                    enhanced,
                    self.server.proxy_url if self.server.proxy_enabled else "",
                    self.server.proxy_token if self.server.proxy_enabled else "",
                )
            if mission and mission.phase != "Finished":
                mission.step(data, state)
            else:
                state["agent"] = dict(
                    phase="Finished" if mission else "Waiting",
                    lines=mission.lines if mission else [],
                    cmd=None,
                )
            state["agent"]["da3Configured"] = bool(self.server.proxy_enabled)
            state["agent"]["proxyModels"] = self.server.proxy_models
            state["agent"]["proxyConfigured"] = bool(self.server.proxy_enabled)
            state["agent"]["keyReady"] = {
                k: bool(v) for k, v in self.server.keys.items()
            }
            state["agent"]["expertReady"] = self.server.expert_available
            self.server.command = state["agent"].pop("cmd")
            state["agent"]["hold"] = (self.server.command or {}).get("op") == "hold"
        body = json.dumps(state).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def local_proxy(enabled, config, token):
    url = os.environ.get("VLN_PROXY_URL", "http://127.0.0.1:8798/v1/chat/completions")
    parsed = urlsplit(url)
    if (
        not enabled
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.port != 8798
    ):
        yield url
        return
    env = dict(os.environ, VLN_PROXY_TOKEN=token, VLN_PROXY_CONFIG=str(config))
    runs = ROOT / "runs"
    logs = runs / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    wrapper = runs / "geometry/py"
    command = ["bash", "py"] if wrapper.is_file() else [sys.executable]
    with open(logs / "proxy.log", "ab") as log:
        process = subprocess.Popen(
            [*command, str(ROOT / "agent/da3_proxy.py")],
            cwd=wrapper.parent if wrapper.is_file() else ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        # A previous process listening on the same port is not our proxy.
        deadline = time.monotonic() + 30
        while process.poll() is None and time.monotonic() < deadline:
            probe = HTTPConnection("127.0.0.1", 8798, timeout=0.5)
            try:
                probe.request("GET", "/health")
                response = probe.getresponse()
                if (
                    response.status == 200
                    and response.read(32) == str(process.pid).encode()
                ):
                    break
            except (OSError, HTTPException):
                pass
            finally:
                probe.close()
            time.sleep(0.1)
        else:
            raise SystemExit(
                "Local proxy failed to start. Check port 8798 and runs/logs/proxy.log"
            )
        yield url
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def stop_server(signum, frame):
    raise SystemExit(0)


if __name__ == "__main__":
    if platform.machine() != "x86_64":
        raise SystemExit("Desktop x86_64 simulation only")
    signal.signal(signal.SIGTERM, stop_server)
    agent = "--agent" in sys.argv
    proxy_config = Path(
        os.environ.get("VLN_PROXY_CONFIG", ROOT / "runs/proxy-config.json")
    ).resolve()
    proxy_models = []
    if proxy_config.exists():
        try:
            proxy_models = list(
                json.loads(proxy_config.read_text()).get("routes", {}).keys()
            )
        except (OSError, ValueError, TypeError):
            proxy_models = []
    official = os.environ.pop("DEEPSEEK_API_KEY", "").strip()
    os.environ.pop("VLN_DA3", None)
    token = (
        os.environ.pop("VLN_PROXY_TOKEN", "") or os.environ.pop("VLN_DA3_TOKEN", "")
    ).strip()
    if agent and proxy_models and not token:
        token = secrets.token_hex(32)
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

        subprocess.run(
            ["cargo", "build", "--release", "--locked"], cwd=ROOT / "agent", check=True
        )
        (ROOT / "runs").mkdir(exist_ok=True)
        port = int(os.environ.get("VLN_SIM_PORT", 8796))
    ADDRESS = f"127.0.0.1:{port}"
    os.chdir(ROOT / "sim")
    for folder in [ROOT, ROOT / "native"]:
        subprocess.run(["cargo", "build", "--locked"], cwd=folder, check=True)
    with (
        local_proxy(agent and proxy_models and token, proxy_config, token) as proxy_url,
        Simulator(("127.0.0.1", port), Handler) as server,
        tempfile.TemporaryDirectory() as tmp,
    ):
        master, slave = pty.openpty()
        tty.setraw(slave)
        Path(tmp, "motor").symlink_to(ROOT / "target/debug/vln-car")
        server.agent, server.mission = agent, None
        server.da3_token = token
        server.proxy_token = token
        server.proxy_url = proxy_url
        server.proxy_models = proxy_models
        server.proxy_enabled = bool(token and proxy_models)
        server.keys = dict(deepseekKey=official, infermeshKey=key) if agent else {}
        server.expert_key = expert_key if agent else ""
        server.expert_available = bool(
            server.proxy_enabled and "gpt-6.3-astra" in proxy_models
        ) or bool(server.expert_key)
        server.bus = Bus(master)
        server.lock = threading.Lock()
        server.owner, server.until = None, 0
        with subprocess.Popen(
            [ROOT / "native/target/debug/floor", "--room", os.ttyname(slave)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            cwd=tmp,
        ) as server.floor:
            print(f"http://{ADDRESS}/", flush=True)
            try:
                server.serve_forever(poll_interval=0.1)
            finally:
                with server.lock:
                    if server.mission and server.mission.phase != "Finished":
                        server.mission.close()
                    server.floor.stdin.close()

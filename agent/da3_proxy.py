"""Loopback VLN chat adapter. No mission state or motor access."""

import base64
import hmac
import http.client
import json
import math
import os
from pathlib import Path
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LIMIT = 48 << 20
NOTE = (
    "DA3 estimates for the straight footprint only. Bands run from farther "
    "floor to the bottom of the image. Each side describes an obstacle relative "
    "to that body edge. Intrusion suggests overlap or contact. Close means "
    "little margin. no_data or unstable_floor_scale means DA3 has no evidence "
    "there. It neither blocks nor clears the path. Indirect visual evidence "
    "can establish clearance. Even farther alone cannot. Check blind areas, "
    "steering and rear swing. Scale and obstacle detection can be wrong."
)


def margin(value):
    # The room profile has a 22 cm wide chassis. These are descriptive bins only.
    if value is None or not math.isfinite(value):
        return "no_data"
    if value <= 0:
        return "intrusion"
    if value <= 11:
        return "close"
    if value <= 22:
        return "nearby"
    return "farther"


def qualitative(result):
    if result["status"] == "unstable_floor_scale":
        return {"status": "unstable_floor_scale"}
    if result["status"] != "estimated":
        raise ValueError("Unknown depth status")
    bands = {60: "upper", 70: "middle", 80: "lower", 90: "bottom"}
    return {
        "status": "estimated",
        "slices": [
            dict(
                floor_band=bands[row["ground_y_pct"]],
                left=margin(row["left_cm"]),
                right=margin(row["right_cm"]),
            )
            for row in result["slices"]
        ],
    }


def enhance(body, infer):
    meta = body.pop("vln")
    number = meta["image_id"]
    if (
        type(number) is not int
        or number < 1
        or meta != dict(version=1, profile="room-v1", image_id=number)
    ):
        raise ValueError
    # Corrections may add text-only turns after the latest numbered photo.
    for message in reversed(body["messages"]):
        if message["role"] != "user":
            continue
        parts = message["content"]
        for i in reversed(range(len(parts))):
            if parts[i]["type"] != "text":
                continue
            try:
                event = json.loads(parts[i]["text"])
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict) or "image_id" not in event:
                continue
            if event["image_id"] != number or not (
                "board_frame_seq" in event or "motion_record" in event
            ):
                raise ValueError
            photo = parts[i + 1]
            url = photo["image_url"]["url"]
            prefix = "data:image/jpeg;base64,"
            if (
                photo["type"] != "image_url"
                or not url.startswith(prefix)
                or len(url) > 2 << 20
            ):
                raise ValueError
            data = base64.b64decode(url[len(prefix) :], validate=True)
            if not data.startswith(b"\xff\xd8"):
                raise ValueError
            result = dict(
                image_id=number, da3=qualitative(infer(data)), interpretation=NOTE
            )
            parts.insert(
                i + 2, dict(type="text", text=json.dumps(result, allow_nan=False))
            )
            return result
    raise ValueError


def load_routes(path=None):
    path = path or os.environ.get(
        "VLN_PROXY_CONFIG",
        Path(__file__).resolve().parents[1] / "runs/proxy-config.json",
    )
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    routes = cfg.get("routes", cfg)
    if not isinstance(routes, dict):
        raise ValueError("routes must be an object")
    return routes


def upstream(body):
    try:
        route = load_routes().get(body.get("model"))
    except (OSError, ValueError):
        return 503, b"{}"
    if not isinstance(route, dict):
        return 400, b"{}"
    url = route.get("url")
    key = route.get("api_key")
    if not isinstance(url, str) or not isinstance(key, str):
        return 503, b"{}"
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return 503, b"{}"
    path = parsed.path or "/v1/chat/completions"
    if parsed.query:
        path += "?" + parsed.query
    conn = (
        http.client.HTTPSConnection
        if parsed.scheme == "https"
        else http.client.HTTPConnection
    )(parsed.netloc, timeout=15)
    try:
        conn.connect()
        if body["model"] in ("deepseek-flash", "DeepSeek/DeepSeek-V4.1-Flash"):
            conn.sock.settimeout(None)
        else:
            conn.sock.settimeout(90)
        conn.request(
            "POST",
            path,
            json.dumps(body).encode(),
            {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        )
        response = conn.getresponse()
        data = response.read((4 << 20) + 1)
        status = response.status
        if 400 <= status < 600:
            print(f"Upstream HTTP {status}", flush=True)
            # Keep the InferMesh storage error distinguishable from ordinary 400s.
            prefix = b"prepare inline images failed: upload inline image: put object failed: status=500"
            if (
                status == 400
                and data.startswith(prefix)
                and b"No space left on device" in data
            ):
                return status, prefix + b" No space left on device"
            return status, b"{}"
        if not 200 <= status < 300 or len(data) > 4 << 20:
            return 502, b"{}"
        return status, data
    finally:
        conn.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data=b"{}"):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, str(os.getpid()).encode())
        return self.reply(404)

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.reply(404)
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.auth
        ):
            return self.reply(401)
        if not self.server.slots.acquire(False):
            return self.reply(503)
        try:
            self.connection.settimeout(15)
            size = int(self.headers["Content-Length"])
            if not 0 < size <= LIMIT or "Transfer-Encoding" in self.headers:
                return self.reply(413)
            body = json.loads(self.rfile.read(size))
            # Older planner requests omit stream. Chat Completions defaults to false.
            if (
                not isinstance(body, dict)
                or body.setdefault("stream", False) is not False
            ):
                return self.reply(400)
            start = time.monotonic()
            with self.server.gpu:
                if "vln" in body:
                    result = enhance(body, self.server.infer)
                else:
                    result = {"image_id": 0, "da3": {"status": "skipped"}}
            print(
                "Proxy model=%s image=%d status=%s elapsed_ms=%.1f"
                % (
                    body.get("model"),
                    result["image_id"],
                    result["da3"]["status"],
                    (time.monotonic() - start) * 1000,
                ),
                flush=True,
            )
            self.reply(*self.server.forward(body))
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            AttributeError,
            RecursionError,
        ):
            print("Proxy HTTP 400: invalid request or camera metadata", flush=True)
            self.reply(400)
        except (OSError, http.client.HTTPException):
            self.reply(502)
        except Exception:
            self.reply(500)
        finally:
            self.server.slots.release()


def server(infer, token, forward=upstream, port=8798):
    if not token:
        raise ValueError("Missing proxy token")
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.auth = ("Bearer " + token).encode("ascii")
    httpd.slots = threading.BoundedSemaphore(2)
    httpd.gpu = threading.Lock()
    httpd.infer = infer
    httpd.forward = forward
    return httpd


if __name__ == "__main__":
    from da3 import Depth

    token = os.environ.get("VLN_PROXY_TOKEN") or os.environ.get("VLN_DA3_TOKEN", "")
    with server(Depth(), token) as service:
        print("DA3 ready on loopback:8798", flush=True)
        service.serve_forever()

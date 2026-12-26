import base64
import http.client
import json
import threading
import unittest
from unittest.mock import patch

from agent.da3_proxy import margin, qualitative, server, upstream


def frame(i):
    label = json.dumps(dict(image_id=i, board_frame_seq=i * 10))
    data = base64.b64encode(b"\xff\xd8" + bytes([i])).decode()
    return dict(
        role="user",
        content=[
            dict(type="text", text=label),
            dict(
                type="image_url", image_url=dict(url="data:image/jpeg;base64," + data)
            ),
        ],
    )


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.body = dict(
            model="deepseek-flash",
            stream=False,
            vln=dict(version=1, profile="room-v1", image_id=2),
            messages=[
                frame(1),
                frame(2),
                dict(
                    role="user",
                    content=[dict(type="text", text="Correct the response")],
                ),
            ],
        )
        self.frames = []
        self.sent = []

        def forward(body):
            self.sent.append(body)
            return 200, b'{"choices":[]}'

        self.depth = dict(
            status="estimated",
            center_x_px=320,
            slices=[
                dict(ground_y_pct=70, half_width_px=66.2, left_cm=-4.6, right_cm=None)
            ],
        )
        self.http = server(
            lambda data: self.frames.append(data) or self.depth,
            "local",
            forward,
            port=0,
        )
        thread = threading.Thread(target=self.http.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)

    def post(self, token="local"):
        conn = http.client.HTTPConnection(*self.http.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(self.body),
            {"Authorization": "Bearer " + token},
        )
        return conn.getresponse()

    def test_qualitative_depth(self):
        self.assertEqual(
            [margin(n) for n in (None, float("nan"), -0.1, 0, 0.1, 11, 11.1, 22, 22.1)],
            [
                "no_data",
                "no_data",
                "intrusion",
                "intrusion",
                "close",
                "close",
                "nearby",
                "nearby",
                "farther",
            ],
        )
        self.assertEqual(
            qualitative(dict(self.depth, status="unstable_floor_scale")),
            dict(status="unstable_floor_scale"),
        )
        self.body["messages"][1]["content"][0]["text"] = json.dumps(
            dict(image_id=2, motion_record=dict(observed_travel=True))
        )
        self.assertEqual(self.post().status, 200)
        info = json.loads(self.sent[0]["messages"][1]["content"][-1]["text"])
        self.assertEqual(
            info["da3"],
            dict(
                status="estimated",
                slices=[dict(floor_band="middle", left="intrusion", right="no_data")],
            ),
        )
        self.assertIn("Indirect visual evidence", info["interpretation"])
        self.assertNotRegex(json.dumps(info), r"_cm|_px|_pct|4\.6")

    def test_latest_only(self):
        self.assertEqual(self.post().read(), b'{"choices":[]}')
        self.assertEqual(self.frames, [b"\xff\xd8\x02"])
        (body,) = self.sent
        self.assertNotIn("vln", body)
        info = body["messages"][1]["content"].pop()
        self.assertEqual(json.loads(info["text"])["image_id"], 2)
        self.assertEqual(body["messages"], self.body["messages"])

    def test_reject_before_forwarding(self):
        self.assertEqual(self.post("wrong").status, 401)
        self.body["vln"]["image_id"] = 1
        self.assertEqual(self.post().status, 400)
        self.body["vln"].update(image_id=2, profile="board-unverified")
        self.assertEqual(self.post().status, 400)
        self.body["vln"]["profile"] = "room-v1"
        self.body["messages"][1]["content"].pop()
        self.assertEqual(self.post().status, 400)
        self.assertEqual((self.frames, self.sent), ([], []))

    def test_legacy_astra_da3(self):
        self.body.update(model="gpt-6.3-astra", max_completion_tokens=4096)
        del self.body["stream"]
        self.assertEqual(self.post().status, 200)
        (body,) = self.sent
        self.assertIs(body["stream"], False)
        self.assertNotIn("vln", body)
        self.assertEqual(body["max_completion_tokens"], 4096)
        self.assertEqual(self.frames, [b"\xff\xd8\x02"])

    def test_streaming_never_forwarded(self):
        for value in (True, None, 0, "false"):
            self.body["stream"] = value
            self.assertEqual(self.post().status, 400)
        del self.body["vln"]
        self.body["stream"] = True
        self.assertEqual(self.post().status, 400)
        self.assertEqual((self.frames, self.sent), ([], []))

    @patch(
        "agent.da3_proxy.load_routes",
        return_value={
            "deepseek-flash": {
                "url": "https://api.deepseek.com/chat/completions",
                "api_key": "official",
            }
        },
    )
    @patch("agent.da3_proxy.http.client.HTTPSConnection")
    def test_configured_upstream(self, connect, routes):
        conn = connect.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b"raw"
        body = {"model": "deepseek-flash", "stream": False}
        self.assertEqual(upstream(body), (200, b"raw"))
        conn.sock.settimeout.assert_called_once_with(None)
        connect.assert_called_with("api.deepseek.com", timeout=15)
        method, path, data, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer official")
        self.assertEqual(json.loads(data), body)
        for status in (400, 401, 429, 503):
            response.status = status
            self.assertEqual(upstream(body), (status, b"{}"))
        response.status = 400
        response.read.return_value = (
            b"prepare inline images failed: upload inline image: "
            b"put object failed: status=500 No space left on device"
        )
        self.assertEqual(upstream(body), (400, response.read.return_value))
        response.status = 307
        self.assertEqual(upstream(body), (502, b"{}"))

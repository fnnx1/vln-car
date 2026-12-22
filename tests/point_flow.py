"""Offline HTTP handler -> native Rust -> PTY. No network, camera or hardware."""
import io, json, os, select, subprocess, sys, time, zipfile
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / 'point'))
import server as s
from ground import cv, np


class Wire:
    def __init__(self, body):
        self.request = io.BytesIO(body)
        self.response = io.BytesIO()

    def makefile(self, *args):
        return self.request

    def sendall(self, data):
        self.response.write(data)


def request(path='/', op=None, auth=True, status=200, **data):
    body = json.dumps(dict(op=op, **data)).encode() if op else b''
    method = 'POST' if op else 'GET'
    head = (f'{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n'
            f'Content-Length: {len(body)}\r\n')
    if auth:
        head += 'X-Key: ' + s.token + '\r\n'
    wire = Wire(head.encode() + b'\r\n' + body)
    s.Handler(wire, ('127.0.0.1', 1), None)
    headers, payload = wire.response.getvalue().split(b'\r\n\r\n', 1)
    assert int(headers.split()[1]) == status, headers.splitlines()[0]
    return json.loads(payload) if b'application/json' in headers else payload


def image(seq):
    path = root / 'target' / 'record' / f'{seq}.jpg'
    if path.is_file():
        return path.read_bytes()
    a = np.zeros((480, 640, 3), np.uint8)
    a[:240] = seq % 255
    return cv.imencode('.jpg', a)[1].tobytes()


def frame(seq):
    jpg = image(seq)
    gray = cv.flip(cv.imdecode(np.frombuffer(jpg, np.uint8), cv.IMREAD_REDUCED_GRAYSCALE_2), -1)
    ts = s.now()
    s.history.append((seq, ts, gray, jpg))
    s.update(gray, ts)


def packet(val):
    return ''.join(f'#{i:03}P{val:04}T0000!' for i in range(6, 10)).encode()


def run():
    master, slave = os.openpty()
    spawn = subprocess.Popen

    def pty_child(args, **kwargs):
        assert args == ['./motor', '--smooth', '/dev/ttyUSB0']
        return spawn([root / 'target/debug/vln-car', '--smooth', os.ttyname(slave)], **kwargs)

    os.chdir(root / 'point')
    with patch('server.subprocess.Popen', side_effect=pty_child):
        s.live = True
        frame(915)
        assert s.token.encode() in request()
        assert request('/frame')['seq'] == 915
        request('/views.zip', auth=False, status=403)
        assert request(op='view') == {}
        assert request(op='turn', dir='r', id=s.goal_id) == {}
        assert request('/frame')['turn'] == 'r'
        assert not select.select([master], [], [], .025)[0]
        assert request(op='hold', **request('/tick')) == {}
        frame(918)
        proc = s.child
        assert select.select([master], [], [], .5)[0]
        assert os.read(master, 60) == packet(1503)
        request('/views.zip', status=409)
        assert request(op='stop') == {}
        assert proc.wait(timeout=1) == 0
        assert select.select([master], [], [], .5)[0]
        assert os.read(master, 4096).endswith(packet(1500))
        assert 'error' in request(op='view')
        time.sleep(.52)
        frame(932)
        assert request(op='view') == {}
        assert request('/frame')['views'] == 2
        with zipfile.ZipFile(io.BytesIO(request('/views.zip'))) as z:
            rows = json.loads(z.read('views.json'))
            assert [r['seq'] for r in rows] == [915, 932]
            for r in rows:
                assert r['yaw_deg'] is None
                im = cv.imdecode(np.frombuffer(z.read(r['file']), np.uint8), 1)
                orig = cv.flip(cv.imdecode(np.frombuffer(image(r['seq']), np.uint8), 1), -1)
                assert im.shape == (480, 640, 3) and cv.absdiff(im, orig).mean() < 5
        assert request(op='clear') == {} and request('/frame')['views'] == 0
        print('HTTP handler, Rust PTY, stop, two upright views and manifest OK')


if __name__ == '__main__':
    run()

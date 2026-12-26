"""Local bounded collection of operator-selected views. No network upload."""

import io, json, zipfile
from ground import cv, np


class Survey:
    def __init__(self):
        self.shots = []

    def capture(self, frame):
        seq, ts, _, jpg = frame
        if len(self.shots) >= 24:
            raise ValueError("24 views saved; download and clear them first")
        if self.shots and (self.shots[-1][0] == seq or self.shots[-1][1] >= ts):
            raise ValueError("Wait for a fresh frame")
        self.shots.append((seq, ts, jpg))

    def archive(self, shots=None):
        if shots is None:
            shots = tuple(self.shots)
        out = io.BytesIO()
        manifest = []
        with zipfile.ZipFile(out, "w") as z:
            for i, (seq, ts, jpg) in enumerate(shots):
                name = f"view-{i + 1:02}.jpg"
                image = cv.imdecode(np.frombuffer(jpg, np.uint8), cv.IMREAD_COLOR)
                ok, data = cv.imencode(".jpg", cv.flip(image, -1))
                if not ok:
                    raise ValueError("JPEG encoding failed")
                z.writestr(name, data.tobytes())
                manifest.append(dict(file=name, seq=seq, monotonic_s=ts, yaw_deg=None))
            z.writestr("views.json", json.dumps(manifest, indent=2))
        return out.getvalue()

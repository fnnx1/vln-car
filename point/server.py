"""Board-local pixel goal and manual survey. --floor probes the port at startup."""

import argparse, base64, ctypes as C, json, secrets, subprocess, threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic as now
from ground import Ground, cv, np, project

from survey import Survey

survey = Survey()
turn = None
stationary_after = 0
cv.setNumThreads(1)
lock = threading.Lock()
history = deque(maxlen=25)
ground = goal = prev = child = None
msg = "Calibrate the floor"
lease = steps = valid = misses = 0
prior = None
goal_id = 0
fixed = live = False
# Keep the segmented planner testable until a distinct strafe map is calibrated.
# The motor driver also rejects a/d in both point-control modes.
STRAFE_VERIFIED = False
NEAR_CM, FAR_CM = 30, 100
ALIGN_CM = 6
token = secrets.token_hex(16)


def floor_guides(g):
    # Project the depth limits into the image. Canvas clips the off-screen edges.
    def band(width):
        return project(
            g.inv,
            [[-width, NEAR_CM], [width, NEAR_CM], [width, FAR_CM], [-width, FAR_CM]],
        ).tolist()

    return dict(zone=band(80), straight=band(ALIGN_CM), far=FAR_CM)


def floor_target(g, p):
    x, y = p
    if not (0 <= x < 640 and 0 <= y < 480):
        raise ValueError("Select a floor point inside the image")
    h = g.H @ [x, y, 1.0]
    if h[2] * (g.H @ [305, 411, 1.0])[2] <= 0:
        raise ValueError("Select ground below the horizon")
    candidate = h[:2] / h[2]
    if not NEAR_CM <= candidate[1] <= FAR_CM or np.linalg.norm(candidate) > 120:
        raise ValueError(f"Select ground inside the green zone, within {FAR_CM} cm")
    return candidate


class Transition:
    def __init__(self):
        self.reset()

    def reset(self):
        self.phase = None
        self.side_sign = 0
        self.last = None
        self.velocity = np.zeros(2)
        self.braked = None
        self.still = 0

    def observe(self, ts, pos):
        if self.last is not None:
            t, p = self.last
            dt = ts - t
            if 0.015 <= dt <= 0.45:
                instant = (p - pos) / dt
                self.velocity = 0.45 * self.velocity + 0.55 * instant
                quiet = np.linalg.norm(instant) < 2.0
                self.still = self.still + 1 if quiet else 0
            else:
                self.still = 0
                self.velocity.fill(0)
        self.last = (ts, pos.copy())

    def brake(self):
        halt_motor()
        self.braked = now()
        self.still = 0


transition = Transition()


def halt_motor():
    global child, stationary_after
    if child is not None:
        stationary_after = now() + 0.5
        if child.poll() is None:
            child.terminate()
        child.stdin.close()
        try:
            child.wait(timeout=0.08)
        except subprocess.TimeoutExpired:
            # Reap a slow exit without delaying the camera loop further.
            threading.Thread(target=child.wait, daemon=True).start()
        child = None


def stop(reason):
    global goal, lease, msg, goal_id, turn
    turn = None
    halt_motor()
    transition.reset()
    goal = None
    lease = 0
    msg = reason
    goal_id += 1


def command(data):
    global ground, goal, prev, lease, msg, steps, prior, goal_id, valid, misses
    global turn
    op = data["op"]
    if op in ("view", "clear"):
        if (
            child is not None
            or lease
            or not history
            or history[-1][1] < stationary_after
        ):
            raise ValueError("Stop and wait half a second")
        if op == "clear":
            survey.shots.clear()
        else:
            if not 0 <= now() - history[-1][1] <= 0.35:
                raise ValueError("Frame expired")
            survey.capture(history[-1])
        return
    if op == "turn":
        if not history or history[-1][1] < stationary_after:
            raise ValueError("Wait for the robot to settle")
        if not live or lease or data["id"] != goal_id or data["dir"] not in ("l", "r"):
            raise ValueError("Stop first or refresh the page")
        stop("Left turn selected" if data["dir"] == "l" else "Right turn selected")
        turn = data["dir"]
        steps = valid = 0
        return
    if op == "stop":
        if goal is not None or turn:
            stop("Cancelled")
        return
    if op == "cal":
        if fixed:
            raise ValueError("Fixed-distance mode")
        stop("Calibrating")
        ground = None
        ground = Ground(**data["cal"])
        msg = "Center error %.1f cm" % ground.err
        return
    if ground is None and not (turn and op == "hold"):
        raise ValueError("Calibrate first")
    if fixed and not live and op == "target":
        stop("Select visible ground")
        x, y = map(float, data["p"])
        if not (0 <= x < 640 and 0 <= y < 480):
            raise ValueError(msg)
        h = ground.H @ [x, y, 1.0]
        if h[2] * (ground.H @ [305, 411, 1.0])[2] <= 0 or not 0 < h[1] / h[2] <= 200:
            raise ValueError("Outside the valid projection range")
        goal = h[:2] / h[2]
        msg = (
            "Inside calibration area"
            if ground.inside([x, y])
            else "Outside calibration area; distant estimates are less accurate"
        )
        return
    if op == "hold":
        if not (
            live
            and data["id"] == goal_id
            and (
                turn
                or (
                    ground.drive_ok
                    and goal is not None
                    and (valid >= 8 or (lease and misses))
                )
            )
        ):
            raise ValueError("Target or tracking became invalid")
        t = now()
        if lease and t > lease:
            stop("Hold authorization timed out")
            raise ValueError(msg)
        tick = next((r for r in reversed(history) if r[0] == data.get("tick")), None)
        if not tick or not 0 <= t - tick[1] <= 0.65:
            raise ValueError("Control link timed out")
        lease = t + 0.48
        return
    frame = next((r for r in history if r[0] == data["seq"]), None)
    if not frame or now() - frame[1] > 0.45:
        raise ValueError("Frame expired; select again")
    if op == "target" and not lease:
        if frame[1] < stationary_after:
            raise ValueError("Wait for a fresh frame after stopping")
        stop("No target selected")
        p = data["p"]
        if np.shape(p) != (2,) or not np.isfinite(p).all():
            raise ValueError("Invalid target")
        if fixed:
            candidate = floor_target(ground, p)
        elif not ground.inside(p):
            raise ValueError("Select ground inside the calibration rectangle")
        else:
            candidate = ground.xy(p)
            if not STRAFE_VERIFIED and abs(candidate[0]) >= ALIGN_CM:
                raise ValueError(
                    "Manual calibration mode supports straight motion only; select ground with lateral offset under 6 cm"
                )
        if not np.isfinite(candidate).all():
            raise ValueError("Invalid target")
        goal = candidate
        prev = frame[2]
        prior = None
        steps = valid = misses = 0
        msg = "Tracking"
        if fixed and abs(goal[0]) >= ALIGN_CM:
            msg = (
                "Turn "
                + ("left" if goal[0] < 0 else "right")
                + " first, then move straight"
            )
    else:
        raise ValueError("Target became invalid")


def update(gray, ts):
    global goal, prev, valid, msg, child, steps, prior, misses
    if turn:
        if not lease:
            return
        if not live or now() > lease or not 0 <= now() - ts <= 0.35:
            stop("Turn authorization or frame timed out")
            return
        if child is not None and child.poll() is not None:
            stop("Turn process exited")
            return
        if child is None:
            child = subprocess.Popen(
                ["./motor", "--smooth", "/dev/ttyUSB0"],
                stdin=subprocess.PIPE,
                bufsize=0,
            )
        child.stdin.write(turn.encode("ascii"))
        steps += 1
        msg = "Turning left" if turn == "l" else "Turning right"
        return
    if not live or goal is None:
        return
    if lease and now() > lease:
        stop("Timed out and cancelled")
        return
    if not ground.drive_ok:
        msg = "Small reference object; click position only"
        return
    if not 0 <= now() - ts <= 0.35:
        if child is not None:
            transition.brake()
        msg = "Waiting for a new frame"
        return
    try:
        goal, valid = ground.track(prev, gray, goal)
    except (ValueError, cv.error) as exc:
        # Retry from the last good frame. No new pulse on an uncertain pose.
        if child is not None:
            transition.brake()
        misses += 1
        valid = 0
        if misses > 6:
            stop("Re-matching failed: " + str(exc))
        else:
            msg = f"Re-matching paused {misses}/6"
        return
    if misses:
        msg = "Tracking recovered"
    misses = 0
    prev = gray
    transition.observe(ts, goal)
    x, y = goal
    distance = float(np.linalg.norm(goal))
    if distance <= 5:
        stop("Within 5 cm of the selected floor point")
        return
    if y < 0 or distance > 120:
        stop("Exceeded local navigation range")
        return
    if not lease:
        return
    if child is not None and child.poll() is not None:
        stop("Control process stopped or tracking update timed out")
        return
    if transition.braked is not None:
        if now() - transition.braked > 1.8:
            stop("Stable stop was not confirmed")
            return
        if ts - transition.braked < 0.28 or transition.still < 3:
            msg = "Waiting for the robot to settle"
            return
        transition.braked = None
        transition.velocity.fill(0)
        prior = None
    # Lock the initial turn direction. Never hunt across the centerline.
    if transition.phase is None:
        transition.phase = "align" if abs(x) >= ALIGN_CM else "straight"
        transition.side_sign = -1 if x < 0 else 1
    yaw = fixed and transition.phase == "align" and not STRAFE_VERIFIED
    if yaw and child is None:
        if abs(x) < ALIGN_CM:
            transition.phase = "straight"
            yaw = False
        elif x * transition.side_sign < 0:
            stop("Turn passed the target; select a new point")
            return
    if transition.phase == "straight" and abs(x) > 12:
        stop("Lateral deviation is too large; select a new point")
        return
    if transition.phase == "straight" and y <= 3.5:
        if child is not None:
            transition.brake()
            msg = "Straight segment ended; waiting for the robot to settle"
            return
        transition.phase = "trim"
        transition.side_sign = -1 if x < 0 else 1
    side = transition.phase != "straight"
    axis, sign = (0, transition.side_sign) if side else (1, 1)
    key = ("d" if sign > 0 else "a") if side else "w"
    # Predict remaining travel from camera age and a short coast allowance.
    speed = max(0.0, transition.velocity[axis] * sign)
    lead = min(5.0, speed * (max(0.0, now() - ts) + 0.18))
    if yaw:
        key = "r" if sign > 0 else "l"
        # Use the measured lateral speed of the target, including chassis drift.
        lead = min(10.0, speed * (max(0.0, now() - ts) + 0.18))
    if side and not yaw and not STRAFE_VERIFIED:
        stop("Lateral motion is uncalibrated; select a point straight ahead")
        return
    if side and x * sign <= 2 + lead:
        if yaw:
            transition.brake()
            msg = "Braking from a turn; waiting for the robot to settle"
            return
        if transition.phase == "trim":
            if x * sign <= 0:
                stop("Final alignment overshot; select another point")
                return
            # Recheck once stationary, without reversing the trim direction.
        else:
            transition.phase = "straight"
        transition.brake()
        msg = "Lateral adjustment ended; waiting for the robot to settle"
        return
    if prior is not None:
        pos, last_axis, last_sign, started = prior
        if not side and speed > 3 and y <= 3.5 + lead:
            transition.brake()
            msg = "Braking early during straight motion"
            return
        # Compare progress only against frames captured after the command.
        progress = (
            (pos[last_axis] - goal[last_axis]) * last_sign if ts >= started else 0.0
        )
        if progress < -0.6:
            stop(f"Motion direction was opposite to the target ({progress:.2f} cm)")
            return
        if progress >= 0.35:
            prior = None
        elif ts - started >= (1.25 if steps <= 10 else 0.85):
            stop(f"Insufficient cumulative progress ({progress:.2f} cm)")
            return
    if now() > lease:
        stop("Hold authorization timed out")
        return
    if now() - ts > 0.35:
        if child is not None:
            transition.brake()
        msg = "Skipping a slow frame; waiting for a new frame"
        return
    if prior is None:
        prior = (goal.copy(), axis, sign, now())
    if not yaw and abs(goal[axis]) < (8 if side else 14) + lead:
        key = key.upper()
    if child is None:
        child = subprocess.Popen(
            ["./motor", "--smooth", "/dev/ttyUSB0"], stdin=subprocess.PIPE, bufsize=0
        )
    child.stdin.write(key.encode("ascii"))
    steps += 1
    if yaw:
        msg = "Aligning right" if sign > 0 else "Aligning left"
    else:
        msg = (
            {
                "align": "Initial lateral adjustment",
                "straight": "Straight segment",
                "trim": "Final lateral adjustment",
            }[transition.phase]
            + " "
            + key.lower()
            + ("; slowing down" if key.isupper() else "")
        )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != "127.0.0.1:8765":
            return self.send_error(403)
        if self.path == "/":
            return self.reply(
                Path("index.html").read_bytes().replace(b"__TOKEN__", token.encode()),
                "text/html; charset=utf-8",
            )
        if self.path == "/views.zip":
            if self.headers.get("X-Key") != token:
                return self.send_error(403)
            with lock:
                shots = tuple(survey.shots) if child is None and not lease else ()
            if not shots:
                return self.send_error(409)
            return self.reply(survey.archive(shots), "application/zip")
        if self.path == "/tick":
            with lock:
                info = dict(id=goal_id, tick=history[-1][0] if history else None)
            return self.reply(json.dumps(info).encode())
        if self.path != "/frame":
            return self.send_error(404)
        with lock:
            if not history:
                return self.send_error(503)
            seq, ts, _, jpg = history[-1]
            state = dict(
                turn=turn,
                views=len(survey.shots),
                fixed=fixed,
                seq=seq,
                age=round((now() - ts) * 1000),
                live=live,
                ready=bool(ground and ground.drive_ok),
                msg=msg,
                id=goal_id,
                guide=floor_guides(ground) if fixed and live else None,
                poly=ground.poly.tolist() if ground else None,
                xy=goal.tolist() if goal is not None else None,
                dot=project(ground.inv, [goal])[0].tolist()
                if goal is not None
                else None,
                mode=getattr(ground, "mode", "local"),
                valid=valid,
                steps=steps,
            )
        state["jpg"] = base64.b64encode(jpg).decode()
        self.reply(json.dumps(state).encode())

    def do_POST(self):
        if (
            self.headers.get("Host") != "127.0.0.1:8765"
            or self.headers.get("X-Key") != token
        ):
            return self.send_error(403)
        try:
            n = int(self.headers["Content-Length"])
            if not 0 < n < 4096:
                raise ValueError("Invalid request length")
            data = json.loads(self.rfile.read(n))
            with lock:
                command(data)
            self.reply(b"{}")
        except (KeyError, ValueError, TypeError, cv.error, np.linalg.LinAlgError) as e:
            self.reply(json.dumps({"error": str(e)}).encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--floor", action="store_true")
    args = parser.parse_args()
    live = args.live or args.floor
    fixed = args.floor or not live and Path("ipad-35cm.json").is_file()
    if fixed:
        ground = Ground(**json.loads(Path("ipad-35cm.json").read_text()))
        msg = "Fixed calibration; click ground to measure distance"
    if args.floor:
        import os, fcntl

        fd = os.open("/dev/ttyUSB0", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.close(fd)
        if not os.access("./motor", os.X_OK):
            raise RuntimeError("motor missing")
        # Keep the measured transform. The larger tracking mask includes tile seams.
        ground.poly = np.float32([[110, 475], [510, 475], [470, 345], [140, 345]])
        cv.fillConvexPoly(ground.mask, np.int32(ground.poly / 2), 255)
        ground.allow_wide()
        ground.drive_ok = True
        msg = "Real-car idle; select a floor point ahead"
    http = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    cam = C.CDLL("./camera.so")
    raw, stamp, seq = C.c_void_p(), C.c_int64(), C.c_uint32()
    if cam.start_mode(1):
        raise RuntimeError("camera")
    threading.Thread(target=http.serve_forever, daemon=True).start()
    print("LIVE" if live else "PREVIEW", "http://127.0.0.1:8765", flush=True)
    try:
        while True:
            if cam.grab(C.byref(raw), C.byref(stamp), C.byref(seq)):
                raise RuntimeError("grab")
            jpg = C.string_at(raw, cam.payload())
            gray = cv.flip(
                cv.imdecode(
                    np.frombuffer(jpg, np.uint8), cv.IMREAD_REDUCED_GRAYSCALE_2
                ),
                -1,
            )
            if gray is None or gray.shape != (240, 320):
                raise RuntimeError("decode")
            ts = stamp.value / 1e6
            with lock:
                history.append((seq.value, ts, gray, jpg))
                try:
                    update(gray, ts)
                except (ValueError, cv.error, OSError) as e:
                    stop(str(e))
    finally:
        stop("Service stopped")
        cam.finish()

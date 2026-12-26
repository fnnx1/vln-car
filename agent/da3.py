"""Single-frame DA3 inference for the calibrated room simulator."""

import json
from pathlib import Path

import cv2
import numpy as np
import torch
from safetensors.torch import load_file

ROOT = Path(__file__).resolve().parents[1]


class Depth:
    def __init__(self):
        if not hasattr(torch.jit, "script"):
            torch.jit.script = lambda f: f  # Legacy DA3 decorators on torch 2.16
        from depth_anything_3.model.da3 import DepthAnything3Net

        assets = ROOT / "runs/geometry"
        config = json.loads((assets / "da.json").read_text())["config"]
        config.pop("__object__")
        self.model = DepthAnything3Net(**config)
        weights = {
            k.removeprefix("model."): v
            for k, v in load_file(assets / "da.safetensors").items()
        }
        # Small shares the unused auxiliary ray projection across scales.
        prefix = "head.scratch.output_conv2_aux."
        for i in (1, 2, 3):
            for key in ("weight", "bias"):
                weights.setdefault(
                    f"{prefix}{i}.2.{key}", weights[f"{prefix}0.2.{key}"]
                )
        self.model.load_state_dict(weights)
        self.model.eval().cuda()
        self.mean = torch.tensor([0.485, 0.456, 0.406], device="cuda")[:, None, None]
        self.std = torch.tensor([0.229, 0.224, 0.225], device="cuda")[:, None, None]
        self.camera = json.loads((ROOT / "sim/camera.json").read_text())

    @torch.inference_mode()
    def __call__(self, jpeg):
        im = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if im is None or im.shape != (360, 640, 3):
            raise ValueError("Invalid frame")
        small = cv2.resize(im, (518, 294), interpolation=cv2.INTER_CUBIC)
        x = torch.from_numpy(cv2.cvtColor(small, cv2.COLOR_BGR2RGB)).cuda()
        x = (x.permute(2, 0, 1).float() / 255 - self.mean) / self.std
        with torch.autocast("cuda", dtype=torch.bfloat16):
            depth = self.model(x[None, None])["depth"]
        return project(
            cv2.resize(depth.squeeze().float().cpu().numpy(), (640, 360)), self.camera
        )


def project(depth, camera):
    h, w = depth.shape
    if (w, h) != (camera["imageWidth"], camera["imageHeight"]):
        raise ValueError("Invalid profile")
    pitch, focal = camera["pitch"], camera["focal"]
    height, half = camera["cameraHeight"], camera["carWidth"] / 2
    y, x = np.ogrid[:h, :w]
    x = x + 0.5 - camera["principalX"]
    down = np.sin(pitch) + (y + 0.5 - h / 2) / focal * np.cos(pitch)
    valid = np.isfinite(depth) & (depth > 0)
    anchor = (y > 300) & (abs(x) < 100) & valid
    if anchor.sum() < 9000:
        raise ValueError("Insufficient depth")
    ratios = height / (down * depth)[anchor]
    scale = np.median(ratios)
    if np.median(abs(ratios / scale - 1)) > 0.15:
        return {"status": "unstable_floor_scale"}
    z = depth * scale
    altitude = height - down * z
    lateral = x * z / focal
    obstacle = valid & (altitude > 0.04) & (altitude < 0.16)
    rows = []
    for pct in (60, 70, 80, 90):
        target = height / down[round(h * pct / 100), 0]
        band = obstacle & (abs(z - target) < 0.05)
        row = {
            "ground_y_pct": pct,
            "half_width_px": round(float(half * focal / target), 1),
        }
        for name, side in (("left_cm", x < 0), ("right_cm", x >= 0)):
            points = abs(lateral[band & side])
            row[name] = (
                round(float(np.median(points) - half) * 100, 1)
                if points.size >= 20
                else None
            )
        rows.append(row)
    return {"status": "estimated", "center_x_px": camera["principalX"], "slices": rows}

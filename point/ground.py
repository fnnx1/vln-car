"""Fixed camera, upright 640x480 coordinates. Ground axes: right, forward (cm)."""

import cv2 as cv
import numpy as np


def project(H, pts):
    return cv.perspectiveTransform(np.float32(pts).reshape(-1, 1, 2), H).reshape(-1, 2)


class Ground:
    def __init__(self, points, width, depth, near, offset=0):
        p = np.float32(points)
        if (
            p.shape != (5, 2)
            or not np.isfinite(p).all()
            or (p < 0).any()
            or (p >= [640, 480]).any()
        ):
            raise ValueError("Four visible corners and a center point are required")
        if not (
            4 <= width <= 250
            and 4 <= depth <= 250
            and 0 <= near <= 200
            and abs(offset) <= 150
        ):
            raise ValueError("Check the measured dimensions in centimeters")
        self.poly = p[:4].copy()
        a, b, c, d = self.poly
        if not (
            cv.isContourConvex(self.poly)
            and cv.contourArea(self.poly) > 1200
            and a[0] < b[0]
            and d[0] < c[0]
            and min(a[1], b[1]) > max(c[1], d[1]) + 20
        ):
            raise ValueError(
                "Select near-left, near-right, far-right, far-left; the rectangle must be large enough"
            )
        w = width / 2
        self.drive_ok = min(width, depth) >= 20 and cv.contourArea(self.poly) >= 6000
        self.H = cv.getPerspectiveTransform(
            self.poly,
            np.float32([[-w, near], [w, near], [w, near + depth], [-w, near + depth]])
            + np.float32([offset, 0]),
        )
        self.inv = np.linalg.inv(self.H)
        self.err = float(np.linalg.norm(self.xy(p[4]) - [offset, near + depth / 2]))
        if not self.inside(p[4]) or self.err > min(3, 0.08 * min(width, depth)):
            raise ValueError("Center error %.1f cm; calibrate again" % self.err)
        self.mask = np.zeros((240, 320), np.uint8)
        cv.fillConvexPoly(self.mask, np.int32(self.poly / 2), 255)

    def inside(self, p):
        return cv.pointPolygonTest(self.poly, tuple(map(float, p)), False) >= 0

    def xy(self, p):
        return project(self.H, [p])[0]

    def _match(self, prev, cur, target, mask, poly, quality):
        # Estimate previous -> current ground transform, not just image translation.
        p = cv.goodFeaturesToTrack(prev, 48, quality, 8, mask=mask)
        if p is None or len(p) < 10:
            raise ValueError("Insufficient ground texture")
        kw = dict(winSize=(15, 15), maxLevel=1, criteria=(3, 15, 0.02))
        q, ok, err = cv.calcOpticalFlowPyrLK(prev, cur, p, None, **kw)
        back, ok2, _ = cv.calcOpticalFlowPyrLK(cur, prev, q, None, **kw)
        good = (
            (ok * ok2).ravel().astype(bool)
            & (err.ravel() < 20)
            & (np.linalg.norm((back - p)[:, 0], axis=1) < 1)
        )
        good &= np.array(
            [
                cv.pointPolygonTest(poly, tuple(map(float, v * 2)), False) >= 0
                for v in q[:, 0]
            ]
        )
        if good.sum() < 9:
            raise ValueError("Tracking lost")
        u, v = [project(self.H, r[good] * 2) for r in (p, q)]
        m, mask = cv.estimateAffinePartial2D(
            u, v, method=cv.RANSAC, ransacReprojThreshold=1.3
        )
        if m is None or mask.sum() < 8 or mask.mean() < 0.65:
            raise ValueError("Ground motion is inconsistent")
        valid = mask.ravel() > 0
        if cv.contourArea(cv.convexHull(u[valid])) < 40:
            raise ValueError("Tracking points are too concentrated")
        scale = np.linalg.norm(m[0, :2])
        if not 0.95 < scale < 1.05 or abs(m[1, 0]) > 0.12:
            raise ValueError("Motion or viewpoint change is too large")
        R = m[:, :2] / scale
        shift = np.median(v[valid] - u[valid] @ R.T, axis=0)
        if np.linalg.norm(shift) > 12:
            raise ValueError("Displacement is too large")
        return R @ target + shift, int(mask.sum())

    def track(self, prev, cur, target):
        self.mode = "local"
        try:
            return self._match(prev, cur, target, self.mask, self.poly, 0.015)
        except ValueError:
            if not hasattr(self, "wide"):
                raise
        self.mode = "wide"
        return self._match(prev, cur, target, self.wide, self.region, 0.0015)

    def allow_wide(self):
        # Keep target selection inside the original polygon.
        self.region = np.float32(
            [[12, 475], [590, 475], [500, 355], [385, 313], [74, 313]]
        )
        self.wide = np.zeros_like(self.mask)
        cv.fillConvexPoly(self.wide, np.int32(self.region / 2), 255)

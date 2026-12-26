// C ABI between the Rust floor service and the board's OpenCV.
#include <opencv2/core.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>
#include <opencv2/video/tracking.hpp>
#if CV_VERSION_MAJOR >= 5
#include <opencv2/geometry.hpp>
#include <opencv2/features.hpp>
#else
#include <opencv2/calib3d.hpp>
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <vector>
using namespace cv;
using namespace std;
using Points = vector<Point2f>;
static Mat H, invH, masks[2];
static Points poly[2] = {
    {{110, 475}, {510, 475}, {470, 345}, {140, 345}},
    {{12, 475}, {590, 475}, {500, 355}, {385, 313}, {74, 313}}};
static Mat gray(unsigned char *p) { return Mat(240, 320, CV_8U, p); }
extern "C" int init_ground(const float *pts, double w, double depth,
                           double near, double offset) try {
  setNumThreads(1);
  Point2f corners[4], world[4];
  for (int i = 0; i < 4; i++) {
    corners[i] = {pts[2 * i], pts[2 * i + 1]};
    world[i] =
        Point2f(float((i == 1 || i == 2) ? w / 2 : -w / 2) + float(offset),
                float(near + (i >= 2 ? depth : 0)));
  }
  H = getPerspectiveTransform(corners, world);
  invH = H.inv();
  for (int i = 0; i < 2; i++) {
    masks[i] = Mat::zeros(240, 320, CV_8U);
    vector<Point> v;
    for (auto p : poly[i])
      v.emplace_back(int(p.x / 2), int(p.y / 2));
    fillConvexPoly(masks[i], v, 255);
  }
  return 0;
} catch (...) {
  return -1;
}
extern "C" double project_xy(double x, double y, int inverse, double *out) {
  auto m = (inverse ? invH : H).ptr<double>();
  double z = m[6] * x + m[7] * y + m[8];
  for (int i = 0; i < 2; i++)
    out[i] = (m[i * 3] * x + m[i * 3 + 1] * y + m[i * 3 + 2]) / z;
  return z;
}
extern "C" int decode(unsigned char *jpg, int len, unsigned char *dst) try {
  auto im = imdecode(Mat(1, len, CV_8U, jpg), IMREAD_REDUCED_GRAYSCALE_2);
  if (im.size() != Size(320, 240))
    return -1;
  flip(im, gray(dst), -1);
  return 0;
} catch (...) {
  return -1;
}
#ifndef BOARD
// Keep the PL-compatible bottom strip at its original buffer indices.
// Rust owns a zeroed 320x240 buffer. Only its final 180 rows contain pixels.
extern "C" int decode_room(unsigned char *jpg, int len,
                           unsigned char *dst) try {
  auto im = imdecode(Mat(1, len, CV_8U, jpg), IMREAD_REDUCED_GRAYSCALE_2);
  if (im.size() != Size(320, 180))
    return -1;
  flip(im, gray(dst).rowRange(60, 240), -1);
  return 0;
} catch (...) {
  return -1;
}
#endif
extern "C" int upright(unsigned char *jpg, int len, unsigned char *dst,
                       int cap) try {
  auto im = imdecode(Mat(1, len, CV_8U, jpg), IMREAD_COLOR);
  vector<uchar> buf;
  flip(im, im, -1);
  if (!imencode(".jpg", im, buf) || int(buf.size()) > cap)
    return -1;
  memcpy(dst, buf.data(), buf.size());
  return int(buf.size());
} catch (...) {
  return -1;
}

constexpr int N = 316 * 85 * 3;
#ifdef FUSED_SCORE
#include "score/model.hpp"
extern "C" int *dma_score(const unsigned char *);
#elif defined(BOARD)
extern "C" int *dma_tensor(const unsigned char *);
#endif
// Integer reference for the PL. Only the mask plus a one-pixel NMS halo
// is needed. The last row of Sobel samples reflects y=240 back to 238.
static void tensor(const Mat &im, int *out) {
  Mat dx, dy;
  Sobel(im, dx, CV_16S, 1, 0);
  Sobel(im, dy, CV_16S, 0, 1);
  for (int y = 154; y <= 238; y++)
    for (int x = 2; x <= 317; x++) {
      int a = 0, b = 0, c = 0;
      for (int j = y - 1; j <= y + 1; j++)
        for (int i = x - 1; i <= x + 1; i++) {
          int u = dx.at<short>(j, i), v = dy.at<short>(j, i);
          a += u * u;
          b += u * v;
          c += v * v;
        }
      *out++ = a;
      *out++ = b;
      *out++ = c;
    }
}
static Mat tensor_score(const int *p) {
  Mat s = Mat::zeros(240, 320, CV_32F);
  for (int y = 154; y <= 238; y++) {
    float *row = s.ptr<float>(y);
    for (int x = 2; x <= 317; x++, p += 3) {
      float a = .5f * p[0], b = p[1], c = .5f * p[2];
      row[x] = (a + c) - sqrtf((a - c) * (a - c) + b * b);
    }
  }
  return s;
}
#ifdef CROPPED_REPLAY
#include "cropped.hpp"
#endif
static Mat score(const Mat &im, int backend) {
  static int ref[N];
  int *p = ref;
  if (backend == 1 || backend == 3)
#ifdef CROPPED_REPLAY
    cropped(im, ref);
#else
    tensor(im, ref);
#endif
#ifdef BOARD
  if (backend >= 2) {
#ifdef FUSED_SCORE
    p = dma_score(im.data);
    if (!p)
      throw runtime_error("DMA score");
    if (backend == 3)
      check_fixed(p, ref);
    return unpack(p);
#else
    p = dma_tensor(im.data);
    if (!p)
      throw runtime_error("DMA");
    if (backend == 3 && memcmp(p, ref, sizeof(ref)))
      throw runtime_error("PL tensor mismatch");
#endif
  }
#endif
  return tensor_score(p);
}
// Same threshold, 3x3 non-maximum suppression and greedy minDistance
// as goodFeaturesToTrack. Equal scores prefer the larger raster index.
static Points select_points(const Mat &s, int mode) {
  double peak;
  minMaxLoc(s, nullptr, &peak, nullptr, nullptr, masks[mode]);
  float threshold = float(peak * (mode ? .0015 : .015));
  vector<pair<float, int>> list;
  for (int y = 156; y <= 237; y++) {
    auto r = s.ptr<float>(y);
    auto mask = masks[mode].ptr<uchar>(y);
    for (int x = 6; x <= 295; x++) {
      if (!mask[x] || r[x] <= threshold)
        continue;
      bool good = true;
      for (int j = -320; j <= 320; j += 320)
        for (int i = -1; i <= 1; i++)
          if (r[x + j + i] > r[x])
            good = false;
      if (good)
        list.emplace_back(r[x], y * 320 + x);
    }
  }
  sort(list.rbegin(), list.rend());
  Points pts;
  for (auto e : list) {
    Point2f p(e.second % 320, e.second / 320);
    bool far = true;
    for (auto q : pts)
      if ((q - p).dot(q - p) < 64) {
        far = false;
        break;
      }
    if (far)
      pts.push_back(p);
    if (pts.size() == 48)
      break;
  }
  return pts;
}
static double median(vector<double> &a) {
  sort(a.begin(), a.end());
  return .5 * (a[a.size() / 2] + a[(a.size() - 1) / 2]);
}
// Initialize each flow direction independently in calibrated ground space.
// Do not feed original points to the reverse pass as the expected solution.
static Points shift_floor(Points p, double dy) {
  for (auto &v : p)
    v *= 2;
  perspectiveTransform(p, p, H);
  for (auto &v : p)
    v.y += dy;
  perspectiveTransform(p, p, invH);
  for (auto &v : p)
    v *= .5;
  return p;
}
static int match_ground(Mat a, Mat b, const Points &p, int mode, double *pos,
                        int level, int window, double hint) {
  if (p.size() < 10)
    return 0;
  Points q, back, u, v;
  vector<uchar> ok, rev, in;
  vector<float> err;
  TermCriteria crit(3, 15, .02);
  int flags = hint > 0 ? OPTFLOW_USE_INITIAL_FLOW : 0;
  if (flags)
    q = shift_floor(p, -hint);
  calcOpticalFlowPyrLK(a, b, p, q, ok, err, Size(window, window), level, crit,
                       flags);
  if (flags)
    back = shift_floor(q, hint);
  calcOpticalFlowPyrLK(b, a, q, back, rev, noArray(), Size(window, window),
                       level, crit, flags);
  for (size_t i = 0; i < p.size(); i++) {
    if (ok[i] && rev[i] && err[i] < 20 && norm(back[i] - p[i]) < 1 &&
        pointPolygonTest(poly[mode], q[i] * 2, false) >= 0) {
      u.push_back(p[i] * 2);
      v.push_back(q[i] * 2);
    }
  }
  if (u.size() < 9)
    return 0;
  perspectiveTransform(u, u, H);
  perspectiveTransform(v, v, H);
  Mat m = estimateAffinePartial2D(u, v, in, RANSAC, 1.3);
  if (m.empty())
    return 0;
  auto r = m.ptr<double>();
  double scale = hypot(r[0], r[1]);
  if (!(scale > .95 && scale < 1.05 && abs(r[3]) <= .12))
    return 0;
  double c = r[0] / scale, s = r[3] / scale;
  Points hits, hull;
  vector<double> dx, dy;
  for (size_t i = 0; i < u.size(); i++)
    if (in[i]) {
      hits.push_back(u[i]);
      dx.push_back(v[i].x - (c * u[i].x - s * u[i].y));
      dy.push_back(v[i].y - (s * u[i].x + c * u[i].y));
    }
  if (hits.size() < 8 || hits.size() < u.size() * .65)
    return 0;
  convexHull(hits, hull);
  if (contourArea(hull) < 40)
    return 0;
  double x = median(dx), y = median(dy);
  if (!(hypot(x, y) <= 12))
    return 0;
  double a0 = pos[0], a1 = pos[1];
  pos[0] = c * a0 - s * a1 + x;
  pos[1] = s * a0 + c * a1 + y;
  pos[2] = c;
  pos[3] = s;
  pos[4] = x;
  pos[5] = y;
  return hits.size();
}
// backend 0 = original OpenCV operators, 1 = CPU model, 2 = PL,
// 3 = PL with exact word comparison. No fallback on device failure.
// Output: updated target followed by the accepted ground transform c,s,x,y.
extern "C" int track_ground_flow(unsigned char *prev, unsigned char *cur,
                                 double *pos, int *mode, int backend,
                                 double hint) try {
  Mat a = gray(prev), b = gray(cur), s;
  if (backend)
    s = score(a, backend);
  // Yaw moves features across the image. Straight motion often tracks
  // better at fine scales, especially on tiles with repeated edges.
  const bool yaw = abs(pos[0]) >= 2.5;
  // A blocked wheel or a braking frame can invalidate the extrapolation.
  // Prefer zero displacement when the ground strip is essentially unchanged.
  const Rect strip(6, 156, 290, 82);
  const bool predict =
      hint >= 0.8 && norm(a(strip), b(strip), NORM_L1) > 2.0 * strip.area();
  Points points[2];
  double best[6] = {};
  int support = 0;
  *mode = 1; // Both masks exhausted if no fit is accepted.
  for (int pass = 0; pass < 5; pass++) {
    int i = pass % 2;
    if (pass < 2) {
      if (!backend)
        goodFeaturesToTrack(a, points[i], 48, i ? .0015 : .015, 8, masks[i]);
      else
        points[i] = select_points(s, i);
    }
    const bool seeded = predict && pass < 2;
    const int level =
        seeded ? 1 : (pass == 4 ? 2 : ((pass < 2) == yaw ? 3 : 1));
    double candidate[6] = {pos[0], pos[1]};
    int n = match_ground(a, b, points[i], i, candidate, level,
                         pass == 4 ? 23 : 15, seeded ? hint : 0);
    if (seeded && n < 12)
      continue;
    if (n > support) {
      support = n;
      *mode = i;
      copy_n(candidate, 6, best);
    }
    // Repeated grout edges can produce a plausible but spurious yaw.
    // Cross-check large lateral jumps against a different mask and scale.
    if (support && (yaw || abs(best[0] - pos[0]) < 1.5 || pass >= 2))
      break;
  }
  if (support)
    copy_n(best, 6, pos);
  return support;
} catch (const exception &e) {
  fprintf(stderr, "%s\n", e.what());
  return -1;
} catch (...) {
  return -1;
}

// Keep the standalone replay and DMA verifier ABI.
extern "C" int track_ground(unsigned char *prev, unsigned char *cur,
                            double *pos, int *mode, int backend, double hint) {
  double out[6] = {pos[0], pos[1]};
  int n = track_ground_flow(prev, cur, out, mode, backend, hint);
  if (n > 0)
    copy_n(out, 2, pos);
  return n;
}

extern "C" int track(unsigned char *prev, unsigned char *cur, double *pos,
                     int *mode, int backend) {
  return track_ground(prev, cur, pos, mode, backend, 0.);
}

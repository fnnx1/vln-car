#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <opencv2/core.hpp>
#include <opencv2/imgcodecs.hpp>
using namespace cv;
extern "C" int init_ground(const float *, double, double, double, double);
extern "C" int track(unsigned char *, unsigned char *, double *, int *, int);
extern "C" int decode(unsigned char *, int, unsigned char *);
int main(int argc, char **argv) {
  float pts[] = {198, 464, 400, 470, 368, 373, 233, 369};
  assert(!init_ground(pts, 13.48, 19.54, 35, 0));
  int backend = 1;
#ifdef BOARD
  if (getenv("PL"))
    backend = std::string(getenv("PL")) == "bench" ? 2 : 3;
#endif
  assert(argc >= 3);
  Mat prev;
  int bad = 0, n = 0, counts[3] = {};
  double total[2] = {}, maxerr = 0;
  for (int i = 1; i < argc + 3; i++) {
    Mat cur(240, 320, CV_8U);
    if (i < argc) {
      FILE *f = fopen(argv[i], "rb");
      assert(f);
      std::vector<uchar> data(1000000);
      int len = fread(data.data(), 1, data.size(), f);
      fclose(f);
      assert(!decode(data.data(), len, cur.data));
    } else if (i == argc)
      randu(cur, 0, 255);
    else if (i == argc + 1)
      prev.copyTo(cur);
    else
      cur.setTo(0);
    if (prev.empty() || i == argc) {
      prev = cur;
      continue;
    }
    double ref[2] = {9.47, 50.05}, test[2] = {9.47, 50.05};
    int a, b;
    using clock = std::chrono::steady_clock;
    auto start = clock::now();
    int r = track(prev.data, cur.data, ref, &a, 0);
    auto mid = clock::now();
    int t = track(prev.data, cur.data, test, &b, backend);
    auto end = clock::now();
    assert(r >= 0 && t >= 0);
    total[0] += std::chrono::duration<double, std::milli>(mid - start).count();
    total[1] += std::chrono::duration<double, std::milli>(end - mid).count();
    double err = hypot(ref[0] - test[0], ref[1] - test[1]);
    maxerr = std::max(maxerr, err);
    if (r != t || a != b || err > 1e-4) {
      printf("DIFF %s ref=%d/%d got=%d/%d err=%g\n",
             i < argc ? argv[i] : "synthetic", a, r, b, t, err);
      bad++;
    }
    if (i < argc)
      counts[r ? a : 2]++;
    if (r)
      prev = cur;
    n++;
  }
  printf("pairs=%d local=%d wide=%d lost=%d differences=%d max_cm=%g "
         "mean_ms_ref=%.3f test=%.3f backend=%d\n",
         n, counts[0], counts[1], counts[2], bad, maxerr, total[0] / n,
         total[1] / n, backend);
  return bad != 0;
}

// Standalone benchmark. Include the implementation to time private stages
// without instrumenting or changing the floor executable.
#include "vision.cpp"
#include <cassert>
#include <chrono>
using Clock = chrono::steady_clock;
static double us(Clock::time_point start) {
  return chrono::duration<double, micro>(Clock::now() - start).count();
}

// Stronger ARM control: Sobel on only the 88 real rows, separable sliding
// box sum. REFLECT_101 supplies y=240. No need for upper border at y=152.
static void cropped(const Mat &im, int *out) {
  Mat dx, dy;
  Mat roi = im.rowRange(152, 240);
  Sobel(roi, dx, CV_16S, 1, 0);
  Sobel(roi, dy, CV_16S, 0, 1);
  int ring[3][320][3] = {}, vertical[320][3] = {};
  for (int y = 1; y <= 87; y++) {
    auto u = dx.ptr<short>(y), v = dy.ptr<short>(y);
    auto row = ring[y % 3];
    for (int x = 1; x <= 318; x++) {
      int a = u[x], b = v[x], products[] = {a * a, a * b, b * b};
      for (int k = 0; k < 3; k++) {
        vertical[x][k] += products[k] - row[x][k];
        row[x][k] = products[k];
      }
    }
    if (y >= 3)
      for (int x = 2; x <= 317; x++)
        for (int k = 0; k < 3; k++)
          *out++ = vertical[x - 1][k] + vertical[x][k] + vertical[x + 1][k];
  }
}
int main(int argc, char **argv) {
  float pts[] = {198, 464, 400, 470, 368, 373, 233, 369};
  assert(argc > 1 && !init_ground(pts, 13.48, 19.54, 35, 0));
  static int ref[N], cpu[N];
  int paths = 2;
#ifdef BOARD
  paths = 3;
#endif
  printf(
      "frame round path tensor_us score_us local_us both_us local_n wide_n\n");
  for (int i = 1; i < argc; i++) {
    Mat im(240, 320, CV_8U);
    FILE *f = fopen(argv[i], "rb");
    assert(f);
    vector<uchar> data(1000000);
    int len = fread(data.data(), 1, data.size(), f);
    fclose(f);
    assert(!decode(data.data(), len, im.data));
    tensor(im, ref);
    cropped(im, cpu);
    assert(!memcmp(cpu, ref, sizeof(ref)));
#ifdef BOARD
    auto hw = dma_tensor(im.data);
    assert(hw && !memcmp(hw, ref, sizeof(ref)));
#endif
    Points expected[2], exact[2];
    auto model = tensor_score(ref);
    for (int m = 0; m < 2; m++)
      exact[m] = select_points(model, m);
    for (int m = 0; m < 2; m++)
      goodFeaturesToTrack(im, expected[m], 48, m ? .0015 : .015, 8, masks[m]);
    for (int r = -1; r < 3; r++)
      for (int j = 0; j < paths; j++) {
        int path = (i + r + j) % paths;
        Points found[2];
        double raw = 0, score_time = 0, local = 0;
        auto start = Clock::now();
        Mat s;
        if (path) {
          int *p = cpu;
          if (path == 1)
            cropped(im, cpu);
#ifdef BOARD
          else
            p = dma_tensor(im.data);
#endif
          raw = us(start);
          assert(p);
          s = tensor_score(p);
          score_time = us(start);
        }
        for (int m = 0; m < 2; m++) {
          if (path)
            found[m] = select_points(s, m);
          else
            goodFeaturesToTrack(im, found[m], 48, m ? .0015 : .015, 8,
                                masks[m]);
          if (!m)
            local = us(start);
        }
        double both = us(start);
        for (int m = 0; m < 2; m++) {
          assert(found[m] == (path ? exact[m] : expected[m]));
          if (r == -1 && path == 1 && found[m] != expected[m]) {
            fprintf(stderr, "point difference %s path=%d mode=%d\n", argv[i],
                    path, m);
            int missing = 0;
            for (auto pt : expected[m])
              missing +=
                  find(found[m].begin(), found[m].end(), pt) == found[m].end();
            fprintf(stderr, "opencv=%zu integer=%zu missing=%d\n",
                    expected[m].size(), found[m].size(), missing);
          }
        }
        if (r >= 0)
          printf("%s %d %d %.2f %.2f %.2f %.2f %zu %zu\n", argv[i], r, path,
                 raw, score_time, local, both, found[0].size(),
                 found[1].size());
      }
  }
}

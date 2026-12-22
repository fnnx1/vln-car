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

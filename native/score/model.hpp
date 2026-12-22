// Input is the exact integer tensor. Avoid rounding double sqrt up to
// the next integer at the boundary of a perfect square.
static int fixed_score(const int *p) {
  int64_t d = int64_t(p[0]) - p[2], b = 2LL * p[1];
  uint64_t rad = (d * d + b * b) * 4096ULL;
  uint64_t root = uint64_t(sqrt(double(rad)));
  if (root * root > rad)
    --root;
  return (p[0] + p[2]) * 64 - int(root);
}
static Mat unpack(const int *p) {
  Mat s = Mat::zeros(240, 320, CV_32F);
  for (int y = 154; y <= 238; y++) {
    float *r = s.ptr<float>(y);
    for (int x = 2; x <= 317; x++)
      r[x] = *p++ * (1.f / 128);
  }
  return s;
}
static void check_fixed(const int *p, const int *ref) {
  for (int i = 0; i < N / 3; i++)
    if (p[i] != fixed_score(ref + i * 3))
      throw runtime_error("PL fixed score mismatch at " + to_string(i));
}

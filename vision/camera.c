// Single camera benchmark. Buffer stays owned by the caller until next grab.
#include <linux/videodev2.h>
#include <sys/mman.h>
#include <sys/ioctl.h>
#include <fcntl.h>
#include <poll.h>
#include <unistd.h>
#include <stdio.h>
#include <errno.h>
#include <stdint.h>
static int fd = -1, held;
static struct v4l2_buffer b;
static void *buf[4];
static size_t len[4];
#define CHECK(c)                                                               \
  do {                                                                         \
    if (!(c)) {                                                                \
      perror(#c);                                                              \
      return -1;                                                               \
    }                                                                          \
  } while (0)
#define IO(op, obj) CHECK(ioctl(fd, VIDIOC_##op, &obj) == 0)
static int compressed;
int start_mode(int mjpeg) {
  compressed = mjpeg;
  unsigned fmt = mjpeg ? V4L2_PIX_FMT_MJPEG : V4L2_PIX_FMT_YUYV;
  fd = open("/dev/video0", O_RDWR | O_NONBLOCK);
  CHECK(fd >= 0);
  struct v4l2_format f = {.type = V4L2_BUF_TYPE_VIDEO_CAPTURE};
  f.fmt.pix.width = 640;
  f.fmt.pix.height = 480;
  f.fmt.pix.pixelformat = fmt;
  IO(S_FMT, f);
  CHECK(f.fmt.pix.pixelformat == fmt && f.fmt.pix.width == 640 &&
        f.fmt.pix.height == 480 && (mjpeg || f.fmt.pix.bytesperline == 1280));
  struct v4l2_requestbuffers req = {
      .count = 4, .type = f.type, .memory = V4L2_MEMORY_MMAP};
  IO(REQBUFS, req);
  CHECK(req.count >= 2 && req.count <= 4);
  b.type = f.type;
  b.memory = req.memory;
  for (unsigned i = 0; i < req.count; i++) {
    b.index = i;
    IO(QUERYBUF, b);
    len[i] = b.length;
    buf[i] = mmap(NULL, b.length, PROT_READ | PROT_WRITE, MAP_SHARED, fd,
                  b.m.offset);
    CHECK(buf[i] != MAP_FAILED);
    IO(QBUF, b);
  }
  IO(STREAMON, f.type);
  return 0;
}
int grab(uint8_t **out, int64_t *us, uint32_t *seq) {
  if (held) {
    IO(QBUF, b);
    held = 0;
  }
  struct pollfd p = {fd, POLLIN, 0};
  for (int i = 0; i < 8; i++) {
    CHECK(poll(&p, 1, 2000) > 0);
    IO(DQBUF, b);
    if (!(b.flags & V4L2_BUF_FLAG_ERROR) &&
        b.bytesused >= (compressed ? 128 : 640 * 480 * 2) &&
        (i == 7 || poll(&p, 1, 0) == 0)) {
      held = 1;
      *out = buf[b.index];
      *seq = b.sequence;
      *us = (b.flags & V4L2_BUF_FLAG_TIMESTAMP_MASK) ==
                    V4L2_BUF_FLAG_TIMESTAMP_MONOTONIC
                ? (int64_t)b.timestamp.tv_sec * 1000000 + b.timestamp.tv_usec
                : 0;
      return 0;
    }
    IO(QBUF, b);
  }
  return -1;
}
void finish(void) {
  if (fd < 0)
    return;
  int type = V4L2_BUF_TYPE_VIDEO_CAPTURE;
  ioctl(fd, VIDIOC_STREAMOFF, &type);
  for (int i = 0; i < 4; i++)
    if (len[i])
      munmap(buf[i], len[i]);
  close(fd);
  fd = -1;
  held = 0;
}
// no_std Rust uses panic=abort. Never allow unwinding across the C ABI.
#include <stdlib.h>
#ifndef VLN_CAPTURE_ONLY
void rust_eh_personality(void) { abort(); }
int start(void) { return start_mode(0); }
#endif
unsigned payload(void) { return b.bytesused; }

#ifndef VLN_CAPTURE_ONLY
#include <setjmp.h>
#include <jpeglib.h>
struct trap {
  struct jpeg_error_mgr base;
  jmp_buf target;
};
static void fail(j_common_ptr c) {
  longjmp(((struct trap *)c->err)->target, 1);
}
// IDCT scaling directly to 160x120 luminance, no RGB decode.
int small_gray(unsigned char *out) {
  struct jpeg_decompress_struct c = {0};
  struct trap err;
  c.err = jpeg_std_error(&err.base);
  err.base.error_exit = fail;
  if (setjmp(err.target)) {
    jpeg_destroy_decompress(&c);
    return -1;
  }
  jpeg_create_decompress(&c);
  jpeg_mem_src(&c, buf[b.index], b.bytesused);
  jpeg_read_header(&c, TRUE);
  c.scale_num = 1;
  c.scale_denom = 4;
  c.out_color_space = JCS_GRAYSCALE;
  if (c.image_width != 640 || c.image_height != 480) {
    jpeg_destroy_decompress(&c);
    return -1;
  }
  jpeg_start_decompress(&c);
  if (c.output_width != 160 || c.output_height != 120) {
    jpeg_destroy_decompress(&c);
    return -1;
  }
  while (c.output_scanline < 120) {
    unsigned char *row = out + 160 * c.output_scanline;
    jpeg_read_scanlines(&c, &row, 1);
  }
  jpeg_finish_decompress(&c);
  jpeg_destroy_decompress(&c);
  for (int i = 0; i < 9600; i++) {
    unsigned char tmp = out[i];
    out[i] = out[19199 - i];
    out[19199 - i] = tmp;
  }
  return 0;
}
#endif

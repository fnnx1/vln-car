// Single owner. Map only the AXI DMA page after loading the matching design.
// Use XRT CMA buffers, never raw userspace addresses, for the HP0 master.
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <xrt/xrt_bo.h>
#include <xrt/xrt_device.h>
#include <xrt_mem.h>
static volatile unsigned *regs;
static xrtDeviceHandle dev;
struct buffer {
  xrtBufferHandle id;
  unsigned addr, size;
  int *data;
};
static struct buffer in, out;
static int buffer_init(struct buffer *b, unsigned size) {
  b->size = size;
  b->id = xrtBOAlloc(dev, size, XCL_BO_FLAGS_CACHEABLE, 0);
  if (!b->id)
    return -1;
  uint64_t addr = xrtBOAddress(b->id);
  if (!addr || addr > 0x20000000 - size || addr % 4)
    return -1;
  b->addr = addr;
  b->data = xrtBOMap(b->id);
  return b->data && b->data != MAP_FAILED ? 0 : -1;
}
static double now(void) {
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec * 1e-9;
}
static int init_buffers(unsigned input_bytes, unsigned output_bytes) {
  // Require the matching loader and its exclusive lock before touching MMIO.
  struct stat held, expected;
  const char *session = getenv("VLN_PL_SESSION");
  if (!session || strcmp(session, "9") || fstat(9, &held) ||
      stat("/run/vln-corners.lock", &expected) ||
      held.st_dev != expected.st_dev || held.st_ino != expected.st_ino ||
      flock(9, LOCK_EX | LOCK_NB))
    return -1;
  if (fcntl(9, F_SETFD, FD_CLOEXEC))
    return -1;
  int fd = open("/dev/mem", O_RDWR | O_SYNC | O_CLOEXEC);
  if (fd < 0)
    return -1;
  regs = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0x40400000);
  close(fd);
  if (regs == MAP_FAILED)
    return -1;
  dev = xrtDeviceOpen(0);
  if (!dev || buffer_init(&in, input_bytes) ||
      buffer_init(&out, output_bytes))
    return -1;
  regs[0] = 4;
  double deadline = now() + .1;
  while (regs[0] & 4)
    if (now() > deadline)
      return -1;
  regs[0] = 1;
  regs[12] = 1;
  return 0;
}
static int *transfer(unsigned input_bytes, unsigned output_bytes) {
  if (xrtBOSync(in.id, XCL_BO_SYNC_BO_TO_DEVICE, input_bytes, 0))
    return NULL;
  regs[18] = out.addr;
  regs[22] = output_bytes;
  regs[6] = in.addr;
  regs[10] = input_bytes;
  double deadline = now() + .08;
  for (;;) {
    unsigned tx = regs[1], rx = regs[13];
    if (((tx | rx) & 0x771) || now() > deadline) {
      fprintf(stderr, "DMA tx=%x rx=%x\n", tx, rx);
      regs[0] = 4;
      return NULL;
    }
    if (tx & rx & 2)
      break;
  }
  if (regs[22] != output_bytes ||
      xrtBOSync(out.id, XCL_BO_SYNC_BO_FROM_DEVICE, output_bytes, 0))
    return NULL;
  return out.data;
}
#if defined(FUSED_SCORE)
int dma_init(void) { return init_buffers(320 * 89, 316 * 85 * 4); }
int *dma_score(const unsigned char *im) {
  if (!dev && dma_init())
    return NULL;
  memcpy(in.data, im + 152 * 320, 320 * 88);
  memcpy((unsigned char *)in.data + 320 * 88, im + 238 * 320, 320);
  return transfer(in.size, out.size);
}
#elif defined(VLN_COMPUTE)
int compute_init(void) {
  return init_buffers(256 * 1024, 512 * 1024);
}
int compute_run(const void *src, unsigned bytes, void *dst, unsigned expected) {
  if (!dev || !bytes || !expected || bytes > in.size || expected > out.size ||
      bytes % 4 || expected % 8)
    return -1;
  memcpy(in.data, src, bytes);
  if (!transfer(bytes, expected))
    return -1;
  memcpy(dst, out.data, expected);
  return 0;
}
#else
int dma_init(void) {
  return init_buffers(320 * 89 * 4, 316 * 85 * 12);
}
int *dma_tensor(const unsigned char *im) {
  if (!dev && dma_init())
    return NULL;
  for (int j = 0; j < 89; j++) {
    const unsigned char *src = im + (j == 88 ? 238 : 152 + j) * 320;
    for (int i = 0; i < 320; i++)
      in.data[j * 320 + i] = src[i];
  }
  return transfer(in.size, out.size);
}
#endif

#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
out=$PWD/target/score
sys=$PWD/target/native/sys
mkdir -p "$out"
g++ -std=c++20 -DFUSED_SCORE -O3 -I/usr/include/opencv5 native/corners.cpp -o "$out/host" -lopencv_core -lopencv_features -lopencv_geometry -lopencv_video -lopencv_imgcodecs -lopencv_imgproc
"$out/host" target/record/[0-9]*.jpg > "$out/host.log"
export PATH=/opt/Xilinx/SDK/2018.3/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin:$PATH
flags=(-Wno-psabi -DFUSED_SCORE -DBOARD -O3 -mcpu=cortex-a9 -mfpu=neon -fPIC -I"$sys/opencv4" -I"$sys/xrt" -idirafter /usr/include)
libs=(-L"$sys" -Wl,--allow-shlib-undefined -lopencv_core -lopencv_imgproc -lopencv_video -lopencv_calib3d -lopencv_imgcodecs -lxrt_core -lxrt_coreutil)
arm-linux-gnueabihf-gcc "${flags[@]}" -c native/dma.c -o "$out/dma.o"
arm-linux-gnueabihf-g++ "${flags[@]}" native/{vision,replay}.cpp "$out/dma.o" "${libs[@]}" -o "$out/replay"
arm-linux-gnueabihf-g++ "${flags[@]}" native/corners.cpp "$out/dma.o" "${libs[@]}" -o "$out/corners"
grep -q 'All user specified timing constraints are met' "$out/timing.rpt"
for f in native/score/{pipe.v,build.tcl} native/pl/vision.v vision/pl/build.tcl; do test "$out/vision.bit" -nt "$f"; done
test "$out/score.bin" -nt "$out/vision.bit"
dir=$(mktemp -d "$out/bundle.XXXXXXXX")
cp native/board.sh "$out"/{replay,corners,score.bin} target/record/[0-9]*.jpg "$dir"
(
  cd "$dir"
  sha256sum board.sh replay corners score.bin [0-9]*.jpg > SHA256SUMS
)
tar czf "$dir.tar.gz" -C "$dir" .
echo "$dir.tar.gz"

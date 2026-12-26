#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
out=$PWD/target/native
mkdir -p "$out"
if [ "${1:-}" = host ]; then
  g++ -std=c++20 -O3 -I/usr/include/opencv5 native/{vision,replay}.cpp -o "$out/test" -lopencv_core -lopencv_features -lopencv_geometry -lopencv_video -lopencv_imgcodecs -lopencv_imgproc
  "$out/test" target/record/[0-9]*.jpg
  g++ -std=c++20 -O3 -I/usr/include/opencv5 native/corners.cpp -o "$out/test-corners" -lopencv_core -lopencv_features -lopencv_geometry -lopencv_video -lopencv_imgcodecs -lopencv_imgproc
  "$out/test-corners" target/record/[0-9]*.jpg > "$out/host-corners.log"
  exit
fi
export PATH=/opt/Xilinx/SDK/2018.3/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin:$PATH
cxx=arm-linux-gnueabihf-g++
cc=arm-linux-gnueabihf-gcc
flags=(-Wno-psabi -O3 -mcpu=cortex-a9 -mfpu=neon -fPIC -DBOARD -I"$out/sys/opencv4" -I"$out/sys/xrt" -idirafter /usr/include)
libs=(-L"$out/sys" -Wl,--allow-shlib-undefined -lopencv_core -lopencv_imgproc -lopencv_video -lopencv_calib3d -lopencv_imgcodecs -lxrt_core -lxrt_coreutil)
$cxx "${flags[@]}" -c native/vision.cpp -o "$out/vision.o"
$cc "${flags[@]}" -c native/dma.c -o "$out/dma.o"
$cxx "${flags[@]}" native/replay.cpp "$out"/{vision,dma}.o "${libs[@]}" -o "$out/replay"
$cxx "${flags[@]}" native/corners.cpp "$out/dma.o" "${libs[@]}" -o "$out/corners"
export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER=arm-linux-gnueabihf-gcc
cargo build --manifest-path native/Cargo.toml --locked --release --target armv7-unknown-linux-gnueabihf
cp native/target/armv7-unknown-linux-gnueabihf/release/floor "$out/"
cargo board
cargo board --manifest-path agent/Cargo.toml
cp agent/target/armv7-unknown-linux-musleabihf/release/vln-agent "$out/vln-agent"
cp target/armv7-unknown-linux-musleabihf/release/vln-car "$out/motor"

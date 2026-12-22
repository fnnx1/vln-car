#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
sys=$PWD/target/native/sys
mkdir -p target/score
export PATH=/opt/Xilinx/SDK/2018.3/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin:$PATH
arm-linux-gnueabihf-g++ -Wno-psabi -DCROPPED_REPLAY -O3 -mcpu=cortex-a9 -mfpu=neon -fPIC -I"$sys/opencv4" -idirafter /usr/include native/{vision,replay}.cpp -L"$sys" -Wl,--allow-shlib-undefined -lopencv_core -lopencv_imgproc -lopencv_video -lopencv_calib3d -lopencv_imgcodecs -o target/score/cpu-replay

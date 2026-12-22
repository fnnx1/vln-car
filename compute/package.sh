#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
compute/test.sh
out=$PWD/target/compute
sys=$PWD/target/native/sys
if [[ ${1:-} == --build ]];then
 (cd "$out"; /opt/Xilinx/Vivado/2018.3/bin/vivado -mode batch -source ../../compute/build.tcl >build.log 2>&1)
fi
for file in compute/{vision.v,build.tcl} vision/pl/build.tcl; do
 test "$out/vision.bit" -nt "$file"
done
grep -q 'All user specified timing constraints are met' "$out/timing.rpt"
grep -q 'BASEVALUE="0x40400000".*INSTANCE="dma"' "$out"/accel/accel.srcs/sources_1/bd/system/hw_handoff/system.hwh
(cd "$out"; node ../../native/pl/convert.cjs compute.bin)
export PATH=/opt/Xilinx/SDK/2018.3/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin:$PATH
cc=arm-linux-gnueabihf-gcc
$cc -O3 -Wall -fPIC -mcpu=cortex-a9 -mfpu=neon -DVLN_COMPUTE -I"$sys/xrt" -idirafter /usr/include -c native/dma.c -o "$out/dma.o"
rustc --edition=2021 compute/verify.rs -o "$out/check-packets"
"$out/check-packets"
rustc --edition=2021 -O --target armv7-unknown-linux-gnueabihf -C linker=$cc -C link-arg="$out/dma.o" \
 -C link-arg="-L$sys" -C link-arg=-lxrt_coreutil -C link-arg=-Wl,--allow-shlib-undefined -C strip=symbols compute/verify.rs -o "$out/verify"
dir=$(mktemp -d "$out/verify.XXXXXXXX")
cp compute/board.sh "$out"/{verify,compute.bin} "$dir"
(cd "$dir";sha256sum board.sh verify compute.bin > SHA256SUMS)
tar czf "$dir.tar.gz" -C "$dir" .
echo "$dir.tar.gz"

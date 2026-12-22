#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p target/compute
rustc --edition=2021 compute/vectors.rs -o target/compute/vectors
iverilog -g2012 -Wall -s test -o target/compute/sim compute/{test,vision}.v
cd target/compute
if [[ -f ../record/915.jpg && -f ../record/918.jpg ]]; then
 for seq in 915 918; do
  ffmpeg -v error -y -i "../record/$seq.jpg" -vf "scale=320:240,hflip,vflip" -pix_fmt gray -f rawvideo "$seq.gray"
 done
 export USE_RECORD=1
fi
./vectors
vvp sim +ideal
vvp sim

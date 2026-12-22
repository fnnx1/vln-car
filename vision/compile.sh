#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
mkdir -p target/sad
rustc --crate-type staticlib --target armv7-unknown-linux-musleabihf -C panic=abort -C opt-level=3 -C relocation-model=pic -C target-cpu=cortex-a9 vision/motion.rs -o target/sad/libmotion.a

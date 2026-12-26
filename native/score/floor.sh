#!/bin/bash
# Package only, using the previously verified score bundle.
set -euo pipefail
cd "$(dirname "$0")/../.."
bundle=${1:?provide an unpacked score bundle}
(
  cd "$bundle"
  sha256sum --check --quiet SHA256SUMS
)
cmp "$bundle/score.bin" target/score/score.bin
export PATH=/opt/Xilinx/SDK/2018.3/gnu/aarch32/lin/gcc-arm-linux-gnueabi/bin:$PATH
export CARGO_TARGET_ARMV7_UNKNOWN_LINUX_GNUEABIHF_LINKER=arm-linux-gnueabihf-gcc
cargo build --manifest-path native/Cargo.toml --features fused-score --locked --release --target armv7-unknown-linux-gnueabihf
cargo board
cargo board --manifest-path agent/Cargo.toml
dir=$(mktemp -d "$PWD/target/score/floor.XXXXXXXX")
cp agent/target/armv7-unknown-linux-musleabihf/release/vln-agent native/board.sh native/target/armv7-unknown-linux-gnueabihf/release/floor "$bundle"/{replay,score.bin,[0-9]*.jpg} "$dir"
cp target/armv7-unknown-linux-musleabihf/release/vln-car "$dir/motor"
(
  cd "$dir"
  sha256sum board.sh floor motor vln-agent replay score.bin [0-9]*.jpg > SHA256SUMS
)
tar czf "$dir.tar.gz" -C "$dir" .
echo "$dir.tar.gz"

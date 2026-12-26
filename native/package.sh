#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
native/build.sh host
native/build.sh
grep -q 'All user specified timing constraints are met' target/corners/timing.rpt
for file in native/pl/{vision.v,build.tcl} vision/pl/build.tcl; do
  test target/corners/vision.bit -nt "$file"
done
(cd target/corners && node ../../native/pl/convert.cjs)
dir=$(mktemp -d "$PWD/target/native/bundle.XXXXXXXX")
cp native/board.sh target/native/{floor,motor,replay,corners,vln-agent} target/corners/corners.bin target/record/[0-9]*.jpg "$dir"
(
  cd "$dir"
  sha256sum board.sh floor motor vln-agent replay corners corners.bin [0-9]*.jpg > SHA256SUMS
)
tar czf "$dir.tar.gz" -C "$dir" .
echo "$dir.tar.gz"

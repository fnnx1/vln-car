#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p target/compute
rustc --edition=2021 compute/vectors.rs -o target/compute/vectors
iverilog -g2012 -Wall -s test -o target/compute/sim compute/{vision,test}.v
cd target/compute
./vectors
vvp sim

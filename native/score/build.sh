#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
mkdir -p target/score
{
  echo '`define FUSED_SCORE'
  cat native/score/pipe.v native/pl/vision.v
} > target/score/vision.v
iverilog -g2012 -o target/score/tb target/score/vision.v native/score/test.v
vvp target/score/tb
cd target/score
/opt/Xilinx/Vivado/2018.3/bin/vivado -mode batch -source ../../native/score/build.tcl > build.log 2>&1
grep -q 'All user specified timing constraints are met' timing.rpt
grep -q 'BASEVALUE="0x40400000".*INSTANCE="dma"' accel/accel.srcs/sources_1/bd/system/hw_handoff/system.hwh
node ../../native/pl/convert.cjs score.bin

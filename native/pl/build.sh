#!/bin/bash
set -eu
cd "$(dirname "$0")/../.."
mkdir -p target/corners
iverilog -g2012 -o target/corners/tb native/pl/*.v
vvp target/corners/tb
cd target/corners
/opt/Xilinx/Vivado/2018.3/bin/vivado -mode batch -source ../../native/pl/build.tcl > build.log 2>&1
grep -q 'All user specified timing constraints are met' timing.rpt
grep -q 'BASEVALUE="0x40400000".*INSTANCE="dma"' accel/accel.srcs/sources_1/bd/system/hw_handoff/system.hwh
# Convert Xilinx .bit packet payload to little endian FPGA manager words.
node ../../native/pl/convert.cjs

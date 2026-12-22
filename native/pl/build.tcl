set here [file dirname [file normalize [info script]]]
set kernel [file join $here vision.v]
set mhz 100
source [file join $here ../../vision/pl/build.tcl]

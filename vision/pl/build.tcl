create_project -force accel ./accel -part xc7z020clg400-1
if {![info exists kernel]} {set kernel [file join [file dirname [info script]] vision.v]}
if {![info exists mhz]} {set mhz 75}
add_files $kernel
update_compile_order -fileset sources_1
create_bd_design system
proc ip {name core} {create_bd_cell -type ip -vlnv xilinx.com:ip:$core $name}
proc bus {a b} {connect_bd_intf_net [get_bd_intf_pins $a] [get_bd_intf_pins $b]}
proc net {a args} {foreach b $args {connect_bd_net [get_bd_pins $a] [get_bd_pins $b]}}
ip ps processing_system7:5.5
set_property -dict [list CONFIG.PCW_USE_S_AXI_HP0 1 CONFIG.PCW_FPGA0_PERIPHERAL_FREQMHZ $mhz CONFIG.PCW_UIPARAM_DDR_BUS_WIDTH {32 Bit} CONFIG.PCW_DDR_RAM_HIGHADDR 0x1FFFFFFF] [get_bd_cells ps]
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 -config {make_external "FIXED_IO, DDR" apply_board_preset "0"} [get_bd_cells ps]
ip dma axi_dma:7.1
set_property -dict [list CONFIG.c_include_sg 0 CONFIG.c_sg_length_width 24 CONFIG.c_mm2s_burst_size 64 CONFIG.c_s2mm_burst_size 64] [get_bd_cells dma]
ip rst proc_sys_reset:5.0
ip mem axi_interconnect:2.1
set_property CONFIG.NUM_MI 1 [get_bd_cells mem]
set_property CONFIG.NUM_SI 2 [get_bd_cells mem]
ip ctl axi_interconnect:2.1
set_property CONFIG.NUM_MI 1 [get_bd_cells ctl]
set_property CONFIG.NUM_SI 1 [get_bd_cells ctl]
create_bd_cell -type module -reference vision v
puts [get_bd_intf_pins v/*]
bus ps/M_AXI_GP0 ctl/S00_AXI
bus ctl/M00_AXI dma/S_AXI_LITE
bus dma/M_AXI_MM2S mem/S00_AXI
bus dma/M_AXI_S2MM mem/S01_AXI
bus mem/M00_AXI ps/S_AXI_HP0
bus dma/M_AXIS_MM2S v/s_axis
bus v/m_axis dma/S_AXIS_S2MM
net ps/FCLK_RESET0_N rst/ext_reset_in
net ps/FCLK_CLK0 rst/slowest_sync_clk ps/M_AXI_GP0_ACLK ps/S_AXI_HP0_ACLK v/clk dma/s_axi_lite_aclk dma/m_axi_mm2s_aclk dma/m_axi_s2mm_aclk mem/ACLK mem/S00_ACLK mem/S01_ACLK mem/M00_ACLK ctl/ACLK ctl/S00_ACLK ctl/M00_ACLK
net rst/peripheral_aresetn v/rst_n dma/axi_resetn mem/ARESETN mem/S00_ARESETN mem/S01_ARESETN mem/M00_ARESETN ctl/ARESETN ctl/S00_ARESETN ctl/M00_ARESETN
assign_bd_address
puts [get_bd_addr_segs ps/Data/*]
validate_bd_design
save_bd_design
set bd [get_files system.bd]
set_property synth_checkpoint_mode None $bd
generate_target all $bd
add_files [make_wrapper -files $bd -top]
set_property top system_wrapper [current_fileset]
synth_design -top system_wrapper -part xc7z020clg400-1
opt_design
place_design
route_design
report_timing_summary -file timing.rpt
report_utilization -hierarchical -file util.rpt
write_bitstream -force vision.bit

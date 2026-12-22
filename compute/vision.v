// Independent overlay. The vision name matches the existing AXI DMA BD.
// 2048 rows of 32 signed i16 lanes. One packet contains a whole program.
// Only the Rust assembler emits legal commands and initialized addresses.
module vision(
 (* X_INTERFACE_PARAMETER="XIL_INTERFACENAME clk, ASSOCIATED_BUSIF s_axis:m_axis, ASSOCIATED_RESET rst_n" *)
 input clk,input rst_n,
 input [31:0] s_axis_tdata,input s_axis_tvalid,output s_axis_tready,input s_axis_tlast,
 output [31:0] m_axis_tdata,output m_axis_tvalid,input m_axis_tready,output m_axis_tlast,output [3:0] m_axis_tkeep);
localparam LOAD=0, VMAC=1, GEMM=2, DOT=3, SUM=4;
localparam H0=0,H1=1,H2=2,INPUTS=3,INIT=4,READ_A=5,BASE=6,
 ISSUE=7,DRAIN=8,REDUCE=9,STORE=10,SEND=11,ADVANCE=12,
 W0=13,W1=14,W2=15,W3=16,PRIME=17;
reg [4:0] state;
reg [2:0] op;
reg [10:0] a,b,d,ra,rb;
reg [11:0] rows;
reg [5:0] width,k,idx,lane;
reg [4:0] shift,offa,offb;
reg [9:0] sa,sb;
reg emit,final_cmd,hi;
reg [3:0] pair;
reg [511:0] loadbuf,qa,qb,arow,alo,blo,xa,xb;
reg [47:0] acc[0:31];
reg signed [47:0] total;
wire scalar=op==DOT || op==SUM;
wire last_lane=scalar || lane+1==width;
wire [47:0] result=scalar?total:acc[lane[4:0]];
assign s_axis_tready=state==H0 || state==H1 || state==H2 || state==INPUTS;
assign m_axis_tvalid=state==SEND;
assign m_axis_tdata=hi?{{16{result[47]}},result[47:32]}:result[31:0];
assign m_axis_tlast=state==SEND && final_cmd && rows==1 && last_lane && hi;
assign m_axis_tkeep=4'hf;

function [15:0] narrow;
 input signed [47:0] v;
 input [4:0] sh;
 reg signed [47:0] x;
 begin
  x=v>>>sh;
  narrow=x>32767?16'h7fff:x< -32768?16'h8000:x[15:0];
 end
endfunction
wire [511:0] packed_acc;
wire writing=state==STORE || (state==INPUTS && s_axis_tvalid && pair==15);
wire [511:0] wr=state==INPUTS?{s_axis_tdata,loadbuf[479:0]}:
 scalar?{496'b0,narrow(total,shift)}:packed_acc;
(* ram_style="block" *) reg [511:0] ram[0:2047];
always @(posedge clk) begin
 if(writing) ram[d]<=wr;
 else qa<=ram[ra];
 qb<=ram[rb];
end

// Pipelined outer product: one K step per cycle. Drain both stages
// before reducing lanes, requantizing, or issuing the next instruction.
reg v1,v2;
always @(posedge clk) begin
 v1<=rst_n && state==ISSUE;
 v2<=rst_n && v1;
end
genvar i;
generate for(i=0;i<32;i=i+1) begin: mac
 reg signed [15:0] lhs,rhs;
 reg signed [31:0] prod;
 wire signed [15:0] av=scalar?xa[i*16+:16]:qa[i*16+:16];
 wire signed [15:0] bv=scalar?xb[i*16+:16]:qb[i*16+:16];
 always @(posedge clk) begin
  lhs<=op==GEMM?$signed(arow[idx[4:0]*16+:16]):av;
  rhs<=op==SUM?16'sd1:bv;
  prod<=lhs*rhs;
  if(state==BASE)
   acc[i]<=op==VMAC?{{32{qa[i*16+15]}},qa[i*16+:16]}:48'd0;
  else if(v2 && i<width)
   acc[i]<=acc[i]+{{16{prod[31]}},prod};
 end
 assign packed_acc[i*16+:16]=i<width?narrow(acc[i],shift):16'd0;
end endgenerate

always @(posedge clk) begin
 if(!rst_n) begin
  state<=H0;pair<=0;hi<=0;lane<=0;op<=0;rows<=0;final_cmd<=0;
 end else case(state)
 H0: if(s_axis_tvalid) begin
  op<=s_axis_tdata[31:29];emit<=s_axis_tdata[28];
  a<=s_axis_tdata[10:0];b<=s_axis_tdata[21:11];state<=H1;
 end
 H1: if(s_axis_tvalid) begin
  d<=s_axis_tdata[10:0];rows<=s_axis_tdata[22:11];
  width<=s_axis_tdata[28:23];state<=H2;
 end
 H2: if(s_axis_tvalid) begin
  final_cmd<=s_axis_tlast;
  shift<=s_axis_tdata[31:27]; k<=s_axis_tdata[5:0];
  sa<=s_axis_tdata[9:0];sb<=s_axis_tdata[19:10];
  offa<=s_axis_tdata[24:20];offb<=s_axis_tdata[24:20];
  state<=op==LOAD?INPUTS:INIT;
 end
 INPUTS: if(s_axis_tvalid) begin
  loadbuf[pair*32+:32]<=s_axis_tdata;pair<=pair+1;
  if(pair==15) begin
   rows<=rows-1;d<=d+1;
   if(rows==1)state<=H0;
  end
 end
 INIT: begin
  ra<=op==VMAC?d:a;rb<=b;idx<=0;total<=0;state<=READ_A;
 end
 READ_A: state<=BASE;
 BASE: begin
  arow<=qa;
  if(scalar) begin ra<=a;rb<=b;state<=W0;end
  else begin
   // BRAM outputs for the first step are latched in the next cycle.
   ra<=a;rb<=b;state<=PRIME;
  end
 end
 // Both patches share an x offset. Read adjacent words to allow
 // unaligned windows across a bank boundary.
 W0: begin ra<=a+1;rb<=b+1;state<=W1;end
 W1: begin alo<=qa;blo<=qb;state<=W2;end
 W2: begin
  xa<={qa,alo}>>(offa*16);xb<={qb,blo}>>(offb*16);state<=W3;
 end
 W3: state<=ISSUE;
 PRIME: begin rb<=b+1;state<=ISSUE;end
 ISSUE: begin
  if(scalar && rows>1)begin
   a<=a+sa;b<=b+sb;ra<=a+sa;rb<=b+sb;
   rows<=rows-1;state<=W0;
  end else if(op==GEMM && idx+1<k)begin
   idx<=idx+1;rb<=rb+1;
  end else state<=DRAIN;
 end
 DRAIN: if(!v1 && !v2)begin lane<=0;state<=scalar?REDUCE:STORE;end
 REDUCE: begin
  total<=total+$signed(acc[lane[4:0]]);
  if(lane+1==width)begin lane<=0;state<=STORE;end
  else lane<=lane+1;
 end
 STORE: begin hi<=0;state<=emit?SEND:ADVANCE;end
 SEND: if(m_axis_tready)begin
  hi<=!hi;
  if(hi)begin
   if(last_lane)state<=ADVANCE;
   else lane<=lane+1;
  end
 end
 ADVANCE: if(rows==1)state<=H0;
 else begin
  a<=a+1;d<=d+1;if(op==VMAC)b<=b+1;
  rows<=rows-1;state<=INIT;
 end
 default: state<=H0;
 endcase
end
endmodule

module vision(
 (* X_INTERFACE_PARAMETER="XIL_INTERFACENAME clk, ASSOCIATED_BUSIF s_axis:m_axis, ASSOCIATED_RESET rst_n" *)
 input clk, input rst_n,
 input [31:0] s_axis_tdata,input s_axis_tvalid,output s_axis_tready,input s_axis_tlast,
 output [31:0] m_axis_tdata,output m_axis_tvalid,input m_axis_tready,output m_axis_tlast,output [3:0] m_axis_tkeep);
// 48 tiles. Each tile is 20x20 pairs (previous low byte, current next).
// Compare previous central 8x8 to all 13x13 offsets in row-major order.
reg [7:0] refbuf[0:63],cur[0:399];
reg [8:0] pos;
reg [3:0] dx,dy;
reg [5:0] sample;
reg [13:0] sum;
reg [1:0] state;
reg last;
localparam LOAD=0, RUN=1, SEND=2;
assign s_axis_tready=state==LOAD;
assign m_axis_tvalid=state==SEND;
assign m_axis_tdata={18'd0,sum};
assign m_axis_tlast=last && dx==12 && dy==12 && state==SEND;
assign m_axis_tkeep=15;
reg [4:0] x,y;
wire [8:0] addr=(dy+sample[5:3])*20+dx+sample[2:0];
wire [7:0] a=refbuf[sample],b=cur[addr];
wire [7:0] diff=a>b?a-b:b-a;
always @(posedge clk) begin
 if(!rst_n) begin
  state<=LOAD; x<=0;y<=0;pos<=0;sample<=0;sum<=0;dx<=0;dy<=0;last<=0;
 end else case(state)
 LOAD: if(s_axis_tvalid) begin
  cur[pos]<=s_axis_tdata[15:8];
  if(x>=6 && x<14 && y>=6 && y<14) refbuf[(y-6)*8+x-6]<=s_axis_tdata[7:0];
  x<=x==19?0:x+1;
  if(x==19) y<=y==19?0:y+1;
  pos<=pos==399?0:pos+1;
  if(pos==399) begin state<=RUN; last<=s_axis_tlast; end
 end
 RUN: begin
  sum<=sum+diff;
  sample<=sample+1;
  if(sample==63) state<=SEND;
 end
 SEND: if(m_axis_tready) begin
  sum<=0;
  state<=RUN;
  dx<=dx==12?0:dx+1;
  if(dx==12) begin
   dy<=dy==12?0:dy+1;
   if(dy==12) state<=LOAD;
  end
 end
 endcase
end
endmodule

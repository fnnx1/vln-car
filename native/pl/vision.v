// A 320x89 raster (y=152..240 with REFLECT_101 at 240), one pixel per
// input word. Emit Gxx,Gxy,Gyy for 316x85 valid centres, row major.
// Stalls freeze both line buffers. Invalid margins never reach the DMA.
module vision(
 (* X_INTERFACE_PARAMETER="XIL_INTERFACENAME clk, ASSOCIATED_BUSIF s_axis:m_axis, ASSOCIATED_RESET rst_n" *)
 input clk, input rst_n,
 input [31:0] s_axis_tdata,input s_axis_tvalid,output s_axis_tready,input s_axis_tlast,
 output [31:0] m_axis_tdata,output m_axis_tvalid,input m_axis_tready,output m_axis_tlast,output [3:0] m_axis_tkeep);
  reg [8 : 0] x;
  reg [6 : 0] y;
  reg [15 : 0] rows[0 : 319];
  reg [131 : 0] grads[0 : 319];
  reg [23 : 0] left1, left2;
  reg [1 : 0] phase, word;
  reg [8 : 0] col;
  reg [6 : 0] row;
  reg last;
  reg signed [10 : 0] dx, dy;
  reg [131 : 0] up;
  reg [68 : 0] prev1, prev2;
  reg signed [24 : 0] xx, xy, yy;
  wire [15 : 0] old = rows[x];
`ifdef FUSED_SCORE
  reg [1 : 0] byte_index;
  reg [23 : 0] pending;
  wire [23 : 0] pixels = {old, byte_index == 0 ? s_axis_tdata[7 : 0] : pending[7 : 0]};
  wire ce = !m_axis_tvalid || m_axis_tready;
  wire available = byte_index != 0 || s_axis_tvalid;
  reg packet_end, go;
  score_pipe pipe(clk,
                  rst_n,
                  ce,
                  go,
                  last,
                  xx,
                  xy,
                  yy,
                  m_axis_tdata,
                  m_axis_tvalid,
                  m_axis_tlast);
`else
  wire [23 : 0] pixels = {old, s_axis_tdata[7 : 0]};
`endif
  function
    signed [10 : 0] smooth;
    input [23 : 0] p;
    begin
      smooth = p[23 : 16] + 2 * p[15 : 8] + p[7 : 0];
    end
  endfunction
  function
    signed [10 : 0] delta;
    input [23 : 0] p;
    begin
      delta = $signed({1'b0, p[7 : 0]}) - $signed({1'b0, p[23 : 16]});
    end
  endfunction
  wire signed [21 : 0] a = dx * dx, b = dx * dy, c = dy * dy;
  wire signed [22 : 0] va = a + $signed(up[21 : 0]) + $signed(up[87 : 66]);
  wire signed [22 : 0] vb = b + $signed(up[43 : 22]) + $signed(up[109 : 88]);
  wire signed [22 : 0] vc = c + $signed(up[65 : 44]) + $signed(up[131 : 110]);
`ifdef FUSED_SCORE
  assign s_axis_tready = phase == 0 && byte_index == 0 && ce;
`else
  assign s_axis_tready = phase == 0;
  assign m_axis_tvalid = phase == 3;
  assign m_axis_tdata = word == 0   ? {{7{xx[24]}}, xx}
                        : word == 1 ? {{7{xy[24]}}, xy}
                                    : {{7{yy[24]}}, yy};

  assign m_axis_tlast = last && phase == 3 && word == 2;
`endif
  assign m_axis_tkeep = 15;
  always @(posedge clk) begin
    if (!rst_n) begin
      phase <= 0;
      x <= 0;
      y <= 0;
      word <= 0;
      last <= 0;
`ifdef FUSED_SCORE
      byte_index <= 0;
      go <= 0;
    end else if (ce) begin
      go <= 0;
      case (phase)
        0:
          if (available) begin
            byte_index <= byte_index + 1;
            pending <= byte_index == 0 ? s_axis_tdata[31 : 8] : pending >> 8;
            if (byte_index == 0)
              packet_end <= s_axis_tlast;
            last <= byte_index == 3 && packet_end;
`else
    end else begin
      case (phase)
        0:
          if (s_axis_tvalid) begin
            last <= s_axis_tlast;
`endif
            rows[x] <= pixels[15 : 0];
            left1 <= pixels;
            left2 <= left1;
            dx <= smooth(pixels) - smooth(left2);
            dy <= delta(pixels) + 2 * delta(left1) + delta(left2);
            up <= grads[x];
            col <= x;
            row <= y;
            x <= x == 319 ? 0 : x + 1;
`ifdef FUSED_SCORE
            if (x == 319)
              y <= packet_end ? 0 : y + 1;
`else
            if (x == 319)
              y <= s_axis_tlast ? 0 : y + 1;
`endif
            phase <= 1;
          end
        1: begin
          grads[col] <= {up[65 : 0], c, b, a};
          prev2 <= prev1;
          prev1 <= {vc, vb, va};
          xx <= va + $signed(prev1[22 : 0]) + $signed(prev2[22 : 0]);
          xy <= vb + $signed(prev1[45 : 23]) + $signed(prev2[45 : 23]);
          yy <= vc + $signed(prev1[68 : 46]) + $signed(prev2[68 : 46]);
`ifdef FUSED_SCORE
          go <= col >= 4 && row >= 4;
          phase <= 0;
        end
`else
          phase <= col >= 4 && row >= 4 ? 3 : 0;
        end
        3:
          if (m_axis_tready) begin
            if (word == 2) begin
              word <= 0;
              phase <= 0;
            end else
              word <= word + 1;
          end
`endif
        default:
          phase <= 0;
      endcase
    end
  end
endmodule

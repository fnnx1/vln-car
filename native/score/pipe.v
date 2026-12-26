// 2*lambda_min in Q6. floor(sqrt(D)*64) via radix-4 restoring sqrt.
// Adjacent stages share only registers. Freeze the entire pipe on stalls.
module score_pipe (
    input clk,
    rst_n,
    ce,
    valid,
    last,
    input signed [24:0] xx,
    xy,
    yy,
    output [31:0] data,
    output send,
    final_word
);
  reg signed [24:0] diff;
  reg signed [25:0] cross2;
  reg [49:0] a, b;
  reg [24:0] t0, t1;
  reg [63:0] rad [0:32];
  reg [33:0] remn[0:32];
  reg [31:0] root[0:32], trace[0:32];
  reg [34:0] flags, ends;
  always @(posedge clk) begin
    if (!rst_n) begin
      flags <= 0;
      ends  <= 0;
    end else if (ce) begin
      flags <= {flags[33:0], valid};
      ends <= {ends[33:0], last};
      diff <= xx - yy;
      cross2 <= xy + xy;
      t0 <= xx + yy;
      a <= diff * diff;
      b <= cross2 * cross2;
      t1 <= t0;
      rad[0] <= {2'b0, a + b, 12'd0};
      trace[0] <= {1'b0, t1, 6'd0};
      root[0] <= 0;
      remn[0] <= 0;
    end
  end
  genvar i;
  generate
    for (i = 0; i < 32; i = i + 1) begin : digit
      wire [33:0] x = {remn[i][31:0], rad[i][63:62]};
      wire [33:0] trial = {root[i], 2'b01};
      wire [34:0] sub = {1'b0, x} - {1'b0, trial};
      always @(posedge clk)
        if (ce) begin
          remn[i+1]  <= sub[34] ? x : sub[33:0];
          root[i+1]  <= {root[i][30:0], ~sub[34]};
          rad[i+1]   <= rad[i] << 2;
          trace[i+1] <= trace[i];
        end
    end
  endgenerate
  assign data = trace[32] - root[32];
  assign send = flags[34];
  assign final_word = send && ends[34];
endmodule

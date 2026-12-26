`timescale 1ns / 1ps
module test;
  reg clk = 0, rst = 0, valid = 0, ready = 0;
  always #5 clk = ~clk;
  reg [7:0] p[0:28479];
  integer a, b, c;
  reg signed [63:0] d, t;
  integer i, j, x, y, u, v, k, dx, dy, sum, frame;
  wire take, send, last;
  wire [31:0] data;
  wire [ 3:0] keep;
  vision dut (
      clk,
      rst,
      {p[i+3], p[i+2], p[i+1], p[i]},
      valid,
      take,
      i == 28476,
      data,
      send,
      ready,
      last,
      keep
  );
  initial begin
    repeat (3) @(negedge clk);
    rst = 1;
    for (frame = 0; frame < 2; frame = frame + 1) begin
      for (i = 0; i < 28480; i = i + 1) p[i] = frame == 0 ? $random : ((i % 320) % 4 < 2 ? 255 : 0);
      i = 0;
      j = 0;
      while (j < 26860) begin
        ready = ($random & 3) != 0;
        if (!valid || take) valid = (i < 28480) && (($random & 7) != 0);
        @(posedge clk);
        if (valid && take) i <= i + 4;
        if (send && ready) begin
          x = j % 316 + 2;
          y = j / 316 + 2;
          a = 0;
          b = 0;
          c = 0;
          for (u = -1; u <= 1; u = u + 1)
          for (v = -1; v <= 1; v = v + 1) begin
            k  = (y + v) * 320 + x + u;
            dx = p[k-319] + 2 * p[k+1] + p[k+321] - p[k-321] - 2 * p[k-1] - p[k+319];
            dy = p[k+319] + 2 * p[k+320] + p[k+321] - p[k-321] - 2 * p[k-320] - p[k-319];
            a  = a + dx * dx;
            b  = b + dx * dy;
            c  = c + dy * dy;
          end
          d = a - c;
          t = b;
          d = (d * d + 4 * t * t) << 12;
          t = $rtoi($sqrt(d));
          if (t * t > d) t = t - 1;
          sum = (a + c) * 64 - t;
          if (data !== sum || last !== (j == 26859) || keep !== 15)
            $fatal(1, "%d got %d want %d", j, $signed(data), sum);
          j = j + 1;
        end
        @(negedge clk);
      end
    end
    $display("53720 score words matched");
    $finish;
  end
  initial #10000000 $fatal(1, "timeout");
endmodule

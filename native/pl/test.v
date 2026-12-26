`timescale 1ns / 1ps
module test;
  reg clk = 0, rst = 0, valid = 0, ready = 0;
  always #5 clk = ~clk;
  reg [7:0] p[0:28479];
  integer i, j, x, y, u, v, k, dx, dy, sum, frame;
  wire take, send, last;
  wire [31:0] data;
  wire [ 3:0] keep;
  vision dut (
      clk,
      rst,
      {24'd0, p[i]},
      valid,
      take,
      i == 28479,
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
      while (j < 80580) begin
        ready = ($random & 3) != 0;
        if (!valid || take) valid = (i < 28480) && (($random & 7) != 0);
        @(posedge clk);
        if (valid && take) i <= i + 1;
        if (send && ready) begin
          x   = (j / 3) % 316 + 2;
          y   = (j / 3) / 316 + 2;
          sum = 0;
          for (u = -1; u <= 1; u = u + 1)
          for (v = -1; v <= 1; v = v + 1) begin
            k   = (y + v) * 320 + x + u;
            dx  = p[k-319] + 2 * p[k+1] + p[k+321] - p[k-321] - 2 * p[k-1] - p[k+319];
            dy  = p[k+319] + 2 * p[k+320] + p[k+321] - p[k-321] - 2 * p[k-320] - p[k-319];
            sum = sum + (j % 3 == 0 ? dx * dx : j % 3 == 1 ? dx * dy : dy * dy);
          end
          if (data !== sum || last !== (j == 80579) || keep !== 15)
            $fatal(1, "%d got %d want %d", j, $signed(data), sum);
          j = j + 1;
        end
        @(negedge clk);
      end
    end
    $display("161160 tensor words matched");
    $finish;
  end
  initial #10000000 $fatal(1, "timeout");
endmodule

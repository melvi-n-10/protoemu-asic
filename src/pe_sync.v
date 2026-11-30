/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * Two-flop synchronizer for asynchronous pin inputs.
 * Latency: input change is visible on `q` 2 clock cycles later.
 */

`default_nettype none

module pe_sync #(
    parameter W = 1
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [W-1:0] d,
    output wire [W-1:0] q
);

  reg [W-1:0] s1, s2;

  always @(posedge clk) begin
    if (!rst_n) begin
      s1 <= {W{1'b0}};
      s2 <= {W{1'b0}};
    end else begin
      s1 <= d;
      s2 <= s1;
    end
  end

  assign q = s2;

endmodule

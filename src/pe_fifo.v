/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * Small synchronous FIFO (flops). Push and pop in the same cycle are allowed,
 * including when full (the pop frees the slot), matching the reference model
 * where the engine runs before host FIFO operations.
 */

`default_nettype none

module pe_fifo #(
    parameter W     = 32,
    parameter DEPTH = 4,        // power of two
    parameter AW    = 2
) (
    input  wire          clk,
    input  wire          rst_n,
    input  wire          push,
    input  wire [W-1:0]  push_data,
    input  wire          pop,
    output wire [W-1:0]  head,
    output wire          empty,
    output wire          full,
    output wire [AW:0]   level
);

  reg [W-1:0]  mem [0:DEPTH-1];
  reg [AW-1:0] rd, wr;
  reg [AW:0]   cnt;

  wire do_pop  = pop && (cnt != 0);
  wire do_push = push && (cnt != DEPTH || do_pop);

  assign head  = mem[rd];
  assign empty = (cnt == 0);
  assign full  = (cnt == DEPTH);
  assign level = cnt;

  integer i;
  always @(posedge clk) begin
    if (!rst_n) begin
      rd  <= 0;
      wr  <= 0;
      cnt <= 0;
      for (i = 0; i < DEPTH; i = i + 1) mem[i] <= {W{1'b0}};
    end else begin
      if (do_push) begin
        mem[wr] <= push_data;
        wr      <= wr + 1'b1;
      end
      if (do_pop) rd <= rd + 1'b1;
      cnt <= cnt + {{AW{1'b0}}, do_push} - {{AW{1'b0}}, do_pop};
    end
  end

`ifdef FORMAL
`include "pe_fifo_props.vh"
`endif

endmodule

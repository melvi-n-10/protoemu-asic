/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * Fixed-function UART transmitter (8N1, LSB first). Milestone M1 only:
 * it proves pin timing end to end before the programmable engine replaces it.
 *
 * `divisor` = clock cycles per bit (e.g. 434 for 115200 baud at 50 MHz).
 * A `start` pulse while !busy latches `data` and sends one frame.
 * `start` while busy is ignored.
 */

`default_nettype none

module uart_tx (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [12:0] divisor,   // cycles per bit, must be >= 2
    input  wire        start,
    input  wire [7:0]  data,
    output wire        tx,
    output wire        busy
);

  reg [9:0]  shift;      // {stop, data[7:0], start}, shifted out LSB first
  reg [3:0]  bits_left;  // bits still to send in this frame (incl. current)
  reg [12:0] count;      // cycles left in current bit
  reg        tx_r;

  assign busy = (bits_left != 4'd0);
  assign tx   = tx_r;

  always @(posedge clk) begin
    if (!rst_n) begin
      shift     <= 10'h3FF;
      bits_left <= 4'd0;
      count     <= 13'd0;
      tx_r      <= 1'b1;       // UART idle level is high
    end else if (!busy) begin
      tx_r <= 1'b1;
      if (start) begin
        shift     <= {1'b1, data, 1'b0};
        bits_left <= 4'd10;
        count     <= divisor - 13'd1;
        tx_r      <= 1'b0;     // start bit goes out immediately
      end
    end else if (count != 13'd0) begin
      count <= count - 13'd1;
    end else begin
      // end of current bit: advance to the next one
      shift     <= {1'b1, shift[9:1]};
      bits_left <= bits_left - 4'd1;
      count     <= divisor - 13'd1;
      tx_r      <= (bits_left == 4'd1) ? 1'b1 : shift[1];
    end
  end

endmodule

/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * Host interface: SPI target, mode 0 (CPOL=0, CPHA=0), MSB first.
 * SCK, MOSI and CS_N arrive through 2-flop synchronizers and are oversampled
 * in the system clock domain: SCK must be <= clk/10 (4 MHz at 40 MHz).
 *
 * One transaction per CS_N low period. First byte = command {op[7:4], eng[3:0]}
 * (eng 0..3 = engine, 15 = global registers). See docs/host_interface.md.
 *
 *   0x1e  write reg   : addr, d3, d2, d1, d0                (MSB first)
 *   0x2e  read reg    : addr, dummy, -> d3, d2, d1, d0
 *   0x30  write imem  : start addr, then 3 bytes per word, auto-increment
 *   0x4e  push TX FIFO: 4 bytes per word, repeat
 *   0x5e  pop RX FIFO : dummy, -> 4 bytes per word, repeat (0 when empty). A word is
 *                       only removed once the host clocks its first bit.
 *   0x60  status      : dummy, -> 4 bytes
 */

`default_nettype none

module pe_host (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        sck,        // synchronized
    input  wire        mosi,       // synchronized
    input  wire        csn,        // synchronized
    output reg         miso,

    // register bus
    output reg         wr_en,
    output reg  [3:0]  wr_eng,
    output reg  [3:0]  wr_addr,
    output reg  [31:0] wr_data,
    output reg  [3:0]  rd_eng,
    output reg  [3:0]  rd_addr,
    input  wire [31:0] rd_data,    // combinational from rd_eng/rd_addr

    // instruction memory
    output reg         imem_we,
    output reg  [4:0]  imem_waddr,
    output reg  [23:0] imem_wdata,

    // FIFOs (eng selects which engine)
    output reg         tx_push,
    output reg  [3:0]  fifo_eng,
    output reg  [31:0] tx_data,
    output reg         rx_pop,
    input  wire [31:0] rx_head,    // head of RX FIFO selected by fifo_eng
    input  wire        rx_empty,

    input  wire [31:0] status
);

  localparam OP_WR = 4'h1, OP_RD = 4'h2, OP_IMEM = 4'h3, OP_PUSH = 4'h4,
             OP_POP = 4'h5, OP_STAT = 4'h6;

  reg        sck_d;
  reg [2:0]  bitcnt;
  reg [7:0]  rx_sr;
  reg [7:0]  tx_sr;
  reg [7:0]  cmd;
  reg [3:0]  idx;        // byte index in transaction, saturates at 15
  reg [1:0]  sub;        // byte index inside a streamed word
  reg [31:0] acc;        // incoming word accumulator
  reg [31:0] word;       // outgoing word
  reg [4:0]  wptr;
  reg        pop_pend;   // word loaded for output; pop it once the host clocks its first bit

  wire active = ~csn;
  wire rise   = active & sck & ~sck_d;
  wire fall   = active & ~sck & sck_d;
  wire [7:0] b = {rx_sr[6:0], mosi};   // completed byte on the 8th rising edge
  wire [3:0] op = cmd[7:4];
  wire [31:0] popped = rx_empty ? 32'd0 : rx_head;

  always @(posedge clk) begin
    if (!rst_n) begin
      sck_d <= 1'b0; bitcnt <= 3'd0; rx_sr <= 8'd0; tx_sr <= 8'd0; miso <= 1'b0;
      cmd <= 8'd0; idx <= 4'd0; sub <= 2'd0; acc <= 32'd0; word <= 32'd0; wptr <= 5'd0;
      wr_en <= 1'b0; wr_eng <= 4'd0; wr_addr <= 4'd0; wr_data <= 32'd0;
      rd_eng <= 4'd0; rd_addr <= 4'd0;
      imem_we <= 1'b0; imem_waddr <= 5'd0; imem_wdata <= 24'd0;
      tx_push <= 1'b0; fifo_eng <= 4'd0; tx_data <= 32'd0; rx_pop <= 1'b0; pop_pend <= 1'b0;
    end else begin
      sck_d   <= sck;
      wr_en   <= 1'b0;
      imem_we <= 1'b0;
      tx_push <= 1'b0;
      rx_pop  <= 1'b0;

      if (!active) begin
        bitcnt <= 3'd0;
        idx    <= 4'd0;
        sub    <= 2'd0;
        tx_sr  <= 8'd0;
        pop_pend <= 1'b0;
      end else begin
        if (fall) begin
          miso  <= tx_sr[7];
          tx_sr <= {tx_sr[6:0], 1'b0};
        end
        if (rise) begin
          if (bitcnt == 3'd0 && pop_pend) begin
            rx_pop   <= 1'b1;          // host is now reading the peeked word
            pop_pend <= 1'b0;
          end
          rx_sr  <= b;
          bitcnt <= bitcnt + 3'd1;
          if (bitcnt == 3'd7) begin
            idx   <= (idx == 4'd15) ? 4'd15 : idx + 4'd1;
            tx_sr <= 8'd0;
            if (idx == 4'd0) begin
              cmd      <= b;
              rd_eng   <= b[3:0];
              fifo_eng <= b[3:0];
              sub      <= 2'd0;
            end else begin
              case (op)
                OP_WR: begin
                  if (idx == 4'd1) wr_addr <= b[3:0];
                  acc <= {acc[23:0], b};
                  if (idx == 4'd5) begin
                    wr_en   <= 1'b1;
                    wr_eng  <= cmd[3:0];
                    wr_data <= {acc[23:0], b};
                  end
                end
                OP_RD: begin
                  if (idx == 4'd1) rd_addr <= b[3:0];
                  if (idx == 4'd2) begin word <= rd_data; tx_sr <= rd_data[31:24]; end
                  if (idx == 4'd3) tx_sr <= word[23:16];
                  if (idx == 4'd4) tx_sr <= word[15:8];
                  if (idx == 4'd5) tx_sr <= word[7:0];
                end
                OP_IMEM: begin
                  if (idx == 4'd1) begin
                    wptr <= b[4:0];
                    sub  <= 2'd0;
                  end else begin
                    acc <= {acc[23:0], b};
                    if (sub == 2'd2) begin
                      imem_we    <= 1'b1;
                      imem_waddr <= wptr;
                      imem_wdata <= {acc[15:0], b};
                      wptr       <= wptr + 5'd1;
                      sub        <= 2'd0;
                    end else begin
                      sub <= sub + 2'd1;
                    end
                  end
                end
                OP_PUSH: begin
                  acc <= {acc[23:0], b};
                  sub <= sub + 2'd1;
                  if (sub == 2'd3) begin
                    tx_push <= 1'b1;
                    tx_data <= {acc[23:0], b};
                  end
                end
                OP_POP: begin
                  // byte k+1's data is loaded when byte k completes
                  if (idx == 4'd1 || sub == 2'd3) begin
                    word     <= popped;          // peek; popped on the next byte's first edge
                    tx_sr    <= popped[31:24];
                    pop_pend <= ~rx_empty;
                    sub      <= 2'd0;
                  end else begin
                    tx_sr <= (sub == 2'd0) ? word[23:16] : (sub == 2'd1) ? word[15:8] : word[7:0];
                    sub   <= sub + 2'd1;
                  end
                end
                OP_STAT: begin
                  if (idx == 4'd1) begin word <= status; tx_sr <= status[31:24]; end
                  if (idx == 4'd2) tx_sr <= word[23:16];
                  if (idx == 4'd3) tx_sr <= word[15:8];
                  if (idx == 4'd4) tx_sr <= word[7:0];
                end
                default: ;
              endcase
            end
          end
        end
      end
    end
  end

`ifdef FORMAL
`include "pe_host_props.vh"
`endif

endmodule

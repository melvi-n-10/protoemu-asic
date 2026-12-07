/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * ProtoEmu core: 2 engines, shared 32x24 instruction memory, per-engine 4-deep
 * TX/RX FIFOs, 8 event flags, TIME counter, host SPI register interface and the
 * pin crossbar (owner + open-drain). Register map: docs/host_interface.md.
 */

`default_nettype none

module pe_core (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [15:0] pins_in,     // synchronized logical pins P0..P15
    output wire [15:0] pins_out,
    output wire [15:0] pins_oe,
    input  wire        host_sck,    // synchronized
    input  wire        host_mosi,
    input  wire        host_csn,
    output wire        host_miso,
    output wire        irq_out,     // |(irq & irq_mask)
    output wire        irq_on_p14   // global CFG: drive irq_out on P14's pad
);

  localparam N = 2;
  localparam [31:0] ID = 32'h5045_4D32;   // "PEM2": ProtoEmu, 2 engines

  // ------------------------------------------------------------------
  // host interface
  // ------------------------------------------------------------------
  wire        wr_en, imem_we, tx_push, rx_pop;
  wire [3:0]  wr_eng, wr_addr, rd_eng, rd_addr, fifo_eng;
  wire [31:0] wr_data, tx_data;
  wire [4:0]  imem_waddr;
  wire [23:0] imem_wdata;
  reg  [31:0] rd_data;
  reg  [31:0] rx_head_sel;
  reg         rx_empty_sel;
  wire [31:0] status;

  pe_host u_host (
      .clk(clk), .rst_n(rst_n), .sck(host_sck), .mosi(host_mosi), .csn(host_csn),
      .miso(host_miso),
      .wr_en(wr_en), .wr_eng(wr_eng), .wr_addr(wr_addr), .wr_data(wr_data),
      .rd_eng(rd_eng), .rd_addr(rd_addr), .rd_data(rd_data),
      .imem_we(imem_we), .imem_waddr(imem_waddr), .imem_wdata(imem_wdata),
      .tx_push(tx_push), .fifo_eng(fifo_eng), .tx_data(tx_data),
      .rx_pop(rx_pop), .rx_head(rx_head_sel), .rx_empty(rx_empty_sel),
      .status(status));

  // ------------------------------------------------------------------
  // instruction memory (async reset: contents defined before first load)
  // ------------------------------------------------------------------
  reg [23:0] imem [0:31];
  integer k;
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      for (k = 0; k < 32; k = k + 1) imem[k] <= 24'd0;
    end else if (imem_we) begin
      imem[imem_waddr] <= imem_wdata;
    end
  end

  // ------------------------------------------------------------------
  // global registers
  // ------------------------------------------------------------------
  reg [15:0] g_owner;       // bit p: engine driving pin p (0 or 1)
  reg [15:0] g_open_drain;
  reg [7:0]  g_irq_mask;
  reg        g_irq_p14;
  reg [31:0] time_now;
  wire [7:0] ev_flags, irq;

  wire g_wr = wr_en && wr_eng == 4'hF;
  always @(posedge clk) begin
    if (!rst_n) begin
      g_owner <= 16'd0; g_open_drain <= 16'd0; g_irq_mask <= 8'd0; g_irq_p14 <= 1'b0;
      time_now <= 32'd0;
    end else begin
      time_now <= time_now + 32'd1;
      if (g_wr) begin
        case (wr_addr)
          4'd0: g_owner      <= wr_data[15:0];
          4'd1: g_open_drain <= wr_data[15:0];
          4'd4: g_irq_mask   <= wr_data[7:0];
          4'd7: g_irq_p14    <= wr_data[0];
          default: ;
        endcase
      end
    end
  end
  wire [7:0] host_ev_set = (g_wr && wr_addr == 4'd2) ? wr_data[7:0]  : 8'd0;
  wire [7:0] host_ev_clr = (g_wr && wr_addr == 4'd2) ? wr_data[15:8] : 8'd0;
  wire [7:0] host_irq_clr = (g_wr && wr_addr == 4'd3) ? wr_data[7:0] : 8'd0;

  assign irq_out    = |(irq & g_irq_mask);
  assign irq_on_p14 = g_irq_p14;

  // ------------------------------------------------------------------
  // engines
  // ------------------------------------------------------------------
  wire [7:0]  e_set   [0:N-1];
  wire [7:0]  e_clr   [0:N-1];
  wire [7:0]  e_pulse [0:N-1];
  wire [7:0]  e_irq   [0:N-1];
  wire [15:0] e_val   [0:N-1];
  wire [15:0] e_en    [0:N-1];
  wire [4:0]  e_pc    [0:N-1];
  wire [31:0] tx_head [0:N-1];
  wire [31:0] rx_head [0:N-1];
  wire        tx_empty[0:N-1];
  wire        rx_empty[0:N-1];
  wire        rx_full [0:N-1];
  wire [2:0]  tx_lvl  [0:N-1];
  wire [2:0]  rx_lvl  [0:N-1];
  wire [31:0] cfg_rd  [0:N-1];
  wire        tx_pop_e  [0:N-1];
  wire        rx_push_e [0:N-1];
  wire [31:0] rx_data_e [0:N-1];

  genvar g;
  generate
    for (g = 0; g < N; g = g + 1) begin : eng
      // ---- per-engine registers ----
      reg        en;
      reg [4:0]  start_pc;
      reg [23:0] clkdiv;
      reg [31:0] execctrl, shiftctrl, pinctrl, codec, crc_poly, crc_seed;
      reg [15:0] timeout;
      reg [23:0] sync_load;
      reg        restart;

      wire my_wr = wr_en && wr_eng == g;
      always @(posedge clk) begin
        if (!rst_n) begin
          en <= 1'b0; start_pc <= 5'd0; restart <= 1'b0;
          clkdiv <= 24'h100;
          execctrl  <= 32'h0000_1F00;                     // wrap 0..31
          shiftctrl <= 32'h0020_2003;                     // shift right both, thresholds 32
          pinctrl   <= 32'h0010_0100;                     // out_count 1, set_count 1
          codec     <= 32'h1000_0000;                     // crc width 16
          crc_poly  <= 32'd0; crc_seed <= 32'd0; timeout <= 16'd0; sync_load <= 24'd0;
        end else begin
          restart <= 1'b0;
          if (my_wr) begin
            case (wr_addr)
              4'd0: begin en <= wr_data[0]; restart <= wr_data[1]; start_pc <= wr_data[12:8]; end
              4'd1: clkdiv    <= wr_data[23:0];
              4'd2: execctrl  <= wr_data;
              4'd3: shiftctrl <= wr_data;
              4'd4: pinctrl   <= wr_data;
              4'd5: codec     <= wr_data;
              4'd6: crc_poly  <= wr_data;
              4'd7: crc_seed  <= wr_data;
              4'd8: timeout   <= wr_data[15:0];
              4'd9: sync_load <= wr_data[23:0];
              default: ;
            endcase
          end
        end
      end

      reg [31:0] rdv;
      assign cfg_rd[g] = rdv;
      always @(*) begin
        case (rd_addr)
          4'd0:  rdv = {19'd0, start_pc, 7'd0, en};
          4'd1:  rdv = {8'd0, clkdiv};
          4'd2:  rdv = execctrl;
          4'd3:  rdv = shiftctrl;
          4'd4:  rdv = pinctrl;
          4'd5:  rdv = codec;
          4'd6:  rdv = crc_poly;
          4'd7:  rdv = crc_seed;
          4'd8:  rdv = {16'd0, timeout};
          4'd9:  rdv = {8'd0, sync_load};
          4'd10: rdv = {16'd0, 1'b0, rx_lvl[g], 1'b0, tx_lvl[g], 3'd0, e_pc[g]};
          default: rdv = 32'd0;
        endcase
      end

      pe_engine u_eng (
          .clk(clk), .rst_n(rst_n), .en(en), .restart(restart), .start_pc(start_pc),
          .cfg_clkdiv(clkdiv),
          .cfg_wrap_bottom(execctrl[4:0]), .cfg_wrap_top(execctrl[12:8]),
          .cfg_jmp_pin(execctrl[19:16]), .cfg_side_count(execctrl[21:20]),
          .cfg_in_shift_right(shiftctrl[0]), .cfg_out_shift_right(shiftctrl[1]),
          .cfg_autopush(shiftctrl[2]), .cfg_autopull(shiftctrl[3]),
          .cfg_push_thresh(shiftctrl[13:8]), .cfg_pull_thresh(shiftctrl[21:16]),
          .cfg_in_base(pinctrl[3:0]), .cfg_out_base(pinctrl[7:4]), .cfg_out_count(pinctrl[12:8]),
          .cfg_set_base(pinctrl[19:16]), .cfg_set_count(pinctrl[23:20]),
          .cfg_side_base(pinctrl[27:24]),
          .cfg_nrzi_tx(codec[0]), .cfg_nrzi_rx(codec[1]), .cfg_nrzi_toggle_on_one(codec[2]),
          .cfg_out_diff(codec[3]),
          .cfg_stuff_len(codec[7:4]), .cfg_stuff_same(codec[8]), .cfg_stuff_path_rx(codec[9]),
          .cfg_destuff(codec[10]),
          .cfg_crc_poly(crc_poly), .cfg_crc_width(codec[29:24]), .cfg_crc_reflect(codec[16]),
          .cfg_crc_seed(crc_seed), .cfg_crc_feed_out(codec[17]), .cfg_crc_feed_in(codec[18]),
          .cfg_timeout(timeout), .cfg_sync_load(sync_load),
          .pc(e_pc[g]), .instr(imem[e_pc[g]]),
          .pins(pins_in), .out_val(e_val[g]), .out_en(e_en[g]),
          .time_now(time_now),
          .ev_flags(ev_flags), .ev_set(e_set[g]), .ev_clr(e_clr[g]), .ev_pulse(e_pulse[g]),
          .ev_irq(e_irq[g]),
          .tx_data(tx_head[g]), .tx_empty(tx_empty[g]), .tx_level({1'b0, tx_lvl[g]}),
          .tx_pop(tx_pop_e[g]),
          .rx_full(rx_full[g]), .rx_level({1'b0, rx_lvl[g]}), .rx_push(rx_push_e[g]),
          .rx_data(rx_data_e[g]));

      wire tx_full_unused;
      pe_fifo #(.W(32), .DEPTH(4), .AW(2)) u_tx (
          .clk(clk), .rst_n(rst_n), .push(tx_push && fifo_eng == g), .push_data(tx_data),
          .pop(tx_pop_e[g]), .head(tx_head[g]), .empty(tx_empty[g]), .full(tx_full_unused),
          .level(tx_lvl[g]));
      pe_fifo #(.W(32), .DEPTH(4), .AW(2)) u_rx (
          .clk(clk), .rst_n(rst_n), .push(rx_push_e[g]), .push_data(rx_data_e[g]),
          .pop(rx_pop && fifo_eng == g), .head(rx_head[g]), .empty(rx_empty[g]),
          .full(rx_full[g]), .level(rx_lvl[g]));
    end
  endgenerate

  // ------------------------------------------------------------------
  // events
  // ------------------------------------------------------------------
  pe_events u_ev (
      .clk(clk), .rst_n(rst_n),
      .set(e_set[0] | e_set[1]), .clr(e_clr[0] | e_clr[1]), .pulse(e_pulse[0] | e_pulse[1]),
      .irq_set(e_irq[0] | e_irq[1]), .host_set(host_ev_set), .host_clr(host_ev_clr),
      .irq_clr(host_irq_clr), .flags(ev_flags), .irq(irq));

  // ------------------------------------------------------------------
  // host read mux, FIFO select, status
  // ------------------------------------------------------------------
  always @(*) begin
    if (rd_eng == 4'hF) begin
      case (rd_addr)
        4'd0: rd_data = {16'd0, g_owner};
        4'd1: rd_data = {16'd0, g_open_drain};
        4'd2: rd_data = {24'd0, ev_flags};
        4'd3: rd_data = {24'd0, irq};
        4'd4: rd_data = {24'd0, g_irq_mask};
        4'd5: rd_data = ID;
        4'd6: rd_data = time_now;
        4'd7: rd_data = {31'd0, g_irq_p14};
        default: rd_data = 32'd0;
      endcase
    end else if (rd_eng < N) begin
      rd_data = cfg_rd[rd_eng[0]];
    end else begin
      rd_data = 32'd0;
    end
    rx_head_sel  = rx_head[fifo_eng[0]];
    rx_empty_sel = (fifo_eng < N) ? rx_empty[fifo_eng[0]] : 1'b1;
  end

  //  [31:24] irq  [23:16] events  [15:12] E1 rx  [11:8] E1 tx  [7:4] E0 rx  [3:0] E0 tx
  assign status = {irq, ev_flags, 1'b0, rx_lvl[1], 1'b0, tx_lvl[1], 1'b0, rx_lvl[0], 1'b0, tx_lvl[0]};

  // ------------------------------------------------------------------
  // pin crossbar: owner selects the engine; open-drain drives low only
  // ------------------------------------------------------------------
  genvar p;
  generate
    for (p = 0; p < 16; p = p + 1) begin : pin
      wire v = g_owner[p] ? e_val[1][p] : e_val[0][p];
      wire e = g_owner[p] ? e_en[1][p]  : e_en[0][p];
      assign pins_out[p] = g_open_drain[p] ? 1'b0 : v;
      assign pins_oe[p]  = g_open_drain[p] ? (e & ~v) : e;
    end
  endgenerate

`ifdef FORMAL
`include "pe_core_props.vh"
`endif

endmodule

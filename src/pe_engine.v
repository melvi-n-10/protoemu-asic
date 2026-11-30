/*
 * Copyright (c) 2026 Melvin Biju
 * SPDX-License-Identifier: Apache-2.0
 *
 * ProtoEmu engine: one programmable pin state machine (ISA v0.2, docs/isa.md).
 *
 * This RTL mirrors model/pe_model.py (Engine.step / Engine._evaluate) line for
 * line: the combinational block computes the next state with blocking
 * assignments in the same order as the Python, and the differential test
 * (test/engine) compares the two every cycle. Keep them in step: change the
 * model and the RTL together.
 */

`default_nettype none

module pe_engine (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,
    input  wire        restart,             // host restart: PC <- start_pc, clear delay/divider/exec/wait
    input  wire [4:0]  start_pc,

    // ---- configuration (see EngineConfig in the model) ----
    input  wire [23:0] cfg_clkdiv,          // 16.8
    input  wire [4:0]  cfg_wrap_bottom,
    input  wire [4:0]  cfg_wrap_top,
    input  wire [3:0]  cfg_jmp_pin,
    input  wire [1:0]  cfg_side_count,
    input  wire        cfg_in_shift_right,
    input  wire        cfg_out_shift_right,
    input  wire        cfg_autopush,
    input  wire [5:0]  cfg_push_thresh,     // 1..32
    input  wire        cfg_autopull,
    input  wire [5:0]  cfg_pull_thresh,     // 1..32
    input  wire [3:0]  cfg_in_base,
    input  wire [3:0]  cfg_out_base,
    input  wire [4:0]  cfg_out_count,       // 0..16
    input  wire [3:0]  cfg_set_base,
    input  wire [3:0]  cfg_set_count,       // 0..8
    input  wire [3:0]  cfg_side_base,
    input  wire        cfg_nrzi_tx,
    input  wire        cfg_nrzi_rx,
    input  wire        cfg_nrzi_toggle_on_one,
    input  wire [3:0]  cfg_stuff_len,
    input  wire        cfg_stuff_same,
    input  wire        cfg_stuff_path_rx,
    input  wire        cfg_destuff,
    input  wire [31:0] cfg_crc_poly,
    input  wire [5:0]  cfg_crc_width,       // 1..32
    input  wire        cfg_crc_reflect,
    input  wire [31:0] cfg_crc_seed,
    input  wire        cfg_crc_feed_out,
    input  wire        cfg_crc_feed_in,
    input  wire [15:0] cfg_timeout,
    input  wire [23:0] cfg_sync_load,

    // ---- instruction memory read port (combinational) ----
    output wire [4:0]  pc,
    input  wire [23:0] instr,

    // ---- pins (already synchronized) ----
    input  wire [15:0] pins,
    output wire [15:0] out_val,
    output wire [15:0] out_en,

    input  wire [31:0] time_now,

    // ---- shared events ----
    input  wire [7:0]  ev_flags,
    output reg  [7:0]  ev_set,
    output reg  [7:0]  ev_clr,
    output reg  [7:0]  ev_pulse,
    output reg  [7:0]  ev_irq,

    // ---- FIFOs ----
    input  wire [31:0] tx_data,
    input  wire        tx_empty,
    input  wire [3:0]  tx_level,
    output reg         tx_pop,
    input  wire        rx_full,
    input  wire [3:0]  rx_level,
    output reg         rx_push,
    output reg  [31:0] rx_data
);

  // ---------------------------------------------------------------------
  // state
  // ---------------------------------------------------------------------
  reg [4:0]  r_pc;
  reg [31:0] r_x, r_y, r_isr, r_osr;
  reg [5:0]  r_isr_count, r_osr_count;
  reg        r_z, r_to;
  reg [24:0] r_acc;
  reg [5:0]  r_dly;
  reg        r_exec_valid;
  reg [23:0] r_exec_word;
  reg [15:0] r_wait_ticks;
  reg        r_waiting;
  reg [31:0] r_crc;
  reg        r_crc_on;
  reg [3:0]  r_run;
  reg        r_run_last;
  reg        r_nrzi_tx_level, r_nrzi_rx_prev;
  reg [15:0] r_out_val, r_out_en;
  reg [15:0] r_prev_pins;

  assign pc      = r_pc;
  assign out_val = r_out_val;
  assign out_en  = r_out_en;

  // next-state copies
  reg [4:0]  n_pc;
  reg [31:0] n_x, n_y, n_isr, n_osr;
  reg [5:0]  n_isr_count, n_osr_count;
  reg        n_z, n_to;
  reg [24:0] n_acc;
  reg [5:0]  n_dly;
  reg        n_exec_valid;
  reg [23:0] n_exec_word;
  reg [15:0] n_wait_ticks;
  reg        n_waiting;
  reg [31:0] n_crc;
  reg        n_crc_on;
  reg [3:0]  n_run;
  reg        n_run_last;
  reg        n_nrzi_tx_level, n_nrzi_rx_prev;
  reg [15:0] n_out_val, n_out_en;

  // ---------------------------------------------------------------------
  // helpers (pure functions)
  // ---------------------------------------------------------------------
  function [15:0] rotr16(input [15:0] v, input [3:0] n);
    reg [31:0] vv;
    begin
      vv = {v, v} >> n;
      rotr16 = vv[15:0];
    end
  endfunction

  function [15:0] rotl16(input [15:0] v, input [3:0] n);
    reg [31:0] vv;
    begin
      vv = {v, v} << n;
      rotl16 = vv[31:16];
    end
  endfunction

  // write `count` pins starting at `base` (wrapping) from value[count-1:0]:
  // rotate value and a count-wide mask left by base (two 16-bit rotators per use)
  function [15:0] wpins(input [15:0] cur, input [3:0] base, input [4:0] count,
                        input [31:0] value);
    reg [15:0] m;
    begin
      m     = rotl16((count[4] ? 16'hFFFF : ((16'd1 << count[3:0]) - 16'd1)), base);
      wpins = (cur & ~m) | (rotl16(value[15:0], base) & m);
    end
  endfunction

  function [31:0] mask_n(input [5:0] n);  // n = 1..32 -> n low ones; n = 0 -> 0
    mask_n = (n == 6'd0) ? 32'd0 : (32'hFFFF_FFFF >> (6'd32 - n));
  endfunction

  function [31:0] bitrev32(input [31:0] v);
    integer k;
    begin
      for (k = 0; k < 32; k = k + 1) bitrev32[k] = v[31-k];
    end
  endfunction

  function [31:0] crc_bit(input [31:0] crc, input b, input [31:0] poly,
                          input [5:0] w, input refl);
    reg [31:0] m, r;
    reg        fb;
    begin
      m = mask_n(w);
      if (refl) begin
        fb = b ^ crc[0];
        r  = (crc >> 1) ^ (fb ? poly : 32'd0);
      end else begin
        fb = b ^ crc[w - 6'd1];
        r  = ((crc << 1) & m) ^ (fb ? poly : 32'd0);
      end
      crc_bit = r & m;
    end
  endfunction

  // ---------------------------------------------------------------------
  // combinational next state (mirrors Engine.step / _evaluate)
  // ---------------------------------------------------------------------
  // decode / scratch
  reg [24:0] acc_inc, div_eff;
  reg        tick;
  reg [23:0] word;
  reg [3:0]  op;
  reg [5:0]  ds;
  reg [13:0] o;
  reg [2:0]  delay_bits;
  reg [5:0]  delay;
  reg        from_exec;
  reg        done;
  reg        jump;
  reg [4:0]  jump_to;
  reg        new_exec_v;
  reg [23:0] new_exec;
  reg [15:0] pins_rel;
  reg        cond_ok;
  reg [5:0]  n_bits;
  reg [31:0] data, v;
  reg        b0, drop, stall;
  reg        tmp_bit;
  reg [6:0]  sum_count;
  reg [3:0]  pidx;
  reg [3:0]  run_tmp;
  reg [31:0] sext;
  reg [31:0] r;
  reg [15:0] wt;

  // run counter update, returns new run (uses/updates n_run_last via caller)
  function [3:0] run_next(input [3:0] run, input last, input b, input same);
    begin
      if (same)
        run_next = (b == last && run != 4'd0) ? ((run == 4'd15) ? 4'd15 : run + 4'd1) : 4'd1;
      else
        run_next = b ? ((run == 4'd15) ? 4'd15 : run + 4'd1) : 4'd0;
    end
  endfunction

  always @(*) begin
    // defaults: hold
    n_pc = r_pc; n_x = r_x; n_y = r_y; n_isr = r_isr; n_osr = r_osr;
    n_isr_count = r_isr_count; n_osr_count = r_osr_count;
    n_z = r_z; n_to = r_to; n_acc = r_acc; n_dly = r_dly;
    n_exec_valid = r_exec_valid; n_exec_word = r_exec_word;
    n_wait_ticks = r_wait_ticks; n_waiting = r_waiting;
    n_crc = r_crc; n_crc_on = r_crc_on; n_run = r_run; n_run_last = r_run_last;
    n_nrzi_tx_level = r_nrzi_tx_level; n_nrzi_rx_prev = r_nrzi_rx_prev;
    n_out_val = r_out_val; n_out_en = r_out_en;
    ev_set = 8'd0; ev_clr = 8'd0; ev_pulse = 8'd0; ev_irq = 8'd0;
    tx_pop = 1'b0; rx_push = 1'b0; rx_data = 32'd0;

    // scratch defaults (avoid latches)
    word = 24'd0; op = 4'd0; ds = 6'd0; o = 14'd0; delay_bits = 3'd6; delay = 6'd0;
    from_exec = 1'b0; done = 1'b1; jump = 1'b0; jump_to = 5'd0;
    new_exec_v = 1'b0; new_exec = 24'd0; pins_rel = 16'd0; cond_ok = 1'b0;
    n_bits = 6'd0; data = 32'd0; v = 32'd0; b0 = 1'b0; drop = 1'b0; stall = 1'b0;
    tmp_bit = 1'b0; sum_count = 7'd0; pidx = 4'd0; run_tmp = 4'd0; sext = 32'd0;
    r = 32'd0; wt = 16'd0;

    // divider
    acc_inc = r_acc + 25'h100;
    div_eff = (cfg_clkdiv < 24'h100) ? 25'h100 : {1'b0, cfg_clkdiv};
    tick    = (acc_inc >= div_eff);
    n_acc   = tick ? (acc_inc - div_eff) : acc_inc;

    if (!en) begin
      n_acc = 25'd0;
    end else if (r_dly != 6'd0) begin
      if (tick) n_dly = r_dly - 6'd1;
    end else begin
      word      = r_exec_valid ? r_exec_word : instr;
      op        = word[23:20];
      if (tick || (op == 4'd1 && r_waiting)) begin   // isa.md 11.3
        ds         = word[19:14];
        o          = word[13:0];
        delay_bits = 3'd6 - {1'b0, cfg_side_count};
        delay      = ds & ((6'd1 << delay_bits) - 6'd1);
        from_exec  = r_exec_valid;
        pins_rel   = rotr16(pins, cfg_in_base);

        case (op)
          // ---------------- JMP ----------------
          4'd0: begin
            case (o[13:10])
              4'd0:  cond_ok = 1'b1;
              4'd1:  cond_ok = (r_x == 32'd0);
              4'd2:  begin cond_ok = (r_x != 32'd0); n_x = r_x - 32'd1; end
              4'd3:  cond_ok = (r_y == 32'd0);
              4'd4:  begin cond_ok = (r_y != 32'd0); n_y = r_y - 32'd1; end
              4'd5:  cond_ok = (r_x != r_y);
              4'd6:  cond_ok = pins[cfg_jmp_pin];
              4'd7:  cond_ok = ~pins[cfg_jmp_pin];
              4'd8:  cond_ok = (r_osr_count < cfg_pull_thresh);
              4'd9:  cond_ok = (rx_level != 4'd0);
              4'd10: cond_ok = r_z;
              4'd11: cond_ok = ~r_z;
              4'd12: begin
                cond_ok = ev_flags[o[8:6]] & ~o[9];   // arg 0..7 valid; 8..15 never set
                if (cond_ok) ev_clr[o[8:6]] = 1'b1;
              end
              4'd13: cond_ok = r_to;
              4'd14: cond_ok = (cfg_stuff_len != 4'd0) && (r_run >= cfg_stuff_len);
              default: cond_ok = tx_empty;
            endcase
            if (cond_ok) begin jump = 1'b1; jump_to = o[4:0]; end
          end

          // ---------------- WAIT ----------------
          4'd1: begin
            wt = r_waiting ? r_wait_ticks : 16'd0;
            n_waiting = 1'b1;
            case (o[12:10])
              3'd0: cond_ok = (pins[o[3:0]] == o[13]);
              3'd1: cond_ok = (pins_rel[o[3:0]] == o[13]);
              3'd2: cond_ok = (ev_flags[o[2:0]] == o[13]);
              3'd3: begin
                pidx    = cfg_in_base + o[3:0];
                cond_ok = (pins[pidx] == o[13]) && (r_prev_pins[pidx] != o[13]);
              end
              3'd4: cond_ok = (((pins_rel[3:0] & o[7:4]) == o[3:0]) == o[13]);
              default: cond_ok = 1'b0;
            endcase
            if (cond_ok) begin
              n_to = 1'b0;
              if (o[12:10] == 3'd2 && o[13]) ev_clr[o[2:0]] = 1'b1;
            end else if (o[9] && cfg_timeout != 16'd0 && tick &&
                         ({1'b0, wt} + 17'd1 >= {1'b0, cfg_timeout})) begin
              n_to = 1'b1;
            end else begin
              done = 1'b0;
              if (tick) wt = wt + 16'd1;
            end
            n_wait_ticks = wt;
            if (done) begin
              n_waiting = 1'b0;
              if (o[8]) n_acc = {1'b0, cfg_sync_load};
            end
          end

          // ---------------- IN ----------------
          4'd2: begin
            n_bits    = (o[4:0] == 5'd0) ? 6'd32 : {1'b0, o[4:0]};
            sum_count = {1'b0, r_isr_count} + {1'b0, n_bits};
            if (cfg_autopush && sum_count >= {1'b0, cfg_push_thresh} && rx_full) begin
              done = 1'b0;
            end else begin
              drop = 1'b0;
              if (o[13:11] == 3'd0) begin
                data = {16'd0, pins_rel};
                b0   = data[0];
                if (cfg_nrzi_rx) begin
                  tmp_bit        = (b0 == r_nrzi_rx_prev);
                  n_nrzi_rx_prev = b0;
                  b0             = cfg_nrzi_toggle_on_one ? ~tmp_bit : tmp_bit;
                  data[0]        = b0;
                end
                if (cfg_stuff_len != 4'd0 && cfg_stuff_path_rx) begin
                  drop       = cfg_destuff && (r_run >= cfg_stuff_len);
                  n_run      = run_next(r_run, r_run_last, b0, cfg_stuff_same);
                  n_run_last = b0;
                end
                if (n_bits == 6'd1 && r_crc_on && cfg_crc_feed_in && !drop)
                  n_crc = crc_bit(r_crc, b0, cfg_crc_poly, cfg_crc_width, cfg_crc_reflect);
              end else begin
                case (o[13:11])
                  3'd1: data = r_x;
                  3'd2: data = r_y;
                  3'd4: data = r_isr;
                  3'd5: data = r_osr;
                  default: data = 32'd0;
                endcase
              end
              if (!drop) begin
                data = data & mask_n(n_bits);
                if (cfg_in_shift_right)
                  n_isr = (r_isr >> n_bits) | (data << (6'd32 - n_bits));
                else
                  n_isr = (r_isr << n_bits) | data;
                n_isr_count = (sum_count > 7'd32) ? 6'd32 : sum_count[5:0];
                if (cfg_autopush && n_isr_count >= cfg_push_thresh) begin
                  rx_push     = 1'b1;
                  rx_data     = n_isr;
                  n_isr       = 32'd0;
                  n_isr_count = 6'd0;
                end
              end
            end
          end

          // ---------------- OUT ----------------
          4'd3: begin
            n_bits = (o[4:0] == 5'd0) ? 6'd32 : {1'b0, o[4:0]};
            v      = r_osr;
            sum_count = {1'b0, r_osr_count};
            if (cfg_autopull && r_osr_count >= cfg_pull_thresh) begin
              if (tx_empty) begin
                done = 1'b0;
              end else begin
                v         = tx_data;
                sum_count = 7'd0;
                tx_pop    = 1'b1;
              end
            end
            if (done) begin
              if (cfg_out_shift_right) begin
                data  = v & mask_n(n_bits);
                n_osr = v >> n_bits;
              end else begin
                data  = (v >> (6'd32 - n_bits)) & mask_n(n_bits);
                n_osr = v << n_bits;
              end
              sum_count   = sum_count + {1'b0, n_bits};
              n_osr_count = (sum_count > 7'd32) ? 6'd32 : sum_count[5:0];
              case (o[13:11])
                3'd0: begin
                  if (n_bits == 6'd1 && r_crc_on && cfg_crc_feed_out)
                    n_crc = crc_bit(r_crc, data[0], cfg_crc_poly, cfg_crc_width, cfg_crc_reflect);
                  // out_pins(data)
                  b0 = data[0];
                  if (cfg_stuff_len != 4'd0 && !cfg_stuff_path_rx) begin
                    n_run      = run_next(r_run, r_run_last, b0, cfg_stuff_same);
                    n_run_last = b0;
                  end
                  if (cfg_nrzi_tx) begin
                    n_nrzi_tx_level = r_nrzi_tx_level ^ (cfg_nrzi_toggle_on_one ? b0 : ~b0);
                    data[0]         = n_nrzi_tx_level;
                  end
                  n_out_val = wpins(r_out_val, cfg_out_base, cfg_out_count, data);
                end
                3'd1: n_x = data;
                3'd2: n_y = data;
                3'd4: n_out_en = wpins(r_out_en, cfg_out_base, cfg_out_count, data);
                3'd5: begin jump = 1'b1; jump_to = data[4:0]; end
                3'd6: begin n_isr = data; n_isr_count = n_bits; end
                3'd7: begin new_exec_v = 1'b1; new_exec = data[23:0]; end
                default: ;
              endcase
            end
          end

          // ---------------- PUSH / PULL ----------------
          4'd4: begin
            if (o[13]) begin  // pull
              if (o[12] && r_osr_count < cfg_pull_thresh) begin
              end else if (!tx_empty) begin
                n_osr = tx_data; n_osr_count = 6'd0; tx_pop = 1'b1;
              end else if (o[11]) begin
                done = 1'b0;
              end else begin
                n_osr = r_x; n_osr_count = 6'd0;
              end
            end else begin    // push
              if (o[12] && r_isr_count < cfg_push_thresh) begin
              end else if (!rx_full) begin
                rx_push = 1'b1; rx_data = r_isr; n_isr = 32'd0; n_isr_count = 6'd0;
              end else if (o[11]) begin
                done = 1'b0;
              end else begin
                n_isr = 32'd0; n_isr_count = 6'd0;
              end
            end
          end

          // ---------------- MOV ----------------
          4'd5: begin
            case (o[8:5])
              4'd0: v = {16'd0, pins_rel};
              4'd1: v = r_x;
              4'd2: v = r_y;
              4'd4: v = {14'd0, r_to, r_z, rx_level, tx_level, ev_flags};
              4'd5: v = r_isr;
              4'd6: v = r_osr;
              4'd7: v = r_crc;
              4'd8: v = time_now;
              default: v = 32'd0;
            endcase
            if (o[10:9] == 2'd1)      v = ~v;
            else if (o[10:9] == 2'd2) v = bitrev32(v);
            case (o[13:11])
              3'd0: begin
                b0 = v[0];
                if (cfg_stuff_len != 4'd0 && !cfg_stuff_path_rx) begin
                  n_run      = run_next(r_run, r_run_last, b0, cfg_stuff_same);
                  n_run_last = b0;
                end
                if (cfg_nrzi_tx) begin
                  n_nrzi_tx_level = r_nrzi_tx_level ^ (cfg_nrzi_toggle_on_one ? b0 : ~b0);
                  v[0]            = n_nrzi_tx_level;
                end
                n_out_val = wpins(r_out_val, cfg_out_base, cfg_out_count, v);
              end
              3'd1: n_x = v;
              3'd2: n_y = v;
              3'd3: n_out_en = wpins(r_out_en, cfg_out_base, cfg_out_count, v);
              3'd4: begin new_exec_v = 1'b1; new_exec = v[23:0]; end
              3'd5: begin jump = 1'b1; jump_to = v[4:0]; end
              3'd6: begin n_isr = v; n_isr_count = 6'd0; end
              default: begin n_osr = v; n_osr_count = 6'd0; end
            endcase
          end

          // ---------------- SET ----------------
          4'd6: begin
            case (o[13:11])
              3'd0: begin
                n_out_val = wpins(r_out_val, cfg_set_base, {1'b0, cfg_set_count}, {24'd0, o[7:0]});
                if (cfg_nrzi_tx && cfg_set_base == cfg_out_base) n_nrzi_tx_level = o[0];
              end
              3'd1: n_x = {24'd0, o[7:0]};
              3'd2: n_y = {24'd0, o[7:0]};
              3'd3: n_out_en = wpins(r_out_en, cfg_set_base, {1'b0, cfg_set_count}, {24'd0, o[7:0]});
              default: ;
            endcase
          end

          // ---------------- ALU ----------------
          4'd7: begin
            r    = o[13] ? r_y : r_x;
            sext = {{22{o[9]}}, o[9:0]};
            case (o[12:10])
              3'd0: begin r = r + sext; n_z = (r == 32'd0); end
              3'd1: n_z = (r == sext);
              3'd2: n_z = (r < {22'd0, o[9:0]});
              3'd3: begin r = r & {22'd0, o[9:0]}; n_z = (r == 32'd0); end
              default: ;
            endcase
            if (o[12:10] == 3'd0 || o[12:10] == 3'd3) begin
              if (o[13]) n_y = r; else n_x = r;
            end
          end

          // ---------------- EVT ----------------
          4'd8: begin
            case (o[13:12])
              2'd0: begin ev_set[o[2:0]] = 1'b1;   if (o[3]) ev_irq[o[2:0]] = 1'b1; end
              2'd1: ev_clr[o[2:0]] = 1'b1;
              2'd2: begin ev_pulse[o[2:0]] = 1'b1; if (o[3]) ev_irq[o[2:0]] = 1'b1; end
              default: ;
            endcase
          end

          // ---------------- CRC ----------------
          4'd9: begin
            case (o[13:12])
              2'd0: n_crc = cfg_crc_seed & mask_n(cfg_crc_width);
              2'd1: n_crc_on = 1'b1;
              2'd2: n_crc_on = 1'b0;
              default: ;
            endcase
          end

          default: ;  // 10..15: NOP
        endcase

        // side-set: whenever evaluated, wins over the instruction's pin writes
        if (cfg_side_count != 2'd0)
          n_out_val = wpins(n_out_val, cfg_side_base, {3'd0, cfg_side_count},
                            {26'd0, ds} >> delay_bits);

        if (done) begin
          n_exec_valid = new_exec_v;
          n_exec_word  = new_exec_v ? new_exec : r_exec_word;
          if (jump)
            n_pc = jump_to;
          else if (!from_exec)
            n_pc = (r_pc == cfg_wrap_top) ? cfg_wrap_bottom : r_pc + 5'd1;
          n_dly = delay;
        end
        // stalled: PC and delay hold; no stalling path emits FIFO or event side effects
      end
    end
  end

  // ---------------------------------------------------------------------
  // registers
  // ---------------------------------------------------------------------
  always @(posedge clk) begin
    if (!rst_n) begin
      r_pc <= 5'd0; r_x <= 32'd0; r_y <= 32'd0; r_isr <= 32'd0; r_osr <= 32'd0;
      r_isr_count <= 6'd0; r_osr_count <= 6'd32;
      r_z <= 1'b0; r_to <= 1'b0; r_acc <= 25'd0; r_dly <= 6'd0;
      r_exec_valid <= 1'b0; r_exec_word <= 24'd0;
      r_wait_ticks <= 16'd0; r_waiting <= 1'b0;
      r_crc <= 32'd0; r_crc_on <= 1'b0; r_run <= 4'd0; r_run_last <= 1'b0;
      r_nrzi_tx_level <= 1'b1; r_nrzi_rx_prev <= 1'b1;
      r_out_val <= 16'd0; r_out_en <= 16'd0; r_prev_pins <= 16'd0;
    end else if (restart) begin
      // Engine.restart(): only control state is reset; registers, FIFOs, pins keep values
      r_pc <= start_pc; r_dly <= 6'd0; r_acc <= 25'd0;
      r_exec_valid <= 1'b0; r_waiting <= 1'b0; r_prev_pins <= pins;
    end else begin
      r_pc <= n_pc; r_x <= n_x; r_y <= n_y; r_isr <= n_isr; r_osr <= n_osr;
      r_isr_count <= n_isr_count; r_osr_count <= n_osr_count;
      r_z <= n_z; r_to <= n_to; r_acc <= n_acc; r_dly <= n_dly;
      r_exec_valid <= n_exec_valid; r_exec_word <= n_exec_word;
      r_wait_ticks <= n_wait_ticks; r_waiting <= n_waiting;
      r_crc <= n_crc; r_crc_on <= n_crc_on; r_run <= n_run; r_run_last <= n_run_last;
      r_nrzi_tx_level <= n_nrzi_tx_level; r_nrzi_rx_prev <= n_nrzi_rx_prev;
      r_out_val <= n_out_val; r_out_en <= n_out_en; r_prev_pins <= pins;
    end
  end

endmodule

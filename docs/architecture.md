# ProtoEmu architecture (v0.2)

## 1. Block diagram

```
                 ui_in[7:5] ──►┌──────────────┐◄── config / status registers
   RP2350 host   (CS,SCK,MOSI) │  Host SPI    │──► instruction memory writes
                 uo_out[7] ◄───│  target      │◄─► TX / RX FIFOs of each engine
                   (MISO)      └──────────────┘
                                      │
          ┌──────────────── shared instruction memory (32 × 24) ───────────────┐
          │                │                 │                 │                │
     ┌────▼────┐      ┌────▼────┐       ┌────▼────┐       ┌────▼────┐           │
     │ Engine 0│      │ Engine 1│       │ Engine 2│       │ Engine 3│   8 event flags,
     │ PC X Y  │      │   ...   │       │   ...   │       │   ...   │   32-bit TIME counter
     │ ISR OSR │      │         │       │         │       │         │
     │ FIFOs   │      │         │       │         │       │         │
     │ clk div │      │         │       │         │       │         │
     │ CRC NRZI│      │         │       │         │       │         │
     │ stuff   │      │         │       │         │       │         │
     └────┬────┘      └────┬────┘       └────┬────┘       └────┬────┘
          └────────────────┴───────┬─────────┴─────────────────┘
                          ┌────────▼────────┐
                          │ Pin crossbar:   │  per-pin owner, open-drain,
                          │ 2-flop syncs in │  output enable
                          └────────┬────────┘
              P0–P7 = uio[7:0], P8–P12 = ui[4:0]/uo[4:0], P13–P14 = uo[6:5]
```

## 2. Clocking and reset

- One clock domain: `clk` from the RP2350, **40 MHz** (see §8; 50 MHz missed the slow corner), raised only if timing
  closes with margin.
- The host SPI (SCK up to about clk/4) is oversampled in the `clk` domain through
  synchronizers. There is no second clock domain.
- Synchronous active-low reset from `rst_n` on every flop. After reset all engines are
  stopped, all pins are inputs, and instruction memory contents are undefined until
  the host loads a program (the chip loses state when deselected on the demo board).

## 3. Host interface (outline, fixed in M4)

SPI mode 0, MSB first, one transaction per CS_N low period:
`command byte, address byte, data...`. Commands: write register, read register, write
instruction memory (auto-increment), push to an engine's TX FIFO, pop from an engine's RX FIFO,
and read status (FIFO levels, events, PCs). The `sw/` host library wraps these for the
RP2350 (MicroPython) and for simulation (cocotb).

## 4. Per-engine configuration registers (outline)

| Register | Contents |
|---|---|
| `CTRL` | enable, restart, divider restart |
| `CLKDIV` | 16.8 divider |
| `EXECCTRL` | `WRAP_TOP`, `WRAP_BOTTOM`, `JMP_PIN`, `SIDE_COUNT` |
| `SHIFTCTRL` | ISR and OSR shift direction, autopush and autopull with thresholds, FIFO join |
| `PINCTRL` | `IN_BASE`, `OUT_BASE`, `OUT_COUNT`, `SET_BASE`, `SET_COUNT`, `SIDE_BASE` |
| `CODEC` | NRZI enable and convention, `STUFF_LEN`, stuff mode |
| `CRC_POLY`, `CRC_CFG` | polynomial, width, reflect, feed source, seed |
| `TIMEOUT`, `SYNC_LOAD` | wait timeout in ticks; divider phase loaded on `sync` |

Global: pin owner (2 bits × 15 pins), open-drain mask, event flags, host IRQ mask.

## 5. Verification hooks designed in

- The Python reference model is cycle-accurate at the system-clock level, including the
  2-cycle synchronizer latency, so RTL and model can be compared every cycle.
- A debug register exposes each engine's PC, X, Y and flags to the host, so the same
  differential tests can run on silicon through the SPI link.

## 6. Protocol coverage plan

| Protocol | How | Milestone |
|---|---|---|
| UART TX/RX, any baud | **done** (TX + RX on two engines at once, 115200 from 40 MHz) | M4 |
| SPI modes 0–3, controller and target | **done**: modes 0–3 controller (`spi_mode0..3.pe`, 2–3 words) tested against a mode-aware device model; mode 0 **target** (`spi_target_mode0.pe`, 9 words) tested against a controller model | M4 |
| I2C 100/400 kHz, controller and target | **done**: controller (`i2c_controller.pe`, 29 words: repeated START, NACK, clock stretching); **target** (`i2c_target.pe`, 32 words: own address only, writes to RX FIFO, reads from TX FIFO, STOP by timeout; no repeated START); bus monitor (`i2c_monitor.pe`); each tested against an independent model of the other side | M4 |
| JTAG, PS/2, WS2812 (firmware only, no protocol hardware) | **done**: `jtag.pe` (2 words, generic TMS/TDI shifter) reads IDCODE and drives BYPASS on an IEEE 1149.1 TAP model; `ps2_host_rx.pe` (5 words, edge WAITs on the device's clock) decodes a keyboard model incl. parity errors; `ws2812.pe` (4 words) meets the WS2812B datasheet timing windows. SWD, 1-Wire: not yet | M5 |
| USB low speed (1.5 Mbit/s) | **done (packet level)**: `usb_ls_tx.pe` (15 words: NRZI + bit stuffing + D+/D− pair via `out_diff` + SE0/J EOP) and `usb_ls_rx.pe` (13 words: SYNC clock recovery, NRZI decode, hardware destuffing, SE0 detection, length via STATUS); both run at once on the two engines; tested against an independent USB line encoder/decoder, ±0.5 % sender clock tolerance measured. Host-side CRC5/CRC16 helpers; no enumeration stack | M5 |
| CAN (classical) | stuff condition (5 identical bits) + CRC15 + `sync`; external transceiver on split pins | M5 stretch |
| 10BASE-T | dropped (about 4 instructions per bit at 40 MHz is out of reach) | — |

## 7. Area budget (estimates, updated after each synthesis)

Budget: 32 tiles ≈ 32K cells; target at most about 70 % (≈ 22K) to leave room for routing,
clock-tree buffers and timing repair.

| Block | Estimate (cells) | Actual |
|---|---|---|
| Instruction memory, 32 × 24 flops, 4 read ports | ~3 800 | 3 825 (Yosys generic) |
| Engine core × 4 (decode, X/Y, ISR/OSR, divider, delay) | ~2 000 each → 8 000 | **7 925 each** (M3, incl. CRC/NRZI/stuff) |
| FIFOs × 4 (2 × 4 × 32 each) | ~700 each → 2 800 | 305 per FIFO → 610 per engine |
| CRC + NRZI + stuff × 4 | ~300 each → 1 200 | included above (CRC alone ≈ 580) |
| Pin crossbar + syncs | ~800 | — |
| Host SPI + register file | ~1 200 | — |
| **Total** | **~17 800** | — |
| M1 fixed UART (current tape-out placeholder) | | 154 |

Headroom left (~4K cells against the 70 % target) goes first to deeper FIFOs or 64-word
instruction memory if place and route allows. **Fallbacks if it doesn't fit:** 3 engines, or
shallower FIFOs.

### M3 finding (2026-12-01): the engine is 3.4× the estimate

Yosys generic cells for one `pe_engine`: **7 925**. Ablation (cells saved by removing one feature):

| Feature | Cells |
|---|---|
| fractional divider (25-bit accumulator) | 679 |
| pin writes (OUT/MOV/SET/PINDIRS/side-set) | 634 |
| CRC engine | 580 |
| ALU | 475 |
| OSR shift/extract | 372 |
| WAIT timeout counter | 255 |
| ISR shift/merge | 225 |
| MOV invert / bit-reverse | 92 |
| **rest: next-state muxing into ~310 flops, decode, conditions** | **≈ 4 600** |

So 4 engines (≈ 31.7K) plus shared logic (≈ 7K) do not fit in 32 tiles. The engine-count
decision was revisited: **2 engines** (decision 4 in `isa.md` §10).

| Revised budget (2 engines) | Cells |
|---|---|
| 2 × engine | 15 850 |
| 2 × (TX + RX FIFO) | 1 220 |
| Instruction memory 32 × 24, 2 read ports | ~3 300 |
| Events, pin crossbar + syncs, host SPI + registers (estimates) | ~2 500 |
| **Total** | **~22 900 (≈ 72 % of 32K)** |
| **M4 actual, full chip (Yosys generic)** | **24 472 (≈ 76 %)** |

M6 area pass candidates: share one CRC engine between engines, narrow the divider to 12.8,
simplify next-state muxing for ISR/OSR/X/Y, drop rarely useful `MOV` paths.

## 8. Physical design results (first full layout, 2026-12-01)

The first GitHub chip build of the 2-engine design hit GitHub's 6-hour job limit in detailed
routing. The layout was then built locally (`scripts/harden_local.sh`, LibreLane 3.1.0.dev4,
12 threads).

| | GitHub run (density 60 %) | Local run (density 45 %) |
|---|---|---|
| Utilization after floorplan | 39.2 % | 38.7 % |
| Global routing overflow (Metal3 hotspots) | 10 676 | **1 149** |
| Detailed routing | 41 145 → ~19 000 violations after 3 rounds, killed at 6 h | **converged, routing DRC clear** (6 h 23 min) |
| Antenna violations | — | 78 → 0 after diode insertion |
| Cells after optimization | 37 227 (13 000 buffers) | similar |

Static timing at 20 ns (50 MHz):

| Corner | Setup worst slack | Hold worst slack |
|---|---|---|
| typical 1.20 V 25 °C | +6.26 ns | +0.31 ns |
| fast 1.32 V −40 °C | +9.61 ns | +0.12 ns |
| slow 1.08 V 125 °C | **−1.84 ns** (206 paths) | +0.62 ns |

All 206 failing paths start at one engine's `r_exec_valid`, which selects between the
fetched instruction and an EXEC-injected one: its fanout tree of weak buffers alone takes
~8.5 ns before decode starts. **Decision: run at 40 MHz (25 ns)**, about +3 ns of slow-corner
margin on the same netlist, and fewer timing-repair buffers (less routing). Candidates if
more speed or shorter routing time is wanted: register the EXEC select (or drop EXEC),
pipeline instruction fetch, and the M6 area items above.

### 40 MHz layout (2026-12-02): signs off

Local build with `CLOCK_PERIOD = 25`, `PL_TARGET_DENSITY_PCT = 45` (LibreLane 3.1.0.dev4):

| Check | Result |
|---|---|
| Setup worst slack (slow 1.08 V 125 °C) | ≈ +3 ns, 0 violations in all corners |
| Hold | 0 violations in all corners |
| Detailed routing | 0 violations (21 optimization rounds) |
| Magic DRC / LVS / antenna | passed / passed / passed |
| Max slew, max cap | warnings in some nets (non-fatal); to be reduced |
| Global-routing overflow | 1 166 (Metal3 hotspots), same as the 50 MHz layout |
| Cells | 2 747 flops, 19 852 combinational, 7 982 buffers, 4 659 timing-repair buffers |
| Runtime | **950 min** (detailed routing ≈ 14 h on 12 threads) |

The runtime rules out GitHub's 6-hour job limit, so the submission will use Tiny Tapeout's
custom-GDS route (hardened locally), as the competition FAQ allows. Reducing the wire-heavy
logic was evaluated (2026-12-02): EXEC removed (−487 cells, −48 flops, decision 6 in `isa.md`);
FIFO depth 2 (−1 110 cells) and dropping the per-engine CRC (−1 202) were rejected as not worth
the loss; full design now 23 953 Yosys cells / 2 697 flops. Most remaining routing time comes
from the shared flop instruction memory and ~15 000 buffer/delay cells, so overnight builds
are accepted.

### Gate-level simulation (2026-12-02)

All 12 system tests pass on the routed 40 MHz netlist (`runs/wokwi/final/nl/*.nl.v`) with
the IHP SG13CMOS5L cell models. This requires **Icarus Verilog 13**, as Tiny Tapeout's
`gl_test` CI job uses: under Icarus 12 the IHP flip-flop models (which use `$setuphold`/
`$recrem` delayed signals) output X forever, so every test fails at the first read. Isolated
to a one-flip-flop testbench before switching versions. `scripts/gl_test_local.sh` repeats the run.

### Rebuild after EXEC removal (2026-12-02): pad cells in synthesis

The first rebuild with the EXEC-free RTL stopped in global placement after 3 minutes with
`[GRT-0010] Instance _32314_ is not placed`. The instance was `sg13cmos5l_IOPadOut4mA`, an
I/O pad driver: LibreLane 3.1.0.dev4 hands the IHP pad library (`PAD_LIBS`) to Yosys along with
the standard cells, and synthesis used pad cells as output buffers (the synthesized area rose
from 132k to 475k µm², about 24 pads, one per output pin). Global placement ignores pad-class
cells, so the router found them unplaced. The earlier signed-off netlist contains none.
Fix: `"EXTRA_EXCLUDED_CELLS": ["sg13cmos5l_IOPad*"]` in `src/config.json`, which LibreLane turns
into Yosys `-dont_use` patterns. Check after synthesis: `grep -c IOPad` on the netlist must be 0.

### Current layout (2026-12-03): signs off

With the pad cells excluded, the rebuild of the current RTL (EXEC removed, `out_diff`, ISR count
in STATUS) finished in 1104 min with exit 0. Routing DRC, Magic DRC and LVS clean; 0 antenna
violations; worst setup slack +2.18 ns (slow corner), worst hold slack +0.12 ns (fast corner);
35 495 standard cells including 2 697 flip-flops, 40.0 % utilization; 0 pad cells. Global
routing ended with 9 769 overflow (mostly Metal3) but detailed routing converged to 0
violations. Sign-off STA warned of max-slew and max-capacitance violations in all three
corners (not yet analysed). All 22 chip tests pass on the routed netlist with Icarus 13.

**Slew and capacitance warnings, analysed.** Joining the slow-corner `checks.rpt` with the SDF
(cell type and connections per instance): the 104 max-cap violators are mostly `buf_1` (72)
and `a22oi_1` (15) cells with a fanout of only 1–8, driving up to 0.61 pF against a 0.30 pF
limit. The worst slews (up to 6.0 ns against 2.5 ns) are `a22oi_1` outputs driving a single
buffer. Low fanout with high capacitance means long wires, not overloaded nets: LibreLane's
default `DESIGN_REPAIR_MAX_WIRE_LENGTH = 0` disables the resizer's long-wire repeater insertion.
Setting it to 500 µm is the fix being tried in the next build.

### Layout with long-wire repair (2026-12-05): first precheck pass

Rebuilt with `DESIGN_REPAIR_MAX_WIRE_LENGTH = 500` µm. Exit 0; routing DRC, Magic DRC and LVS
clean; 0 antenna violations. Compared with the 2026-12-03 layout:

| | 2026-12-03 | 2026-12-05 |
|---|---|---|
| Max-slew warnings (worst corner) | 272 | 39 |
| Max-cap warnings (worst corner) | 104 | 8 |
| Setup slack, slow corner | +2.18 ns | +4.62 ns |
| Hold slack, fast corner | +0.12 ns | +0.12 ns |
| Standard cells / utilization | 35 495 / 40.0 % | 36 541 / 41.2 % |
| Detailed routing runtime | ~13 h | 2 h 51 min |

Repeaters on long wires cost about 1 000 cells and made routing much easier. All 22 chip tests
pass on the routed netlist. The remaining 39 slew and 8 capacitance warnings are not yet
analysed. (The total wall-clock time, 2 938 min, includes the laptop sleeping during Magic DRC.)

### Final layout (2026-12-08): LibreLane 3.1.0.dev8, submitted

Tiny Tapeout's official flow for this shuttle uses LibreLane 3.1.0.dev8 (the earlier layouts used
dev4), so the same RTL and `config.json` (plus the CAN firmware, which needs no RTL change) were
rebuilt with dev8 and its IHP PDK version (`e73adb40…`). Exit 0 in 688 min; routing DRC, Magic DRC
and LVS clean; 0 antenna violations.

| | 2026-12-05 (dev4) | 2026-12-08 (dev8, submitted) |
|---|---|---|
| Max-slew / max-cap warnings | 39 / 8 | 5 / 3 |
| Worst setup slack | +4.62 ns | +7.05 ns |
| Worst hold slack | +0.12 ns | +0.10 ns |
| Standard cells / utilization | 36 541 / 41.2 % | 37 528 / 42.1 % |
| Flip-flops | 2 697 | 2 697 |

All 27 chip tests pass on the routed netlist, locally and on GitHub. Staged with
`scripts/stage_submission.sh` (`gds/SOURCE.txt` records the build); GitHub run 48252833324: custom
GDS packaging, Tiny Tapeout precheck and gate-level test all pass. Tagged `v1.0`.

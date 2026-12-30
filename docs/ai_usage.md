# AI usage

The competition asks entrants to describe how AI tools were used. This page has a summary,
then a log of every meaningful AI-assisted step with what was generated and how it was checked.

## Summary

**Tools.** Claude (Anthropic), used through the Claude app with access to the project folder,
and Claude Code in a terminal on my laptop.

**What the AI did.** Claude wrote most of the project's content: the Verilog RTL, the
cycle-accurate Python model, the assembler and host library, the example programs, the cocotb
tests and test models, the build scripts and the documentation. It also analysed tool output
when something went wrong (the GitHub build timeout, the slow-corner timing path, the gate-level
X problem, pad cells in synthesis, the slew and capacitance warnings) and proposed the fixes.

**What I did.**
* **Set the direction and made the design decisions.** Chose the competition, the 8×4 tile
  size and the scope. When the area results came in I chose between the options Claude laid
  out: 2 engines instead of 4, a 24-bit instruction set, the "small safe cuts" (removing EXEC
  while keeping FIFO depth and the CRC unit), a simplified I2C target that fits in 32
  instructions, and USB low speed then CAN as the stretch goals, dropping 10 Mbit Ethernet.
* **Built and ran the toolchain.** Set up WSL2, Ubuntu, Docker, Icarus 13 and the Python
  environments, fixed the environment problems along the way (WSL1 to WSL2, Python versions,
  memory limits), and ran the multi-hour LibreLane layout builds and gate-level tests on my
  laptop, since the design is too large for GitHub's 6-hour limit.
* **Ran the project.** Managed the repository and every commit, relayed build and test results
  back for analysis, and reviewed the changes before committing them.

**How the AI's work was checked.** Nothing was accepted on the AI's word. Every part was
tested against something written independently of it:
* the RTL against the reference model, compared every clock cycle on random programs, with
  enforced functional coverage;
* every protocol through the chip's pins against separate protocol models, plus negative
  checks showing those models reject wrong waveforms;
* the tests themselves by planting bugs deliberately (13, all caught; 7 more for the proofs);
* key blocks by formal proof (FIFOs, event flags, pin crossbar, host pop path), each proof
  checked against planted bugs;
* the routed layout by gate-level simulation and LibreLane's sign-off checks (DRC, LVS,
  antenna, timing).

The tests found real mistakes in AI-written code and specifications, listed in
`docs/verification.md` §8, which is why this checking mattered.

## Log

| Date | Tool | What was generated | How it was verified |
|---|---|---|---|
| 2026-11-30 | Claude | M0 scaffold: filled `info.yaml` (8x4 tiles), placeholder counter in `src/project.v`, cocotb tests in `test/test.py`, WSL setup script | cocotb tests run under Icarus (3/3 pass); Yosys synth reports 24 cells, 0 problems; GitHub `gds`/`test` workflows (pending first push) |
| 2026-12-01 | Claude | M1: `pe_sync.v` (2-flop synchronizer), `uart_tx.v` (8N1 transmitter), top with baud select, cocotb tests with an independent mid-bit-sampling UART receiver model | 4/4 tests pass at 9600/115200/921600/1M baud; mutation check: wrong bit order (2 tests fail) and off-by-one divisor (1 test fails) are both caught; Yosys: 154 cells |
| 2026-12-01 | Claude | M2 draft: `docs/isa.md` (24-bit ISA, 10 opcodes) and `docs/architecture.md` (4 engines, pin map, area budget) | Encodings checked to fit the 14-bit operand field; instruction-memory area estimate checked by synthesizing a 64×24 4-read-port flop memory in Yosys (7 738 cells vs 7 600 estimated); pending human review |
| 2026-12-01 | Claude | M2: ISA v0.2 after review (4 engines × 32 words, 24-bit), `sw/pe_asm.py` assembler + disassembler, 4 example programs, `sw/test_asm.py` | 38 pytest tests: 17 hand-computed encodings from `isa.md`, round trip of all examples and 2 000 random instructions through the disassembler, 14 error cases |
| 2026-12-01 | Claude | M2: cycle-level semantics (`isa.md` §11), `model/pe_model.py` reference model (engine, events, TIME, 2-flop sync, pin crossbar), `model/test_model.py` | 39 model tests against independent references: UART encoder/decoder, SPI loopback, I2C bus generator, USB line encoder (stuffing + NRZI), and published CRC check values (CRC-5/USB, CRC-16/USB, CRC-32, CRC-15/CAN, CRC-8/MAXIM). Tests exposed two firmware/spec issues (sync reset value vs idle-high UART; reset edge on edge-waits), fixed in examples and documented |
| 2026-12-01 | Claude | M3: `src/pe_engine.v` (mirrors the model statement by statement), `pe_fifo.v`, `pe_events.v`, harness generator `test/engine/gen_tb.py`, differential test `test/engine/test_engine_diff.py` with functional coverage | RTL vs model compared every cycle on full architectural state: 8 seeds × 300 random programs × 600 cycles (1.44 M cycles), 0 mismatches, all 70+ required coverage points hit. Coverage closure needed stimulus fixes (event indices, stuff lengths, idiomatic snippets, per-trial FIFO traffic). Test strength: 4 planted RTL bugs (CRC shift, sync reload, autopush off-by-one, destuff compare) all caught; one planted JMP-condition bug caught on its first use. Area ablation done in Yosys |
| 2026-12-01 | Claude | M4: `pe_host.v` (SPI target), `pe_core.v` (2 engines, imem, FIFOs, registers, pin crossbar), new top, engine `restart`, assembler `origin`, `sw/pe_host.py` (one generator-based implementation for sync and async hosts), 9 top-level tests, `docs/host_interface.md` | Tests go through the real pins and SPI link against independent protocol models: UART TX + RX on both engines at once (RX sender 2 % slow), 115200 baud with the fractional divider, SPI loopback, open drain, I2C START/STOP events + IRQ pin, restart/debug, lossless RX pop. 4 planted integration bugs all caught (owner mux, lossy pop, swapped pins, open-drain high). Review during writing caught a lossy-pop design flaw in the host interface. Engine diff test re-run after the restart change (300 trials, full coverage). Yosys: 24 472 cells for the full chip |
| 2026-12-01 | Claude | M4: I2C controller firmware (`i2c_controller.pe`, 29 words: START/STOP/repeated START, ACK/NACK, clock stretching), host helpers, EEPROM-like I2C target model with clock stretching, 3 I2C tests | Target model found a real firmware bug (outputs enabled before lines were released → spurious STOP at boot). 100 kHz timing test found a spec inconsistency (an already-true WAIT cost 0 or 1 ticks depending on the divider); rule 11.3 changed in spec, model and RTL together, new model test added; engine diff test re-run (2 × 300 trials, full coverage); 12/12 chip tests pass |
| 2026-12-01 | Claude | Physical design: diagnosed the 6 h GitHub timeout from the job log (detailed routing, Metal3 overflow, placement density 0.6 at 39 % utilization), lowered `PL_TARGET_DENSITY_PCT` to 45, wrote `scripts/harden_local.sh` (local LibreLane build in Docker), read the local run's STA reports and found the slow-corner critical path (EXEC-select fanout); moved the clock to 40 MHz in `config.json`, `info.yaml`, tests and docs | Local layout: global-routing overflow 10 676 → 1 149, routing DRC clear, antennas 0; STA read from LibreLane's per-corner reports; 12/12 chip tests and 80 Python tests re-run at 40 MHz |
| 2026-12-02 | Claude | Read the 40 MHz local build's log: timing, routing, DRC/LVS/antenna, cell mix and stage runtimes; documented in `architecture.md` §8 | Sign-off results taken from LibreLane's own checkers and STA summary in the log |
| 2026-12-02 | Claude | Gate-level debug: reproduced "all outputs X" on the routed netlist, isolated it to the IHP `dfrbpq` model under Icarus 12 with a one-flop testbench, found Icarus 13 in Tiny Tapeout's `gl_test` action, re-ran; added `scripts/gl_test_local.sh` and Icarus 13 to `setup_wsl.sh` | 12/12 system tests pass at gate level on the 40 MHz layout |
| 2026-12-02 | Claude | Area/routing trade-off study (Yosys ablation of EXEC, FIFO depth, FIFO reset, CRC); removed EXEC from spec, model, assembler and RTL after the user chose "small safe cuts" | Engine diff test 3 × 300 trials with full coverage, 12/12 chip tests, 82 Python tests; new model test for the reserved encodings; 23 953 cells / 2 697 flops |
| 2026-12-02 | Claude | SPI modes 1–3 controller programs, SPI mode 0 target program, independent SPI device and controller models in `test/test.py` | 2 new chip tests pass (all four modes, target exchange of 3 bytes each way); negative check: mode-0 program against the mode-1 device model fails as expected; a test-bench artifact (SCK not at idle before the device attached) found and fixed in the test sequencing; full suite 14/14 |
| 2026-12-02 | Claude | I2C target firmware (`i2c_target.pe`, exactly 32 words: shared 9-bit frame routine "returning" via `mov pc, y`, STOP detected by WAIT timeout), assembler `defines=` overrides, expressions and labels as `SET` immediates, host helpers, I2C controller model + 2 chip tests | Write/read/re-idle and foreign-address tests against an independent open-drain controller model. The model's zero-hold-time SDA change exposed a false-START bug (START was judged by SDA instead of SCL); fixed in firmware. 16/16 chip tests, 87 Python tests |
| 2026-12-02 | Claude | USB low speed: `out_diff` coder option and ISR count in STATUS (spec, model, RTL, harness), `usb_ls_tx.pe`, `usb_ls_rx.pe`, host CRC5/CRC16/packet helpers, independent USB line encoder/decoder and 3 chip tests | Host CRCs checked against known values (CRC16 "123456789" = 0xB4C8; SETUP addr 0 ep 0 = 2D 00 10). Engine diff test 3 × 300 with full coverage after the RTL change; 2 new model tests. Tests found: NRZI reference level at SYNC, RX FIFO overflow on max-length packets (fixed by dropping SYNC), off-centre sampling (fixed with SYNC_LOAD; tolerance measured ±0.5 %, ±0.6 % fails). Negative check: RX with destuffing disabled fails. 19/19 chip tests, 92 Python tests |
| 2026-12-02 | Claude | Firmware-only protocols: `ws2812.pe`, `jtag.pe`, `ps2_host_rx.pe`, host helpers; test models: WS2812 waveform checker with datasheet windows, 16-state IEEE 1149.1 TAP (IDCODE, BYPASS), PS/2 keyboard | 3 new chip tests pass first time; negative check: WS2812 with a 20 % slow divider fails the period window. SWD deferred until checked against the ARM spec rather than written from memory. 22/22 chip tests |
| 2026-12-02 | Claude | Diagnosed a failed rebuild (`GRT-0010` in global placement): traced the unplaced instance to an I/O pad cell in the synthesized netlist, confirmed in LibreLane's source that `PAD_LIBS` reach synthesis, added `EXTRA_EXCLUDED_CELLS`; wrote `docs/verification.md` | `grep -c IOPad` on the new synthesized netlist = 0; rebuild passed global placement. Report numbers taken from the logged runs in this table |
| 2026-12-03 | Claude | Analysed 272 max-slew / 104 max-cap warnings by joining the STA `checks.rpt` with the SDF (cell types, connections): weak cells with low fanout driving long wires; enabled `DESIGN_REPAIR_MAX_WIRE_LENGTH` (500 µm) | Rebuild: 39 / 8 warnings, setup slack +2.18 → +4.62 ns, DRC/LVS/antenna clean, 22/22 gate-level tests |
| 2026-12-05 | Claude | MicroPython demo for the demo board (`demo/micropython/`): bit-banged SPI link, link check, UART loopback through the bidirectional pad, I2C scan; `make_programs.py` pre-assembles examples for MicroPython; 2 cocotb tests that run the demo unchanged against the RTL; README and datasheet page rewritten | Demo tests pass against the RTL via cocotb `bridge`/`resume` (24/24 chip tests); demo and host library run on the MicroPython 1.22 Unix port with identical SPI frames to CPython; 2 planted demo bugs caught. SDK calls taken from the TT SDK source; `Board` not run on hardware |
| 2026-12-06 | Claude | Custom GDS submission: read the `ttihp27a` custom_gds, precheck and gl_test actions and tt-support-tools to find the required files (GDS, LEF, unpowered `nl` netlist for CMOS5L); `scripts/stage_submission.sh`; `gds.yaml` with our own gate-level job pinned to the layout's PDK version (TT's gl_test action needs a PDK version the custom route does not record) | GitHub run 47668392523: gds, precheck and gate-level test (24/24) all pass |
| 2026-12-07 | Claude | Formal verification with SymbiYosys (`formal/`): properties for the FIFO, event flags, pin crossbar (whole core) and host RX pop path; `ifdef FORMAL` include hooks in 4 RTL files; `run_all.sh` | All proofs pass (k-induction, PDR); covers/PDR trace show non-vacuity; 7 planted bugs all caught; whole-chip synthesis with and without hooks gives identical netlists. Found: phantom SPI edge if reset is released mid-transaction (documented). Found and fixed 3 mistakes in my own properties; Yosys 0.33 silently ignoring `bind` caught with a false property |
| 2026-12-07 | Claude | CAN 2.0A firmware: `can_tx.pe` (30 words: stuffing, CRC-15 computed on chip and appended, ACK check) and `can_rx.pe` (32 words: hard sync, destuffing, frame length from the DLC via `and x, 120`, CRC checked on chip, ACK, IRQ on CRC error); host helpers; independent CAN node model and 3 chip tests; build scripts moved to LibreLane 3.1.0.dev8 | 27/27 chip tests. Receiver sample point tuned by measurement (sender clock -0.45 % to +0.35 % on 8-byte frames). 4 planted bugs caught; a first mutation that hit the USB configuration instead was found and redone |
| 2026-12-08 | Claude | Final layout with LibreLane 3.1.0.dev8 (the shuttle's official version): `harden_local.sh` and `gl_test_local.sh` on dev8 and its PDK version; read the run summary and metrics; staging commands and the `gds.yaml` PDK version change | Exit 0 in 688 min; setup +7.05 ns, hold +0.10 ns, DRC/LVS/antenna clean, slew/cap warnings 5/3; 27/27 gate-level tests locally |
| 2026-12-09 | Claude | Submission check of the final layout on GitHub; docs updated to the final numbers | Run 48252833324: gds, precheck and gate-level test (27/27) all pass; tagged `v1.0` |

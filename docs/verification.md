# Verification report

How ProtoEmu was verified, what was found, and what is still open. Every number here comes
from a run that can be repeated with the commands in §12.

## 1. Strategy

Five layers. Each one checks the layer above against something written separately from it.

| Layer | Checked against | Where |
|---|---|---|
| ISA specification (`docs/isa.md`, §11 cycle semantics) | Hand-computed encodings and standard protocol references | `sw/test_asm.py`, `model/test_model.py` |
| Cycle-accurate Python model (`model/pe_model.py`) | Independent protocol encoders/decoders and published CRC check values | `model/test_model.py` |
| Engine RTL (`src/pe_engine.v`) | The model, **every clock cycle**, on random programs | `test/engine/test_engine_diff.py` |
| Whole chip RTL (`src/project.v` and below) | Independent protocol models, through the real pins and host SPI link only | `test/test.py` |
| Routed netlist | The same chip tests, with IHP cell models | `scripts/gl_test_local.sh` |
| FIFO, event flags, pin crossbar, host pop path | Formal properties, proved for every reachable state | `formal/` |

The rule throughout: a test's expected values never come from the code under test. Protocol
models in `test/test.py` are written from the protocol specifications and datasheets, not
from the firmware, and no test reads internal chip signals.

## 2. Specification and assembler

* `sw/test_asm.py` (27 tests): 17 encodings computed by hand from `isa.md`, a round trip of
  every example program and 2 000 random instructions through assembler and disassembler,
  and error cases (bad operands, out-of-range fields, unknown labels).
* The reserved encodings left by removing EXEC (OUT destination 7, MOV destination 4) have
  a model test showing they behave as no-ops.

## 3. Reference model

`model/test_model.py` checks the model before anything is compared against it:

* **Protocols:** UART encoder and decoder (with framing-error event), SPI mode 0 loopback,
  an I2C bus generator counted by the monitor program, USB NRZI encoding against a separate
  line encoder, USB NRZI decode plus destuffing, the stuffing condition used by firmware,
  and differential output (`out_diff`).
* **CRC unit:** published check values for CRC-5/USB, CRC-16/USB, CRC-32, CRC-15/CAN and
  CRC-8/MAXIM.
* **Timing rules from §11:** fractional clock divider rate, divider below 1, delay counting,
  constant latency with `wait sync`, latency variation without it, a one-cycle pulse caught
  between ticks, an already-true WAIT costing exactly one tick at any divider, edge WAITs
  needing a real edge, timeouts, events between engines, side-set while stalled.

## 4. Engine RTL vs model (differential test)

`test/engine/test_engine_diff.py` runs `pe_engine.v` and the model side by side and compares
the full architectural state after **every** rising clock edge: PC, X, Y, ISR, OSR and their
bit counts, Z and timeout flags, accumulator, delay counter, CRC register and enable, stuffing
run counter and last bit, NRZI levels, pin output values and enables, WAIT state, FIFO
levels, event flags and IRQ. The first difference fails the trial and prints the
disassembled program, the configuration and the cycle.

**Stimulus per trial:** a random configuration of every engine register field, a random
program (mostly well-formed instructions, idiomatic snippets such as compare-and-branch
loops, plus fully random 24-bit words), random pin activity and random host FIFO traffic.

**Functional coverage:** 69 points must each be hit at least once in a full run or the test
fails. They are: all 10 opcodes completing; WAIT, IN, OUT and PUSH/PULL stalling; all 16 JMP
conditions taken and the 15 conditional ones not taken; all 5 WAIT sources satisfied; WAIT
timeout, sync and completion between ticks; pin input, NRZI input, destuff drop, autopush,
NRZI output, side-set; PUSH/PULL done and stalled; all 4 ALU operations. Coverage is
collected from the model, which runs in lockstep, so it measures what the RTL was actually
compared on.

**Results:**

| When | Run | Mismatches | Coverage |
|---|---|---|---|
| M3, first RTL | 8 seeds × 300 trials × 600 cycles = 1.44 M compared cycles | 0 | 69/69 |
| After the WAIT tick rule fix (11.3) | 2 × 300 trials | 0 | 69/69 |
| After host restart support | 300 trials | 0 | 69/69 |
| After EXEC removal | 3 × 300 trials | 0 | 69/69 |
| After `out_diff` and STATUS ISR count (current RTL) | 3 × 300 trials | 0 | 69/69 |

Reaching full coverage needed stimulus fixes (event indices, stuffing lengths, the idiomatic
snippets, per-trial FIFO traffic); each hole was found by the coverage check, not by luck.

## 5. Formal proofs

Random testing shows the design works on the cases it tried; a formal proof covers every
reachable state. Four blocks were chosen where a short list of properties says everything that
matters, proved with SymbiYosys over the real RTL (`bash formal/run_all.sh`, about 90 s;
details in `formal/README.md`):

| Block | Proved | Method |
|---|---|---|
| RX/TX FIFOs | never over- or under-filled; refused push/pop changes nothing; every word out exactly once, in order, unchanged (a solver-chosen word is tracked from push to pop) | k-induction |
| Event flags | set beats clear; a pulse lasts exactly one cycle; untouched flags hold; IRQs latch until cleared | k-induction |
| Pin crossbar, whole core with both engines | an open-drain pin never drives high; a push-pull pin follows only its owner engine | induction over every state |
| Host RX pop, stated from the host's side of SPI | only a pop command pops; a word is popped only right after the host clocked its first bit (so ending a transaction early loses nothing); an empty FIFO is never popped; the 32 bits the host receives are exactly the popped word | unbounded proof (ABC PDR) |

**Non-vacuity and strength.** Cover statements (or, for the host proof, a PDR trace of two whole
words delivered in a row, 161 cycles) show the properties are not trivially true. Seven planted
bugs, including the original lossy-pop design, each make a proof fail.

**What formal found.** If reset is released in the middle of an SPI transaction with SCK high,
the host interface sees a phantom clock edge and every later bit shifts by one. The demo board
resets the project before using it, so this is documented in `docs/host_interface.md` and
stated as an assumption rather than changed in silicon.

**How the properties are attached.** Each `formal/*_props.vh` is included at the end of its
module under `` `ifdef FORMAL ``. Open-source Yosys does not support SystemVerilog `bind`
(Yosys 0.33 silently dropped it, which a deliberately false property exposed). Synthesis never
defines `FORMAL`: the whole chip synthesized from the original and the hooked sources gives
byte-identical netlists, so the submitted layout is unaffected.

## 6. Is the testing strong enough? (planted bugs)

A test that passes proves little unless it would fail on a wrong design. Bugs were planted
deliberately, one at a time, and the test run on each:

| Planted bug | Caught by |
|---|---|
| UART TX: wrong bit order | 2 tests (M1) |
| UART TX: divisor off by one | 1 test (M1) |
| CRC shift direction | engine differential test |
| `wait sync` reload value | engine differential test |
| Autopush threshold off by one | engine differential test |
| Destuff comparison | engine differential test |
| A JMP condition | engine differential test, on its first use |
| Pin owner multiplexer | chip tests |
| Lossy RX pop in the host interface | chip tests |
| Two pins swapped in the crossbar | chip tests |
| Open-drain pin driving high | chip tests |
| Board demo: SPI link bits sent LSB first | demo test (chip ID reads back 0) |
| Board demo: UART receiver on the wrong pin | demo test (nothing received) |
| CAN TX: stuff bit after 6 identical bits instead of 5 | CAN TX test (the model node's stuffing check) |
| CAN TX: CRC polynomial off by one bit | CAN TX test (the model node's CRC check) |
| CAN RX: CRC polynomial off by one bit | CAN RX test (no ACK) |
| CAN RX: destuffing off | CAN RX test (no ACK) |

All 17 were caught. One lesson from doing this: the first "destuffing off" mutation
passed, because the same configuration text also appears in the USB test and the edit
landed there. A mutation only counts once it is confirmed to have changed what it was
meant to; the corrected mutation fails as it should. Separately, these **negative checks** confirm the protocol models reject
wrong waveforms instead of accepting anything:

* SPI: the mode-0 program checked against the mode-1 device model fails.
* USB: receiving with destuffing turned off fails; a sender 0.6 % off rate fails (±0.5 %
  passes, which is the measured tolerance of `usb_ls_rx.pe`).
* WS2812: a 20 % slow divider fails the datasheet period window.
* PS/2: a frame with a wrong parity bit is rejected by the host-side decoder.

## 7. Chip-level tests (27, at 40 MHz)

All through the pins and the SPI host link, against models written independently from the
firmware.

| Area | Test | Independent model / check |
|---|---|---|
| Basics | reset state; host ID and register access; restart and debug PC; lossless RX pop | ID constant, register read-back |
| UART | TX at 115200 (fractional divider); TX and RX on both engines at once, sender 2 % slow | mid-bit sampling receiver, UART transmitter |
| SPI | controller loopback; controller modes 0–3; target mode 0 (3 bytes each way) | SPI device model per mode, SPI controller model |
| Open drain | pin only pulls low, released line reads high | pull-up line model |
| I2C | monitor: START/STOP events and IRQ pin | bus generator |
| I2C | controller: 400 kHz write then read with repeated START and clock stretching; wrong address is NACKed; 100 kHz SCL period | EEPROM-like target with stretching |
| I2C | target: write and read, foreign address ignored | open-drain controller model |
| USB low speed | TX line coding (SYNC, NRZI, stuffing, EOP); RX decodes an independent encoder; loopback across both engines | USB line encoder/decoder, CRC5/CRC16 with known values |
| WS2812 | 3 LEDs' colours decoded, every bit inside datasheet windows | waveform checker |
| JTAG | IDCODE after reset, BYPASS, IR capture pattern | 16-state IEEE 1149.1 TAP model |
| PS/2 | make/break codes for one key, bad-parity frame rejected | keyboard model at 12.5 kHz |
| CAN 2.0A | TX: 4 frames incl. identifier 0 and all-ones data (long stuffing runs), CRC-15 from the chip, ACK and missing ACK reported; RX: 5 frames, length from the DLC, CRC checked and ACK driven by the chip, corrupted CRC rejected with an IRQ, sender clock ±0.3 % | independent CAN node on a wired-AND bus: own CRC-15, stuffing check, frame decoder and encoder |
| Board demo | `demo/micropython/protoemu_demo.py` run unchanged: link check, UART loopback through a modelled bidirectional pad, I2C scan finds the one target | the demo's own bit-banged SPI, via cocotb `bridge`/`resume`; I2C target model |

## 8. Bugs found by verification

Every one was found by a test, not by inspection, and fixed in spec, model and RTL together
where it applied.

| Found by | Problem | Fix |
|---|---|---|
| Model UART test | Synchronizers reset to 0, but an idle UART line is 1: a false start bit at boot | Firmware waits for idle; documented |
| Model test | Reset produced a spurious edge for edge-WAITs | Documented reset behaviour; firmware adjusted |
| I2C target model | I2C controller enabled outputs before releasing the lines: spurious STOP at boot | Initialisation order in firmware |
| 100 kHz I2C timing test | An already-true WAIT cost 0 or 1 ticks depending on the divider | Spec rule 11.3 changed; model and RTL updated; new model test |
| Writing the host interface | Popping the RX FIFO lost a word if the SPI read was aborted | Peek-then-pop host protocol |
| I2C controller model (zero hold time) | Target firmware judged START by SDA, giving false STARTs | START now judged by SCL |
| USB tests | NRZI reference level at SYNC; RX FIFO overflow on maximum-length packets; off-centre sampling | SYNC-relative NRZI; drop SYNC from the FIFO; `SYNC_LOAD` sample point |
| Physical design | Pad cells used as buffers by synthesis | `EXTRA_EXCLUDED_CELLS` (see `architecture.md` §8) |
| Formal proof of the host pop path | Reset released mid-transaction with SCK high gives a phantom clock edge | Documented host requirement (`host_interface.md`); the demo board resets before use |

Test-bench bugs were also found and fixed (SPI mode-2 clock not idle before the device model
attached; a float conversion in a SYNC_LOAD helper; an EOP check measured from mid-bit; a
period filter at 100 kHz). They are listed so a passing result is not mistaken for proof that
the test bench was right first time.

## 9. Gate-level simulation

The chip tests run on the routed netlist with IHP SG13CMOS5L cell models. This needs Icarus
Verilog 13: under Icarus 12 the IHP flip-flop models output X forever (isolated with a
one-flip-flop testbench).

| Layout | Tests | Result |
|---|---|---|
| 40 MHz, with EXEC (2026-12-02) | 12 | 12/12 pass |
| Current RTL, EXEC removed, USB coder (2026-12-03) | 22 | 22/22 pass |
| Same RTL, long-wire repair (2026-12-05, submission candidate) | 22 | 22/22 pass |
| Submitted netlist, on GitHub Actions (2026-12-07, `gds` workflow) | 24 | 24/24 pass |
| Final layout, LibreLane 3.1.0.dev8 (2026-12-08, local) | 27 | 27/27 pass |
| Final layout, on GitHub Actions (2026-12-09, run 48252833324) | 27 | 27/27 pass |

The final layout was built after all 27 tests existed, so every test, including the two board-demo
tests and the three CAN tests, has been run on the submitted netlist.

## 10. Physical sign-off

**Submitted layout** (built 2026-12-08, current RTL, 40 MHz, LibreLane 3.1.0.dev8, IHP PDK
`e73adb40`, 688 min), from LibreLane's own checkers: routing DRC, Magic DRC and LVS clean;
0 antenna violations; worst setup slack +7.05 ns and worst hold slack +0.10 ns over the three
corners; 37 528 cells including 2 697 flip-flops, 42.1 % utilization; no pad cells. Max-slew and
max-capacitance warnings: 5 and 3 (from 272 and 104 before long-wire repair, 39 and 8 on the
earlier dev4 layout).

**Tiny Tapeout precheck: passed.** The layout is committed in `gds/`, `lef/` and `netlist/`
(`gds/SOURCE.txt` records the build), and `.github/workflows/gds.yaml` packages it with Tiny
Tapeout's custom GDS action (`ttihp27a`), runs the official precheck (including KLayout DRC,
which the local build skips) and runs all 27 chip tests on the netlist with the same PDK
version. Run 48252833324 (2026-12-09): gds, precheck and gate-level test all green; the commit
is tagged `v1.0`. The earlier dev4 layout (2026-12-05) also passed, in run 47668392523.
Details in `architecture.md` §8.

## 11. Limitations and open items

* **No silicon or FPGA testing.** Everything is simulation; there was no FPGA board.
* **The engine is not formally proved.** Engine RTL against the model rests on random
  differential testing with enforced coverage, which can miss a corner the generator never
  reaches; formal proofs cover the FIFOs, event flags, pin crossbar and host pop path (§5).
* **Electrical behaviour is not modelled.** USB tests check logic levels and timing only, not
  drive strength, edge rates or the 1.5 kΩ pull-up; I2C uses an ideal pull-up.
* **External timing** uses LibreLane's generic I/O constraints (5 ns input and output delay).
* **Host SPI clock** is specified as at most clk/10 and tested at that ratio, not beyond.
* **Max slew / max capacitance warnings:** 5 and 3 remain on the submitted layout (from 272
  and 104); they are not individually analysed. Setup slack is +7.05 ns.
* **USB CRC is computed by the host**, not by the chip's CRC unit: the USB firmware has no
  spare tick or memory for it (see `isa.md` §6). The CRC unit itself is verified.
* **CAN:** one transmitter is assumed (arbitration loss is not detected), and the receiver
  synchronizes once per frame, so it tolerates a sender clock error of −0.45 % to +0.35 %
  (measured), not the 1.58 % of controllers that resynchronize on every edge. Both programs
  fill most of the 32-word memory, so a node is either transmitting or receiving at a time.
* **SWD** is not implemented; it waits for a check against the ARM specification.

## 12. Reproducing

```bash
python -m pytest -q model sw                     # model + assembler tests
cd test/engine && TRIALS=300 python -m pytest -q  # engine vs model, coverage enforced
cd test && make -B                                # 27 chip tests (RTL)
bash formal/run_all.sh                            # formal proofs
bash scripts/harden_local.sh                      # layout (local Docker, ~16 h)
bash scripts/gl_test_local.sh                     # chip tests on the routed netlist
```

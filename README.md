![](../../workflows/test/badge.svg) ![](../../workflows/docs/badge.svg)

# ProtoEmu: a programmable protocol emulator ASIC

ProtoEmu is a chip that speaks digital protocols **in software**. Two small programmable pin
engines run firmware loaded at runtime, so the same silicon can be a UART, an SPI controller,
an I2C target, a USB low-speed transceiver, or a protocol nobody had in mind when it was made.

Entry for the Jane Street Protocol Emulator ASIC competition, built on
[Tiny Tapeout](https://tinytapeout.com) (IHP SG13CMOS5L 130 nm, 8×4 tiles, 40 MHz).

| | |
|---|---|
| Engines | 2, each with its own program counter, X/Y registers, 32-bit shift registers and 4-deep TX/RX FIFOs |
| Program memory | 32 × 24-bit instructions, shared, loaded over SPI |
| Pins | 15 GPIOs with per-pin owner select and open-drain mode |
| Protocol helpers in hardware | Configurable CRC (1–32 bits), NRZI encode/decode, bit stuffing/destuffing, differential output |
| Timing | Fractional clock divider per engine, WAIT with timeout, sync-to-edge sampling, global TIME counter |
| Host link | SPI target (mode 0, up to clk/10) for loading, configuring and moving data |
| Layout | Signs off at 40 MHz (LibreLane 3.1.0.dev8): DRC, LVS and antenna clean, setup slack +7.05 ns, hold +0.10 ns; 37 528 cells, 42 % of 8×4 tiles; passes the Tiny Tapeout precheck |

## Protocols

Every protocol below is a firmware program in [`sw/examples/`](sw/examples), and every one is
tested on the whole chip through its pins against an independent model of the protocol.

| Protocol | Programs | Tested |
|---|---|---|
| **UART** | `uart_tx.pe`, `uart_rx.pe` | 115200 baud TX; TX and RX on both engines at once with a 2 % slow sender |
| **SPI** | `spi_mode0.pe` … `spi_mode3.pe`, `spi_target_mode0.pe` | Controller in all four modes, target mode 0 |
| **I2C** | `i2c_controller.pe`, `i2c_target.pe`, `i2c_monitor.pe` | 400 kHz with clock stretching, repeated START, NACK, 100 kHz timing; target read/write; bus monitor with IRQ |
| **USB low speed** | `usb_ls_tx.pe`, `usb_ls_rx.pe` | Packet level at 1.5 Mbit/s: SYNC, NRZI, bit stuffing, EOP, CRC5/CRC16; RX tolerates ±0.5 % rate error |
| **WS2812 LEDs** | `ws2812.pe` (4 instructions) | Every bit inside the datasheet timing windows |
| **JTAG** | `jtag.pe` (2 instructions) | IDCODE and BYPASS against an IEEE 1149.1 TAP model |
| **PS/2 keyboard** | `ps2_host_rx.pe` | Make/break codes; bad-parity frames rejected |
| **CAN 2.0A** | `can_tx.pe` (30 instructions), `can_rx.pe` (32) | 500 kbit/s. TX: bit stuffing and the CRC-15 computed **on chip**, ACK reported. RX: destuffing, frame length from the DLC, CRC checked **on chip**, ACK driven, CRC errors raise an IRQ; sender clock error −0.45 % to +0.35 % |

WS2812, JTAG, PS/2 and CAN were written after the RTL was finished, with no change to the chip:
that is the point of the design.

* **Concurrent protocols:** the two engines run independently, for example UART TX and RX at
  once (tested), or USB transmit on one engine looped into USB receive on the other (tested).
* **Both roles:** SPI and I2C each have controller and target programs, plus an I2C bus monitor
  that reports START/STOP as events and IRQs, useful for debugging a bus without touching it.
* **Protocol work in hardware, not the host:** for USB the chip does NRZI coding, bit stuffing
  and destuffing, SYNC-based clock recovery and end-of-packet detection itself. A CRC unit
  computes any CRC from 1 to 32 bits (CRC5/CRC16, CAN CRC-15, CRC-32) as bits go out or come
  in; the USB examples still leave the CRC to the host, for timing and memory reasons explained
  in `docs/isa.md` §6.

## Example

A UART transmitter is 8 instructions ([`uart_tx.pe`](sw/examples/uart_tx.pe)):

```asm
.program uart_tx
    set pindirs, 1        ; TX is an output
    set pins, 1           ; line idles high
.wrap_target
    pull block            ; wait for a byte from the host
    set x, 7
    set pins, 0 [7]       ; start bit, 8 ticks
bit:
    out pins, 1 [6]       ; data bit
    jmp x--, bit          ;   7 + 1 = 8 ticks per bit
    set pins, 1 [7]       ; stop bit
.wrap
```

Loading and running it from Python (or MicroPython on the demo board):

```python
from pe_asm import assemble
from pe_host import ProtoEmuHost

prog = assemble(open("sw/examples/uart_tx.pe").read())
host = ProtoEmuHost(xfer)            # xfer(bytes) -> bytes: one SPI transaction
host.load(prog.words)
host.configure(0, prog, clkdiv=40e6 / (8 * 115200), out_base=8, set_base=8)
host.start(0)
host.push(0, [0x4A, 0x53])           # sends "JS" on pin P8 at 115200 baud
```

## Documentation

| Document | Contents |
|---|---|
| [`docs/isa.md`](docs/isa.md) | Instruction set: encodings, every instruction, and exact cycle-level semantics (§11) |
| [`docs/host_interface.md`](docs/host_interface.md) | SPI command set, registers, FIFOs, IRQ |
| [`docs/architecture.md`](docs/architecture.md) | Block diagram, area budget, design decisions, physical design results |
| [`docs/verification.md`](docs/verification.md) | How the chip was verified, bugs found, coverage, open items |
| [`docs/info.md`](docs/info.md) | Tiny Tapeout datasheet page: pinout and how to use |
| [`demo/micropython/`](demo/micropython) | Demo for the Tiny Tapeout demo board: link check, UART loopback, I2C scan |
| [`docs/ai_usage.md`](docs/ai_usage.md) | How AI tools were used, step by step, and how each step was checked |

## Verification at a glance

* **Reference model:** a cycle-accurate Python model of the engine, itself checked against
  independent protocol encoders and published CRC check values.
* **RTL vs model:** the engine RTL and the model compared on full state **every clock cycle**
  on random programs: 1.44 M cycles, 0 mismatches, 69 coverage points all hit. 17 deliberately
  planted bugs were all caught.
* **Formal proofs:** SymbiYosys proves the FIFOs, event flags, open-drain pin safety and the
  host's lossless RX pop for every reachable state (`formal/`, 90 seconds to run).
* **Chip tests:** 27 cocotb tests through the real pins and SPI link only, two of which run
  the MicroPython board demo unchanged against the RTL.
* **Gate level:** all 22 pass on the routed netlist with IHP cell models.

Details, including every bug the tests found, are in [`docs/verification.md`](docs/verification.md).

## Repository layout

```
src/           Verilog RTL (top: tt_um_melvi_n_10_protoemu in project.v) and LibreLane config
model/         Cycle-accurate Python reference model and its tests
formal/        SymbiYosys proofs (properties included into the RTL under `ifdef FORMAL`)
sw/            Assembler (pe_asm.py), host library (pe_host.py), example programs
test/          Chip-level cocotb tests; test/engine/ has the RTL-vs-model differential test
demo/          MicroPython demo for the Tiny Tapeout demo board
scripts/       WSL setup, local layout build, gate-level test
docs/          Specifications and reports
```

## Running it yourself

On Linux or WSL2:

```bash
bash scripts/setup_wsl.sh                       # one time: Icarus 13, Python venv, cocotb
source ~/venvs/tt/bin/activate

python -m pytest -q model sw                    # model + assembler tests
(cd test/engine && TRIALS=300 python -m pytest -q)   # engine RTL vs model, coverage enforced
(cd test && make -B)                            # 27 chip tests
bash formal/run_all.sh                          # formal proofs (SymbiYosys, Z3)
python sw/pe_asm.py sw/examples/uart_tx.pe      # assemble a program to hex
```

The layout takes about 18 hours, longer than GitHub Actions allows, so it is built locally
in Docker (`bash scripts/harden_local.sh`, then `bash scripts/gl_test_local.sh` for the
gate-level tests) and submitted through Tiny Tapeout's custom GDS route:
`bash scripts/stage_submission.sh` copies the signed-off GDS, LEF and netlist into the repo,
and the `gds` workflow packages them, runs the **Tiny Tapeout precheck** and runs all 27 tests
on the netlist. All three pass (run 48252833324, tag `v1.0`).

## License

Apache-2.0. Built with the [Tiny Tapeout](https://tinytapeout.com) template and the
open-source LibreLane, Yosys, OpenROAD, Magic, Netgen, Icarus Verilog and cocotb tools.

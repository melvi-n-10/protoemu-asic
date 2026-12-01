## How it works

ProtoEmu is a firmware-programmable protocol emulator. Two small engines run programs
from a shared 32-instruction memory, using an instruction set built for reading and
writing pins with cycle-exact timing, so protocols such as UART, SPI and I2C are
implemented in software instead of fixed logic, and new protocols can be added after
fabrication. Beyond an RP2040-PIO-style core, each engine has edge and pin-pattern waits
with timeouts, clock-recovery `sync`, a small ALU, a programmable CRC unit, NRZI coding and
bit-stuffing support (for USB and CAN).

The host (the demo board's RP2350) loads programs and moves data over an SPI link.
Full documentation: `docs/isa.md`, `docs/host_interface.md`, `docs/architecture.md`.

| Pins | Function |
|---|---|
| `uio[7:0]` | protocol pins P0–P7, bidirectional, push-pull or open-drain |
| `ui[4:0]` / `uo[4:0]` | protocol pins P8–P12 (separate input and output) |
| `uo[5]`, `uo[6]` | protocol outputs P13, P14 (or host IRQ on `uo[6]`) |
| `ui[7:5]`, `uo[7]` | host SPI: CS_N, SCK, MOSI, MISO (mode 0, ≤ clk/10) |

## How to test

Clock at 40 MHz. From the RP2350, use `sw/pe_host.py` over SPI: read the ID register
(`0x50454D32`), load `sw/examples/uart_tx.pe`, configure engine 0 with
`clkdiv = 40e6 / (8 * 115200)`, `out_base = set_base = 8`, start it and push bytes. They
appear on `uo[0]` at 115200 baud.

## External hardware

A USB-UART adapter for the UART examples; pull-up resistors (e.g. 4.7 kΩ) on `uio[0]`
and `uio[1]` for I2C. Any 3.3 V SPI, I2C or UART device can be connected to the protocol pins.

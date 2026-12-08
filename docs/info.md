## How it works

ProtoEmu is a protocol emulator you program in software. Instead of fixed UART, SPI or I2C
blocks, it has two small **pin engines** that run firmware from a shared 32-instruction
memory. The instruction set is built for driving and sampling pins with cycle-exact timing,
so each protocol is a short program, and protocols can be added after fabrication by
loading a new one.

Each engine has:

* a program counter, X and Y registers, and 32-bit input and output shift registers;
* 4-word TX and RX FIFOs to the host;
* a fractional clock divider (16.8 fixed point), so baud rates need not divide 40 MHz evenly;
* WAIT on a pin level, edge, pin pattern or event, with an optional timeout and a `sync`
  option that re-aligns the sampling point to the edge (clock recovery);
* side-set pins that change together with any instruction, and a small ALU;
* protocol helpers in hardware: a CRC unit (any width 1–32, any polynomial), NRZI encoding
  and decoding, bit stuffing and destuffing, and a differential output mode.

The engines share 15 protocol pins (P0–P14). Each pin can be owned by either engine and set
to push-pull or open-drain. 8 events let the engines signal each other and raise an IRQ.

A host (the demo board's RP2350, or anything with SPI) loads programs, configures the
engines and moves data over an SPI link. `sw/pe_host.py` implements the link for Python and
MicroPython, and `sw/pe_asm.py` assembles programs.

Full documentation in the project repository: `docs/isa.md` (instruction set),
`docs/host_interface.md` (SPI commands and registers), `docs/architecture.md`,
`docs/verification.md`.

### Pins

| Pin | Name | Function |
|---|---|---|
| `uio[7:0]` | P0–P7 | Protocol pins, bidirectional, push-pull or open-drain. Use these for bidirectional protocols (I2C, PS/2) |
| `ui[4:0]` | P8–P12 in | Protocol pins P8–P12, input side |
| `uo[4:0]` | P8–P12 out | Protocol pins P8–P12, output side (always driven) |
| `uo[5]` | P13 | Protocol output |
| `uo[6]` | P14 or IRQ | Protocol output P14, or the host IRQ line when global `CFG` bit 0 is set |
| `ui[5]` | HOST_MOSI | Host SPI data in |
| `ui[6]` | HOST_SCK | Host SPI clock (mode 0, at most clk/10 = 4 MHz) |
| `ui[7]` | HOST_CS_N | Host SPI chip select, active low |
| `uo[7]` | HOST_MISO | Host SPI data out |

P13 and P14 are output-only and read as 0. All inputs pass through 2-flop synchronizers.

### Example programs and the pins they were tested on

Pins are set by configuration, so any program can use other pins. These are the
assignments used in the project's tests:

| Protocol | Program | Pins |
|---|---|---|
| UART TX / RX | `uart_tx.pe`, `uart_rx.pe` | TX = P8 (`uo[0]`), RX = P9 (`ui[1]`) |
| SPI controller, modes 0–3 | `spi_mode0.pe` … `spi_mode3.pe` | SCK = P10 (`uo[2]`), MOSI = P11 (`uo[3]`), MISO = P12 (`ui[4]`) |
| SPI target, mode 0 | `spi_target_mode0.pe` | MOSI = P8 (`ui[0]`), SCK = P9 (`ui[1]`), CS_N = P10 (`ui[2]`), MISO = P11 (`uo[3]`) |
| I2C controller | `i2c_controller.pe` | SDA = P0 (`uio[0]`), SCL = P1 (`uio[1]`), both open-drain |
| I2C target | `i2c_target.pe` | SDA = P0 (`uio[0]`, open-drain), SCL = P1 (`uio[1]`, input) |
| I2C bus monitor | `i2c_monitor.pe` | SDA = P0, SCL = P1, inputs only; START/STOP as events and IRQ |
| USB low speed TX | `usb_ls_tx.pe` | D+ = P8 (`uo[0]`), D− = P9 (`uo[1]`) |
| USB low speed RX | `usb_ls_rx.pe` | D+ = P10 (`ui[2]`), D− = P11 (`ui[3]`) |
| WS2812 LEDs | `ws2812.pe` | DIN = P8 (`uo[0]`) |
| JTAG controller | `jtag.pe` | TDI = P8 (`uo[0]`), TMS = P9 (`uo[1]`), TCK = P10 (`uo[2]`), TDO = P12 (`ui[4]`) |
| PS/2 host receive | `ps2_host_rx.pe` | DATA = P0 (`uio[0]`), CLK = P1 (`uio[1]`) |
| CAN 2.0A transmit / receive | `can_tx.pe`, `can_rx.pe` | TXD = P0 (`uio[0]`, open-drain), RXD = P1 (`uio[1]`), to a CAN transceiver |

For a real USB connection, put D+ and D− on two of the bidirectional pins P0–P7 so one pair
of wires can both send and receive.

## How to test

Run the project clock at **40 MHz**. From the RP2350 (MicroPython), set up `machine.SPI` in
mode 0 at up to 4 MHz on the host pins and give `sw/pe_host.py` a function that performs one
chip-select-low transaction:

```python
from pe_asm import assemble
from pe_host import ProtoEmuHost

host = ProtoEmuHost(xfer)                       # xfer(bytes) -> bytes
assert host.read_id() == ProtoEmuHost.ID        # 0x50454D32, "PEM2"
tx = assemble(open("uart_tx.pe").read())
host.load(tx.words, tx.origin)
host.configure(0, tx, clkdiv=40e6 / (8 * 115200), out_base=8, set_base=8)
host.start(0, tx.origin)
host.push(0, list(b"Hi!"))                      # appears on uo[0] at 115200 baud
```

Connect `uo[0]` to the RX pin of a USB-UART adapter (3.3 V) to see the text.

A ready-made demo needing no extra hardware is in `demo/micropython/` in the repository:
it checks the link, sends UART out of `uio[0]` and back in through the same pad, and scans
the I2C bus on `uio[0]`/`uio[1]`. The other
examples follow the same pattern; the comment at the top of each `.pe` file gives its
configuration, and `test/test.py` shows a working setup for every protocol.

Reading the ID register is a quick check that the clock and SPI link work. The TX FIFO holds
4 words: check `host.status()` before pushing more. If the board deselects and reselects the
project, the chip is reset and the program must be loaded again.

## External hardware

* A 3.3 V USB-UART adapter for the UART examples.
* Pull-up resistors (for example 4.7 kΩ to 3.3 V) on `uio[0]` and `uio[1]` for I2C and PS/2.
* Optional: WS2812 LEDs, any 3.3 V SPI or I2C device, a JTAG target, a PS/2 keyboard
  (needs 5 V to 3.3 V level shifting), a 3.3 V CAN transceiver (TXD to `uio[0]`, RXD to
  `uio[1]`) for CAN.

# ProtoEmu demo for the Tiny Tapeout demo board

Runs on the demo board's RP2350 with the Tiny Tapeout MicroPython SDK (the firmware the
board ships with). Needs no extra hardware.

| Step | What it does | Pins |
|---|---|---|
| Link check | Reads the chip ID (`0x50454D32`) and checks a register write and read-back over the SPI host link | `ui[7:5]`, `uo[7]` |
| UART loopback | Engine 0 transmits "Hello from ProtoEmu!" at 115200 baud on P0; engine 1 receives it on the same pad | `uio[0]` |
| I2C scan | Engine 0 scans addresses 0x08–0x77 at 100 kHz, using the RP2350's internal pull-ups | `uio[0]` = SDA, `uio[1]` = SCL |

Connect any 3.3 V I2C device to `uio[0]`/`uio[1]` (plus GND and 3.3 V) and the scan finds it.
For longer wires or several devices, add 4.7 kΩ pull-ups to 3.3 V.

## Files

| File | |
|---|---|
| `protoemu_demo.py` | The demo: board setup, bit-banged SPI link, the three steps |
| `pe_programs.py` | The example programs from `sw/examples/`, already assembled (generated) |
| `../../sw/pe_host.py` | Host library: SPI command frames, register packing, protocol helpers |
| `make_programs.py` | Regenerates `pe_programs.py` on a PC after changing an example |

The assembler (`sw/pe_asm.py`) needs CPython, so programs are assembled on a PC and the board
receives machine words.

## Running

Copy the three files to the board, for example with `mpremote` (or Thonny's file panel):

```bash
mpremote cp sw/pe_host.py demo/micropython/pe_programs.py demo/micropython/protoemu_demo.py :
mpremote exec "import protoemu_demo; protoemu_demo.main()"
```

Expected output:

```
chip ID 0x50454D32 (ProtoEmu), register read-back ok
UART 115200 loopback on uio[0]: b'Hello from ProtoEmu!' ok
I2C scan on uio[0]/uio[1]: no devices
```

`Board()` selects the project on the shuttle, puts the SDK in `ASIC_RP_CONTROL` mode, sets
the RP2350's `uio` pins to inputs, starts the 40 MHz project clock and resets the chip.

## Using it for your own protocol

```python
import protoemu_demo as d
from pe_programs import PROGRAMS

b = d.Board()
h = b.host
p = PROGRAMS["ws2812"]                 # any program in pe_programs.py
h.load(p.words, p.origin)
h.configure(0, p, clkdiv=40e6 / 8e6, side_base=8, out_shift_right=False,
            autopull=True, pull_thresh=24)
h.start(0, p.origin)
```

Settings for every example are in the comment at the top of its `.pe` file, and
`test/test.py` has a working configuration for each.

The link is bit-banged in MicroPython, much slower than hardware SPI, so protocols that need a
continuous data stream longer than the 4-word FIFO, such as long WS2812 strips, will see gaps.

## How this demo was checked

The chip does not exist yet, so the demo has not run on hardware. It was checked three ways:

* **Against the chip RTL:** `test_demo_script_link_and_uart_loopback` and
  `test_demo_script_i2c_scan` in `test/test.py` run `protoemu_demo.py` unchanged, including
  its bit-banged `SpiLink`, against the Verilog. cocotb's `bridge`/`resume` run the blocking
  demo code in a thread, and each pin access advances the simulation by 10 clocks. The
  bidirectional pad is modelled for the loopback; the I2C test uses the EEPROM-like target
  model at address 0x50 and checks the scan of 0x4E–0x52 finds only it.
* **Under MicroPython:** the demo, `pe_host.py` and `pe_programs.py` run on the MicroPython
  1.22 Unix port against a stand-in chip, and the SPI frames `pe_host.py` builds are the same as
  under CPython.
* **Planted bugs:** sending the link's bits LSB first, or pointing the UART receiver at the
  wrong pin, both make the RTL tests fail.

Not checked: the `Board` class itself (project selection, clock, pin modes), which needs the
real SDK and board. It uses only documented SDK calls.

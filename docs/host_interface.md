# ProtoEmu host interface

The host (the RP2350 on the Tiny Tapeout demo board, or anything with SPI) loads programs,
configures engines and moves data through a 4-wire SPI link. `sw/pe_host.py` implements
everything on this page for Python and MicroPython.

## Electrical

| Signal | Pin | Notes |
|---|---|---|
| CS_N | `ui[7]` | active low; one transaction per low period |
| SCK | `ui[6]` | mode 0 (idle low, sample on rising edge), **≤ clk/10** (4 MHz at 40 MHz) |
| MOSI | `ui[5]` | MSB first |
| MISO | `uo[7]` | changes about 3–4 clocks after SCK falls |
| IRQ (optional) | `uo[6]` | `|(IRQ & IRQ_MASK)` when global `CFG` bit 0 is set (replaces P14) |

All three inputs pass through 2-flop synchronizers and are oversampled in the `clk`
domain, hence the clk/10 limit.

**Keep CS_N high while the chip is in reset.** If reset is released in the middle of a
transaction with SCK high, the SCK edge detector (reset to "low") sees a phantom rising edge
and the rest of that transaction is shifted by one bit; the next transaction is fine. Found by
the formal proof `formal/host_pop.sby`. The demo board resets the project before talking to it.

## Commands

The first byte is `{op[7:4], eng[3:0]}`. `eng` is the engine number (0, 1) or 15 for the
global registers. Multi-byte values are MSB first.

| Op | Frame (host → chip) | Chip → host |
|---|---|---|
| `0x1e` write register | `cmd, addr, d3, d2, d1, d0` | — |
| `0x2e` read register | `cmd, addr, dummy, x, x, x, x` | `d3 d2 d1 d0` in the last 4 bytes |
| `0x30` write instruction memory | `cmd, start, w2, w1, w0, w2, w1, w0, …` | — (address auto-increments) |
| `0x4e` push TX FIFO | `cmd, d3, d2, d1, d0, …` | — (a push to a full FIFO is dropped) |
| `0x5e` pop RX FIFO | `cmd, dummy, x × 4n` | `n` words, 4 bytes each; 0 if empty |
| `0x60` status | `cmd, dummy, x, x, x, x` | status word |

A popped word is only removed from the FIFO once the host clocks its first bit, so a
transaction can end after any whole word without losing the next one.

**Status word:** `[31:24]` IRQ, `[23:16]` event flags, `[15:12]` E1 RX level,
`[11:8]` E1 TX level, `[7:4]` E0 RX level, `[3:0]` E0 TX level.

## Engine registers (`eng` = 0 or 1)

| Addr | Name | Fields |
|---|---|---|
| 0 | `CTRL` | `[0]` enable, `[1]` restart (write 1: PC ← start_pc, clears delay/divider/WAIT state), `[12:8]` start_pc |
| 1 | `CLKDIV` | `[23:0]` divider, 16.8 fixed point (1.0 = `0x100`) |
| 2 | `EXECCTRL` | `[4:0]` wrap_bottom, `[12:8]` wrap_top, `[19:16]` jmp_pin, `[21:20]` side_count |
| 3 | `SHIFTCTRL` | `[0]` in_shift_right, `[1]` out_shift_right, `[2]` autopush, `[3]` autopull, `[13:8]` push_thresh (1–32), `[21:16]` pull_thresh (1–32) |
| 4 | `PINCTRL` | `[3:0]` in_base, `[7:4]` out_base, `[12:8]` out_count (0–16), `[19:16]` set_base, `[23:20]` set_count (0–8), `[27:24]` side_base |
| 5 | `CODEC` | `[0]` nrzi_tx, `[1]` nrzi_rx, `[2]` nrzi_toggle_on_one, `[3]` out_diff, `[7:4]` stuff_len, `[8]` stuff_same, `[9]` stuff_path_rx, `[10]` destuff, `[16]` crc_reflect, `[17]` crc_feed_out, `[18]` crc_feed_in, `[29:24]` crc_width (1–32) |
| 6 | `CRC_POLY` | polynomial (reflected form when crc_reflect = 1) |
| 7 | `CRC_SEED` | value loaded by `crc reset` |
| 8 | `TIMEOUT` | `[15:0]` WAIT timeout in ticks, 0 = never |
| 9 | `SYNC_LOAD` | `[23:0]` divider phase loaded by `WAIT … sync` |
| 10 | `DEBUG` (read-only) | `[4:0]` PC, `[10:8]` TX level, `[14:12]` RX level |

Reset values: disabled, CLKDIV 1.0, wrap 0–31, both shifts right, thresholds 32,
out_count = set_count = 1, CRC width 16, everything else 0.

## Global registers (`eng` = 15)

| Addr | Name | Fields |
|---|---|---|
| 0 | `PIN_OWNER` | bit p = 1: engine 1 drives pin Pp, else engine 0 |
| 1 | `OPEN_DRAIN` | bit p = 1: Pp only drives low (output enable = engine's pindir AND NOT value) |
| 2 | `EVENTS` | read: flags. Write: `[7:0]` set, `[15:8]` clear |
| 3 | `IRQ` | read: latched IRQ bits. Write 1s to clear |
| 4 | `IRQ_MASK` | `[7:0]` events that drive the IRQ line |
| 5 | `ID` | `0x50454D32` ("PEM2") |
| 6 | `TIME` | free-running cycle counter |
| 7 | `CFG` | `[0]` drive IRQ on `uo[6]` instead of P14 |

## Typical sequence

```python
from pe_asm import assemble
from pe_host import ProtoEmuHost

host = ProtoEmuHost(xfer)                      # xfer = one CS-low SPI transaction
assert host.read_id() == ProtoEmuHost.ID
tx = assemble(open("sw/examples/uart_tx.pe").read())
host.load(tx.words, tx.origin)
host.configure(0, tx, clkdiv=40e6 / (8 * 115200), out_base=8, set_base=8)
host.start(0, tx.origin)
host.push(0, list(b"Hi!"))                     # appears on uo[0] at 115200 baud
# TX FIFO holds 4 words: check host.status()["tx"][0] before pushing more
```

Since the chip loses its state when deselected on the demo board, the host reloads the
program after every select.

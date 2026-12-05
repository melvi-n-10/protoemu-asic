# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""ProtoEmu on the Tiny Tapeout demo board (RP2350, MicroPython with the TT SDK).

Copy pe_host.py (from sw/), pe_programs.py and this file to the board, then:

    import protoemu_demo
    protoemu_demo.main()

The demos need no extra hardware:
  1. link:  read the chip ID and check a register write/read-back over the SPI link
  2. UART:  engine 0 transmits on P0 (uio[0]) and engine 1 receives on the same pad, so the
            text goes out through the pin and back in
  3. I2C:   engine 0 scans the bus on P0 = SDA, P1 = SCL (uio[0], uio[1]) using the RP2350's
            internal pull-ups; connect any 3.3 V I2C device there and it is found

Everything except the Board class is plain Python with no board dependency, so the same
functions run against the chip RTL in simulation (test/test.py, test_demo_*).
"""

from pe_host import ProtoEmuHost, R_CLKDIV, I2C_START, I2C_STOP, i2c_write_byte, i2c_result
from pe_programs import PROGRAMS

PROJECT = "tt_um_melvi_n_10_protoemu"
CLK_HZ = 40_000_000

UART_TX = dict(out_base=0, set_base=0)            # TX on P0 = uio[0]
UART_RX = dict(in_base=0, jmp_pin=0)              # RX on the same pad: it reads what it drives
I2C_PINS = dict(out_base=0, out_count=1, set_base=1, set_count=1, in_base=0,
                out_shift_right=False, in_shift_right=False)   # SDA = P0, SCL = P1
I2C_OPEN_DRAIN = 0b11                             # P0 and P1 only pull low

MAX_POLLS = 2000      # status polls before giving up (each poll is one SPI transaction)


class SpiLink:
    """Bit-banged SPI mode 0, MSB first, one chip-select-low frame per xfer().

    Pins are callables: pin() reads, pin(v) writes (machine.Pin works as is). MISO is read
    while SCK is low, just before the rising edge, as the chip expects. MicroPython toggles
    pins far slower than the chip's limit of clk/10 (4 MHz at 40 MHz), so no delays are needed.
    """

    def __init__(self, cs_n, sck, mosi, miso):
        self.cs_n, self.sck, self.mosi, self.miso = cs_n, sck, mosi, miso
        cs_n(1)
        sck(0)
        mosi(0)

    def xfer(self, data):
        cs_n, sck, mosi, miso = self.cs_n, self.sck, self.mosi, self.miso
        out = bytearray(len(data))
        cs_n(0)
        for n in range(len(data)):
            b = data[n]
            v = 0
            for i in range(7, -1, -1):
                mosi((b >> i) & 1)
                v = (v << 1) | miso()
                sck(1)
                sck(0)
            out[n] = v
        cs_n(1)
        return bytes(out)


class Board:
    """Selects ProtoEmu on the demo board, clocks it at 40 MHz and opens the SPI link."""

    def __init__(self, clock_hz=CLK_HZ):
        import time
        from ttboard.demoboard import DemoBoard
        from ttboard.mode import RPMode

        tt = DemoBoard.get()
        tt.mode = RPMode.ASIC_RP_CONTROL        # RP2350 drives ui_in, watches uo_out
        getattr(tt.shuttle, PROJECT).enable()
        tt.uio_oe_pico.value = 0                # the chip drives uio[7:0]; RP2350 only listens
        tt.ui_in.value = 0x80                   # HOST_CS_N high, SCK and MOSI low, P8-P12 low
        tt.clock_project_PWM(clock_hz)
        tt.reset_project(True)
        time.sleep_ms(10)
        tt.reset_project(False)
        p = tt.pins
        self.tt = tt
        self.link = SpiLink(p.ui_in7.raw_pin, p.ui_in6.raw_pin, p.ui_in5.raw_pin, p.uo_out7.raw_pin)
        self.host = ProtoEmuHost(self.link.xfer)

    def pull_ups(self, mask):
        """RP2350 internal pull-ups on the uio pins in `mask` (about 50 kOhm, enough for 100 kHz
        I2C on short wires); the others go back to the SDK's default pull-down."""
        from machine import Pin
        for i in range(8):
            getattr(self.tt.pins, "uio%d" % i).pull = Pin.PULL_UP if mask >> i & 1 else Pin.PULL_DOWN


# ---- demos (no board dependency) ------------------------------------------------------
def check_link(host):
    """Chip ID and a register write/read-back. Returns (id, read_back_ok)."""
    ident = host.read_id()
    host.write_reg(0, R_CLKDIV, 0x123456)
    ok = host.read_reg(0, R_CLKDIV) == 0x123456
    host.write_reg(0, R_CLKDIV, 0x100)
    return ident, ok


def uart_loopback(host, text=b"Hello from ProtoEmu!", baud=115200):
    """Send `text` out of P0 with engine 0 and receive it on the same pad with engine 1."""
    tx, rx = PROGRAMS["uart_tx"], PROGRAMS["uart_rx"]
    host.stop(0)
    host.stop(1)
    host.load(tx.words, tx.origin)
    host.load(rx.words, rx.origin)
    div = CLK_HZ / (8 * baud)
    host.configure(0, tx, clkdiv=div, **UART_TX)
    host.configure(1, rx, clkdiv=div, **UART_RX)
    host.set_pins(owner_e1=0, open_drain=0)
    host.start(0, tx.origin)                    # TX first: it drives the line idle-high
    host.status()                               # (one transaction: lets the line settle)
    host.start(1, rx.origin)
    got = bytearray()
    for i in range(0, len(text), 4):            # 4 at a time: the FIFOs hold 4 words
        chunk = text[i:i + 4]
        host.push(0, list(chunk))
        for _ in range(MAX_POLLS):
            n = host.status()["rx"][1]
            if n:
                got += bytes(w >> 24 for w in host.pop(1, n))
            if len(got) >= i + len(chunk):
                break
        else:
            break                               # nothing more arrives: report what came back
    host.stop(0)
    host.stop(1)
    return bytes(got)


def i2c_setup(host, f_scl=100_000):
    p = PROGRAMS["i2c_controller"]
    host.stop(0)
    host.stop(1)
    host.load(p.words, p.origin)
    host.configure(0, p, clkdiv=CLK_HZ / (16 * f_scl), **I2C_PINS)
    host.set_pins(owner_e1=0, open_drain=I2C_OPEN_DRAIN)
    host.start(0, p.origin)


def i2c_transfer(host, words):
    """Feed I2C command words (pe_host i2c_* helpers) through the TX FIFO.
    Returns [(byte, acked)] for each byte, or None if the bus is stuck (no pull-ups?)."""
    n_bytes = sum(1 for w in words if w >> 30 == 0)
    todo, results = list(words), []
    for _ in range(MAX_POLLS):
        st = host.status()
        if st["rx"][0]:
            results += host.pop(0, st["rx"][0])
        if todo and st["tx"][0] < 4:
            k = min(4 - st["tx"][0], len(todo))
            host.push(0, todo[:k])
            todo = todo[k:]
        if not todo and len(results) == n_bytes and st["tx"][0] == 0:
            return [i2c_result(r) for r in results]
    return None


def i2c_scan(host, first=0x08, last=0x77, f_scl=100_000):
    """Addresses that ACK a write. Raises RuntimeError if SCL or SDA is held low."""
    i2c_setup(host, f_scl)
    found = []
    for addr in range(first, last + 1):
        r = i2c_transfer(host, [I2C_START, i2c_write_byte(addr << 1), I2C_STOP])
        if r is None:
            raise RuntimeError("I2C bus stuck: check pull-ups on uio[0] (SDA) and uio[1] (SCL)")
        if r[0][1]:
            found.append(addr)
    host.stop(0)
    return found


def main():
    b = Board()
    h = b.host
    ident, ok = check_link(h)
    print("chip ID 0x%08X (%s), register read-back %s"
          % (ident, "ProtoEmu" if ident == ProtoEmuHost.ID else "unexpected", "ok" if ok else "FAILED"))
    if ident != ProtoEmuHost.ID:
        return
    msg = b"Hello from ProtoEmu!"
    got = uart_loopback(h, msg)
    print("UART 115200 loopback on uio[0]:", got, "ok" if got == msg else "MISMATCH")
    b.pull_ups(0b11)
    try:
        found = i2c_scan(h)
        print("I2C scan on uio[0]/uio[1]:", ["0x%02X" % a for a in found] or "no devices")
    finally:
        b.pull_ups(0)


if __name__ == "__main__":
    main()

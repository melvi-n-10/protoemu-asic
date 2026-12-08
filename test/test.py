# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
#
# M4 system tests for the full chip, driven only through its pins: the host SPI
# link (ui[7:5], uo[7]), protocol pins and the IRQ line. Programs come from
# sw/examples and are loaded over SPI exactly as the RP2350 will load them.
# The same tests run as the gate-level test (GATES=yes) on the routed netlist.
#
# Each protocol is checked against an independent model in this file
# (UART encoder/decoder, SPI loopback, I2C bus generator), not against the RTL.

import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "sw"))

from pe_asm import assemble  # noqa: E402
from pe_host import GLOBAL, G_CFG, G_EVENTS, G_IRQ, G_IRQ_MASK, R_CLKDIV, R_PINS, R_DBG  # noqa: E402
from pe_host import AsyncProtoEmuHost, ProtoEmuHost, fixed_16_8  # noqa: E402
from pe_host import I2C_RSTART, I2C_START, I2C_STOP, i2c_read_byte, i2c_result, i2c_write_byte  # noqa: E402,E501

CLK_HZ = 40e6        # chip clock (info.yaml clock_hz, config.json CLOCK_PERIOD = 25 ns)
CLK_NS = int(1e9 / CLK_HZ)
SPI_HALF = 6         # host SCK half period in clocks (SCK = clk/12, limit is clk/10)
EX = os.path.join(HERE, "..", "sw", "examples")


def example(name, origin=0):
    return assemble(open(os.path.join(EX, name)).read(), origin=origin)


class Board:
    """Owns ui_in/uio_in so the host SPI driver and protocol stimulus can share them."""

    def __init__(self, dut):
        self.dut = dut
        self.host_bits = 0b100       # cs_n=1, sck=0, mosi=0  (ui[7:5])
        self.lo = 0                  # ui[4:0] = P8..P12 inputs
        self.uio = 0xFF              # P0..P7 inputs (pulled up)
        self._apply()
        self.host = AsyncProtoEmuHost(self.xfer)

    def _apply(self):
        self.dut.ui_in.value = (self.host_bits << 5) | (self.lo & 0x1F)
        self.dut.uio_in.value = self.uio & 0xFF

    def set_in(self, pin, v):
        """Drive logical input pin P0..P12."""
        if pin < 8:
            self.uio = (self.uio & ~(1 << pin)) | (v << pin)
        else:
            self.lo = (self.lo & ~(1 << (pin - 8))) | (v << (pin - 8))
        self._apply()

    def out(self, pin):
        """Read logical output pin P0..P14 (P0-P7 report the pad level incl. open drain)."""
        if pin < 8:
            oe = (int(self.dut.uio_oe.value) >> pin) & 1
            return ((int(self.dut.uio_out.value) >> pin) & 1) if oe else ((self.uio >> pin) & 1)
        return (int(self.dut.uo_out.value) >> (pin - 8)) & 1

    async def xfer(self, data):
        """One SPI mode-0 transaction, MSB first."""
        clk = self.dut.clk
        self.host_bits = 0b000
        self._apply()
        await ClockCycles(clk, SPI_HALF)
        rx = bytearray()
        for byte in data:
            v = 0
            for i in range(7, -1, -1):
                self.host_bits = (byte >> i) & 1             # sck low, mosi = bit
                self._apply()
                await ClockCycles(clk, SPI_HALF)
                v = (v << 1) | ((int(self.dut.uo_out.value) >> 7) & 1)   # sample at rise
                self.host_bits = 0b010 | ((byte >> i) & 1)  # sck high
                self._apply()
                await ClockCycles(clk, SPI_HALF)
            rx.append(v)
        self.host_bits = 0b000
        self._apply()
        await ClockCycles(clk, SPI_HALF)
        self.host_bits = 0b100
        self._apply()
        await ClockCycles(clk, 4)
        return bytes(rx)


async def boot(dut):
    cocotb.start_soon(Clock(dut.clk, CLK_NS, unit="ns").start())
    dut.ena.value = 1
    b = Board(dut)
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 10)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    return b


# ----------------------------------------------------------------------------
# independent protocol models
# ----------------------------------------------------------------------------
async def capture(dut, board, pin, cycles):
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append(board.out(pin))
    return trace


def uart_decode(levels, bit):
    out, t = [], 1
    while t < len(levels) - int(10 * bit):
        if levels[t] == 0 and levels[t - 1] == 1:
            mid = t + bit / 2
            assert levels[int(mid)] == 0, f"glitch at {t}"
            v = sum(levels[int(mid + (i + 1) * bit)] << i for i in range(8))
            assert levels[int(mid + 9 * bit)] == 1, f"framing error at {t}"
            out.append(v)
            t = int(mid + 9 * bit)
        t += 1
    return out


async def drive_uart(dut, board, pin, data, bit, gap_bits=1.0):
    """Drive 8N1 frames on input pin `pin`, bit = cycles per bit (may be fractional)."""
    t = 0.0
    now = 0
    board.set_in(pin, 1)
    for byte in data:
        for v in [0] + [(byte >> i) & 1 for i in range(8)] + [1]:
            t += bit
            board.set_in(pin, v)
            target = int(round(t))
            await ClockCycles(dut.clk, target - now)
            now = target
        t += gap_bits * bit
        target = int(round(t))
        await ClockCycles(dut.clk, target - now)
        now = target


# ----------------------------------------------------------------------------
# tests
# ----------------------------------------------------------------------------
@cocotb.test()
async def test_reset_state(dut):
    """After reset: all uio pins are inputs, outputs idle, MISO low."""
    b = await boot(dut)
    assert int(dut.uio_oe.value) == 0
    assert int(dut.uo_out.value) == 0


@cocotb.test()
async def test_host_id_and_registers(dut):
    """The SPI link works: ID register, and config registers read back what was written."""
    b = await boot(dut)
    h = b.host
    assert await h.read_id() == ProtoEmuHost.ID
    rng = random.Random(4)
    for eng in (0, 1):
        for reg, mask in ((R_CLKDIV, 0xFFFFFF), (R_PINS, 0xFFFFFFFF)):
            v = rng.getrandbits(32) & mask
            await h.write_reg(eng, reg, v)
            assert await h.read_reg(eng, reg) == v
    await h.write_reg(GLOBAL, G_IRQ_MASK, 0xA5)
    assert await h.read_reg(GLOBAL, G_IRQ_MASK) == 0xA5


@cocotb.test()
async def test_uart_tx_and_rx_on_two_engines_at_once(dut):
    """Engine 0 sends UART on P8 while engine 1 receives UART on P9, both at 1 Mbaud.

    Programs are loaded side by side in instruction memory (RX at origin 9)."""
    b = await boot(dut)
    h = b.host
    tx, rx = example("uart_tx.pe"), example("uart_rx.pe", origin=9)
    await h.load(tx.words, 0)
    await h.load(rx.words, rx.origin)
    bit = CLK_HZ / 1e6                         # clocks per bit at 1 Mbaud
    div = bit / 8                              # 8 ticks per bit
    await h.configure(0, tx, clkdiv=div, out_base=8, set_base=8)
    await h.configure(1, rx, clkdiv=div, in_base=9, jmp_pin=9)
    b.set_in(9, 1)                             # RX line idle
    await h.start(1, rx.origin)
    await h.start(0, tx.origin)

    rng = random.Random(9)
    tx_data = [0x55, 0x00, 0xFF, 0xA3]
    rx_data = [0x0F, 0xF0] + [rng.randrange(256) for _ in range(2)]
    cap = cocotb.start_soon(capture(dut, b, 8, int(4 * 10 * bit) + 3000))   # TX starts mid-push
    rx_task = cocotb.start_soon(drive_uart(dut, b, 9, rx_data, bit * 1.02))  # 2 % slow sender
    await h.push(0, tx_data)                   # fits the 4-deep TX FIFO
    trace = await cap
    await rx_task
    assert uart_decode(trace, bit) == tx_data
    st = await h.status()
    assert st["rx"][1] == len(rx_data), st
    got = [v >> 24 for v in await h.pop(1, len(rx_data))]
    assert got == rx_data
    assert (await h.status())["events"] == 0   # no framing error


@cocotb.test()
async def test_uart_tx_115200(dut):
    """A real baud rate: 115200 from the 40 MHz clock with the fractional divider (43.4 cycles/tick)."""
    b = await boot(dut)
    h = b.host
    tx = example("uart_tx.pe")
    await h.load(tx.words)
    await h.configure(0, tx, clkdiv=CLK_HZ / (8 * 115200), out_base=8, set_base=8)
    await h.start(0)
    cap = cocotb.start_soon(capture(dut, b, 8, int(2 * 10 * CLK_HZ / 115200) + 2500))
    await h.push(0, [0x4A, 0x53])              # "JS"
    trace = await cap
    assert uart_decode(trace, CLK_HZ / 115200) == [0x4A, 0x53]


@cocotb.test()
async def test_spi_controller_loopback(dut):
    """SPI mode 0 controller on engine 0: SCK=P10, MOSI=P11, MISO=P12 wired to MOSI."""
    b = await boot(dut)
    h = b.host
    p = example("spi_mode0.pe")
    await h.load(p.words)
    await h.configure(0, p, clkdiv=4, side_base=10, out_base=11, in_base=12,
                      out_shift_right=False, in_shift_right=False,
                      autopull=True, pull_thresh=8, autopush=True, push_thresh=8)
    data = [0xA5, 0x3C, 0x81, 0x7E]
    await h.push(0, [d << 24 for d in data])

    async def loopback():
        while True:
            await FallingEdge(dut.clk)
            b.set_in(12, b.out(11))
    lb = cocotb.start_soon(loopback())
    await h.start(0)
    sck = await capture(dut, b, 10, 4 * 8 * 16 + 200)
    lb.cancel()
    assert sum(1 for a, c in zip(sck, sck[1:]) if a == 0 and c == 1) == 32
    got = [v & 0xFF for v in await h.pop(0, 4)]
    assert got == data


@cocotb.test()
async def test_open_drain_pin(dut):
    """Open-drain P0 never drives high: oe follows the inverted value, output stays 0."""
    b = await boot(dut)
    h = b.host
    p = assemble("set pindirs, 1\n.wrap_target\nset pins, 0 [3]\nset pins, 1 [3]\n.wrap")
    await h.load(p.words)
    await h.configure(0, p, set_base=0)
    await h.set_pins(owner_e1=0, open_drain=0b1)
    await h.start(0)
    seen = set()
    for _ in range(40):
        await FallingEdge(dut.clk)
        oe, out = int(dut.uio_oe.value) & 1, int(dut.uio_out.value) & 1
        assert out == 0
        seen.add(oe)
    assert seen == {0, 1}                      # actively pulls low, releases for high


@cocotb.test()
async def test_i2c_monitor_events_and_irq_pin(dut):
    """Engine 1 watches SDA=P0 / SCL=P1 (driven by an I2C bus model) and raises
    START/STOP events; the host sees them as IRQ bits and on the P14 IRQ line."""
    b = await boot(dut)
    h = b.host
    p = example("i2c_monitor.pe", origin=4)
    await h.load(p.words, p.origin)
    await h.configure(1, p, in_base=0, jmp_pin=0)
    await h.write_reg(GLOBAL, G_IRQ_MASK, 0b110)
    await h.write_reg(GLOBAL, G_CFG, 1)        # IRQ on P14 (uo[6])
    await h.start(1, p.origin)
    assert b.out(14) == 0

    async def bus(seq, hold=40):
        for sda, scl in seq:
            b.set_in(0, sda)
            b.set_in(1, scl)
            await ClockCycles(dut.clk, hold)
    await bus([(1, 1), (0, 1), (0, 0)])        # START
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b110 == 0b010
    assert b.out(14) == 1
    for bit in [1, 0, 1, 1, 0, 0, 1, 0]:       # a data byte, incl. 1s while SCL high
        await bus([(bit, 0), (bit, 1), (bit, 0)])
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b100 == 0     # no false STOP
    await bus([(0, 0), (0, 1), (1, 1)])        # STOP
    assert (await h.read_reg(GLOBAL, G_IRQ)) & 0b110 == 0b110
    await h.write_reg(GLOBAL, G_IRQ, 0xFF)     # clear
    await h.write_reg(GLOBAL, G_EVENTS, 0xFF << 8)
    await ClockCycles(dut.clk, 2)
    assert (await h.read_reg(GLOBAL, G_IRQ)) == 0
    assert b.out(14) == 0


@cocotb.test()
async def test_restart_and_debug_pc(dut):
    """Host restart puts the engine at start_pc; the debug register reports the PC."""
    b = await boot(dut)
    h = b.host
    p = assemble("loop:\n    wait 1 gpio 15\n", origin=20)   # P15 always reads 0: parks here
    await h.load(p.words, p.origin)
    await h.configure(0, p)
    await h.start(0, 20)
    await ClockCycles(dut.clk, 10)
    assert (await h.read_reg(0, R_DBG)) & 31 == 20


@cocotb.test()
async def test_rx_pop_one_word_per_transaction_loses_nothing(dut):
    """Popping one word per SPI transaction must not drop the word after it."""
    b = await boot(dut)
    h = b.host
    p = assemble("""
        set x, 11
        mov isr, x
        push
        set x, 22
        mov isr, x
        push
        set x, 33
        mov isr, x
        push
    park:
        wait 1 gpio 15
    """)
    await h.load(p.words)
    await h.configure(0, p)
    await h.start(0)
    await ClockCycles(dut.clk, 20)
    got = [(await h.pop(0, 1))[0] for _ in range(3)]
    assert got == [11, 22, 33]
    assert (await h.status())["rx"][0] == 0


# ----------------------------------------------------------------------------
# I2C controller firmware against an independent I2C target model
# ----------------------------------------------------------------------------
class I2CTarget:
    """EEPROM-like I2C target on the open-drain bus P0 = SDA, P1 = SCL.

    Write: [addr+W, pointer, data...]. Read: [addr+R] returns mem[pointer++].
    Holds SCL low for `stretch` cycles after every byte (clock stretching)."""

    def __init__(self, board, addr=0x50, stretch=0):
        self.b, self.addr, self.stretch = board, addr, stretch
        self.mem = [0] * 256
        self.ptr = 0
        self.log = []

    async def run(self, dut):
        prev_scl = prev_sda = 1
        state, bits, byte, out = "idle", 0, 0, 0
        sda_drv = scl_hold = 0
        first = acked = master_ack = False
        while True:
            await FallingEdge(dut.clk)
            oe = int(dut.uio_oe.value)
            scl = 0 if (oe >> 1) & 1 or scl_hold else 1
            sda = 0 if oe & 1 or sda_drv else 1
            scl_hold = max(scl_hold - 1, 0)
            self.b.set_in(0, sda)
            self.b.set_in(1, scl)
            if prev_scl and scl and prev_sda and not sda:          # START / repeated START
                state, bits, byte, sda_drv = "addr", 0, 0, 0
                self.log.append("S")
            elif prev_scl and scl and not prev_sda and sda:        # STOP
                state, sda_drv = "idle", 0
                self.log.append("P")
            elif not prev_scl and scl:                             # SCL rising: sample
                bits += 1
                if state in ("addr", "write") and bits <= 8:
                    byte = (byte << 1) | sda
                if state == "read" and bits == 9:
                    master_ack = sda == 0
            elif prev_scl and not scl:                             # SCL falling: drive
                if state in ("addr", "write"):
                    if bits == 8:
                        acked = (byte >> 1) == self.addr if state == "addr" else True
                        sda_drv = int(acked)
                    elif bits == 9:
                        sda_drv = 0
                        if state == "addr":
                            if not acked:
                                state = "ignore"
                            elif byte & 1:
                                state, out = "read", self.mem[self.ptr]
                                self.ptr = (self.ptr + 1) & 255
                                sda_drv = int(not (out >> 7) & 1)
                            else:
                                state, first = "write", True
                        elif first:
                            self.ptr, first = byte, False
                        else:
                            self.mem[self.ptr] = byte
                            self.ptr = (self.ptr + 1) & 255
                        bits, byte = 0, 0
                        scl_hold = self.stretch
                elif state == "read":
                    if 1 <= bits <= 7:
                        sda_drv = int(not (out >> (7 - bits)) & 1)
                    elif bits == 8:
                        sda_drv = 0
                    elif bits == 9:
                        bits = 0
                        if master_ack:
                            out = self.mem[self.ptr]
                            self.ptr = (self.ptr + 1) & 255
                            sda_drv = int(not (out >> 7) & 1)
                        else:
                            state = "ignore"
                        scl_hold = self.stretch
            prev_scl, prev_sda = scl, sda


async def i2c_setup(dut, f_scl, stretch=0):
    b = await boot(dut)
    h = b.host
    p = example("i2c_controller.pe")
    await h.load(p.words)
    await h.configure(0, p, clkdiv=CLK_HZ / (16 * f_scl), out_base=0, out_count=1,
                      set_base=1, set_count=1, in_base=0,
                      out_shift_right=False, in_shift_right=False)
    await h.set_pins(owner_e1=0, open_drain=0b11)
    t = I2CTarget(b, stretch=stretch)
    cocotb.start_soon(t.run(dut))
    await h.start(0)
    return b, h, t


async def i2c_transfer(dut, h, words):
    """Feed command words through the 4-deep TX FIFO; return one result per byte word."""
    n_bytes = sum(1 for w in words if w >> 30 == 0)
    todo, results = list(words), []
    for _ in range(2000):
        st = await h.status()
        if st["rx"][0]:
            results += await h.pop(0, st["rx"][0])
        if todo and st["tx"][0] < 4:
            k = min(4 - st["tx"][0], len(todo))
            await h.push(0, todo[:k])
            todo = todo[k:]
        if not todo and len(results) == n_bytes and st["tx"][0] == 0:
            await ClockCycles(dut.clk, 2000)      # let the final STOP finish
            return [i2c_result(r) for r in results]
        await ClockCycles(dut.clk, 200)
    raise AssertionError(f"I2C transfer did not finish: {len(results)}/{n_bytes} results")


@cocotb.test()
async def test_i2c_controller_write_then_read_400khz_with_stretching(dut):
    """Write 3 bytes to an EEPROM-like target, read them back with a repeated START.
    The target stretches SCL for 100 cycles after every byte."""
    b, h, t = await i2c_setup(dut, 400e3, stretch=100)
    data = [0xDE, 0xAD, 0xBE]
    r = await i2c_transfer(dut, h, [I2C_START, i2c_write_byte(0x50 << 1), i2c_write_byte(0x10)]
                           + [i2c_write_byte(d) for d in data] + [I2C_STOP])
    assert all(ack for _, ack in r), r
    assert t.mem[0x10:0x13] == data
    r = await i2c_transfer(dut, h, [I2C_START, i2c_write_byte(0x50 << 1), i2c_write_byte(0x10),
                                    I2C_RSTART, i2c_write_byte(0x50 << 1 | 1),
                                    i2c_read_byte(), i2c_read_byte(), i2c_read_byte(nack=True),
                                    I2C_STOP])
    assert [v for v, _ in r[3:]] == data
    assert [ack for _, ack in r] == [True, True, True, True, True, False]
    assert t.log == ["S", "P", "S", "S", "P"]


@cocotb.test()
async def test_i2c_controller_wrong_address_is_nacked(dut):
    b, h, t = await i2c_setup(dut, 400e3)
    r = await i2c_transfer(dut, h, [I2C_START, i2c_write_byte(0x42 << 1), I2C_STOP])
    assert r == [(0x84, False)]
    assert t.log == ["S", "P"]


@cocotb.test()
async def test_i2c_controller_100khz_timing(dut):
    """At 100 kHz the SCL period is 10 us (400 clocks at 40 MHz) with no stretching."""
    b, h, t = await i2c_setup(dut, 100e3)
    rises = []

    async def watch():
        prev, n = 1, 0
        while True:
            await FallingEdge(dut.clk)
            n += 1
            scl = 0 if (int(dut.uio_oe.value) >> 1) & 1 else 1
            if scl and not prev:
                rises.append(n)
            prev = scl
    w = cocotb.start_soon(watch())
    r = await i2c_transfer(dut, h, [I2C_START, i2c_write_byte(0x50 << 1), i2c_write_byte(0x00),
                                    i2c_write_byte(0x5A), I2C_STOP])
    w.cancel()
    assert all(ack for _, ack in r) and t.mem[0] == 0x5A
    periods = [b2 - a for a, b2 in zip(rises, rises[1:]) if b2 - a < 1.2 * CLK_HZ / 100e3]  # within a byte
    want = CLK_HZ / 100e3
    assert periods and all(abs(p - want) <= 2 for p in periods), periods[:12]


# ----------------------------------------------------------------------------
# SPI modes 0-3 (controller) against an independent SPI target model,
# and the SPI target firmware against an independent SPI controller model
# ----------------------------------------------------------------------------
class SpiTargetModel:
    """Mode-aware SPI device on SCK=P10 (uo[2]), MOSI=P11 (uo[3]), MISO=P12 (ui[4])."""

    def __init__(self, board, mode, reply):
        self.b, self.cpol, self.cpha = board, mode >> 1, mode & 1
        self.reply, self.got = list(reply), []

    async def run(self, dut):
        sck_prev = self.cpol
        out = self.reply.pop(0)
        rx = nbits = 0
        if not self.cpha:                      # CPHA=0: first bit valid before the first edge
            self.b.set_in(12, (out >> 7) & 1)
        while True:
            await FallingEdge(dut.clk)
            sck = self.b.out(10)
            if sck == sck_prev:
                continue
            leading = sck != self.cpol
            sample = leading if not self.cpha else not leading
            if sample:
                rx = (rx << 1) | self.b.out(11)
                nbits += 1
                if nbits == 8:
                    self.got.append(rx)
                    rx = nbits = 0
            else:                              # shift edge: drive the next MISO bit
                if nbits == 0:                     # start of a new byte
                    if self.cpha:                  # CPHA=1: first edge of the byte drives bit 7
                        if self.got:
                            out = self.reply.pop(0) if self.reply else 0
                    else:                          # CPHA=0: previous byte done, load the next
                        out = self.reply.pop(0) if self.reply else 0
                self.b.set_in(12, (out >> (7 - nbits)) & 1)
            sck_prev = sck


@cocotb.test()
async def test_spi_controller_all_four_modes(dut):
    """Modes 0-3: bytes go out on MOSI and come back from an independent SPI device model
    that samples and shifts on the edges the SPI spec assigns to each mode."""
    for mode in range(4):
        b = await boot(dut)
        h = b.host
        p = example(f"spi_mode{mode}.pe")
        await h.load(p.words)
        await h.configure(0, p, clkdiv=4, side_base=10, out_base=11, in_base=12,
                          out_shift_right=False, in_shift_right=False,
                          autopull=True, pull_thresh=8, autopush=True, push_thresh=8)
        sent, reply = [0xA5, 0x3C, 0x81], [0x5A, 0xC3, 0x18]
        await h.start(0)                       # FIFO empty: stalls with SCK at its idle level
        await ClockCycles(dut.clk, 10)
        assert b.out(10) == mode >> 1, f"mode {mode}: SCK not idle before transfer"
        t = SpiTargetModel(b, mode, reply)     # device attaches (CS asserted) once SCK is idle
        task = cocotb.start_soon(t.run(dut))
        await h.push(0, [d << 24 for d in sent])
        await ClockCycles(dut.clk, 3 * 8 * 16 + 800)
        got = [v & 0xFF for v in await h.pop(0, 3)]
        task.cancel()
        idle = b.out(10)
        assert t.got == sent, f"mode {mode}: device received {[hex(v) for v in t.got]}"
        assert got == reply, f"mode {mode}: chip received {[hex(v) for v in got]}"
        assert idle == mode >> 1, f"mode {mode}: SCK idles at {idle}"
        dut._log.info(f"SPI mode {mode} OK")


@cocotb.test()
async def test_spi_target_mode0(dut):
    """The chip as an SPI peripheral: an external controller model (SCK = clk/16) exchanges
    3 bytes with it; MOSI=P8, SCK=P9, CS_N=P10 in, MISO=P11 out."""
    b = await boot(dut)
    h = b.host
    p = example("spi_target_mode0.pe")
    await h.load(p.words)
    await h.configure(0, p, in_base=8, jmp_pin=10, out_base=11,
                      out_shift_right=False, in_shift_right=False,
                      autopull=True, pull_thresh=8, autopush=True, push_thresh=8)
    reply, sent = [0xDE, 0xAD, 0x42], [0x13, 0x37, 0xF0]
    b.set_in(10, 1)
    b.set_in(9, 0)
    await h.push(0, [r << 24 for r in reply])
    await h.start(0)
    await ClockCycles(dut.clk, 10)
    half = 8                                    # SCK = clk/16
    b.set_in(10, 0)                             # CS_N low
    await ClockCycles(dut.clk, 3 * half)
    got = []
    for byte in sent:
        v = 0
        for i in range(7, -1, -1):
            b.set_in(8, (byte >> i) & 1)        # MOSI set while SCK low
            await ClockCycles(dut.clk, half)
            v = (v << 1) | b.out(11)            # controller samples MISO at the rising edge
            b.set_in(9, 1)
            await ClockCycles(dut.clk, half)
            b.set_in(9, 0)
        got.append(v)
    await ClockCycles(dut.clk, 3 * half)
    b.set_in(10, 1)
    await ClockCycles(dut.clk, 20)
    assert got == reply, f"controller received {[hex(v) for v in got]}"
    assert [v & 0xFF for v in await h.pop(0, 3)] == sent


# ----------------------------------------------------------------------------
# I2C target firmware against an independent I2C controller model
# ----------------------------------------------------------------------------
from pe_host import i2c_target_read_words, i2c_target_written  # noqa: E402

I2C_HALF = 40          # controller SCL half period in clocks (500 kHz at 40 MHz)


class I2CBus:
    """Open-drain bus P0 = SDA, P1 = SCL: line = controller AND chip (the chip pulls low
    when uio_oe[0] is 1). The controller model only sets what it wants."""

    def __init__(self, dut, board):
        self.dut, self.b = dut, board
        self.sda = self.scl = 1
        cocotb.start_soon(self._resolve())

    async def _resolve(self):
        while True:
            chip_low = int(self.dut.uio_oe.value) & 1
            self.b.set_in(0, self.sda & (0 if chip_low else 1))
            self.b.set_in(1, self.scl)
            await FallingEdge(self.dut.clk)

    def line_sda(self):
        return self.b.uio & 1

    async def half(self):
        await ClockCycles(self.dut.clk, I2C_HALF)

    async def start(self):
        self.sda, self.scl = 1, 1
        await self.half()
        self.sda = 0
        await self.half()
        self.scl = 0
        await self.half()

    async def stop(self):
        self.sda = 0
        await self.half()
        self.scl = 1
        await self.half()
        self.sda = 1
        await ClockCycles(self.dut.clk, 6 * I2C_HALF)   # bus free time

    async def bit(self, v):
        self.sda = v
        await self.half()
        self.scl = 1
        await self.half()
        r = self.line_sda()
        self.scl = 0
        return r

    async def write(self, byte):
        for i in range(7, -1, -1):
            await self.bit((byte >> i) & 1)
        return (await self.bit(1)) == 0       # True = ACKed

    async def read(self, ack):
        v = 0
        for _ in range(8):
            v = (v << 1) | await self.bit(1)
        await self.bit(0 if ack else 1)
        return v


async def i2c_target_setup(dut, addr=0x50):
    b = await boot(dut)
    h = b.host
    p = assemble(open(os.path.join(EX, "i2c_target.pe")).read(), defines={"ADDR": addr})
    await h.load(p.words)
    await h.configure(0, p, in_base=0, jmp_pin=1, out_base=0, out_count=1, set_base=0,
                      set_count=1, out_shift_right=False, in_shift_right=False,
                      timeout=3 * I2C_HALF)
    await h.set_pins(owner_e1=0, open_drain=0b1)
    bus = I2CBus(dut, b)
    await ClockCycles(dut.clk, 5)
    await h.start(0)
    await ClockCycles(dut.clk, 20)
    return b, h, bus


@cocotb.test()
async def test_i2c_target_write_and_read(dut):
    """The chip as I2C target at 0x50: a controller model writes 3 bytes (all ACKed, host
    receives them), then reads 3 bytes the host preloaded (last one NACKed by the controller)."""
    b, h, bus = await i2c_target_setup(dut)
    await bus.start()
    acks = [await bus.write(0x50 << 1)] + [await bus.write(d) for d in (0x11, 0x22, 0x33)]
    await bus.stop()
    assert acks == [True] * 4, acks
    st = await h.status()
    assert i2c_target_written(await h.pop(0, st["rx"][0])) == [0x11, 0x22, 0x33]

    await h.push(0, i2c_target_read_words([0x5A, 0xC3, 0x81]))
    await bus.start()
    assert await bus.write(0x50 << 1 | 1)
    got = [await bus.read(ack=True), await bus.read(ack=True), await bus.read(ack=False)]
    await bus.stop()
    assert got == [0x5A, 0xC3, 0x81], [hex(v) for v in got]

    # and again, to show it returned to idle cleanly after the STOP
    await bus.start()
    assert await bus.write(0x50 << 1) and await bus.write(0x99)
    await bus.stop()
    assert i2c_target_written(await h.pop(0, 1)) == [0x99]


@cocotb.test()
async def test_i2c_target_ignores_other_addresses(dut):
    """Another device's address gets no ACK, and its data bytes are not mistaken for a START."""
    b, h, bus = await i2c_target_setup(dut, addr=0x3C)
    await bus.start()
    assert not await bus.write(0x50 << 1)            # NACK: not our address
    for d in (0xFF, 0x00, 0x78, 0x79):                # data with 0x3C<<1 patterns inside
        await bus.write(d)
    await bus.stop()
    assert (await h.status())["rx"][0] == 0
    await bus.start()
    assert await bus.write(0x3C << 1) and await bus.write(0x42)
    await bus.stop()
    assert i2c_target_written(await h.pop(0, 1)) == [0x42]


# ----------------------------------------------------------------------------
# USB low speed: TX and RX firmware against an independent USB line model
# ----------------------------------------------------------------------------
from pe_host import (PID_DATA0, PID_SETUP, usb_crc16, usb_data_packet,  # noqa: E402
                     usb_rx_bytes, usb_token_packet, usb_tx_words)

USB_BIT = CLK_HZ / 1.5e6       # clocks per low-speed bit (26.67 at 40 MHz)


def usb_line_encode(packet):
    """Bytes -> list of (D+, D-) per bit: stuffing after six 1s, NRZI (0 toggles),
    starting from J, then EOP = 2 x SE0 + J. Low speed: J = (0, 1), K = (1, 0)."""
    bits = [(b >> i) & 1 for b in packet for i in range(8)]
    stuffed, ones = [], 0
    for b in bits:
        stuffed.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            stuffed.append(0)
            ones = 0
    level, line = 0, []             # D+ level, J = 0
    for b in stuffed:
        if b == 0:
            level ^= 1
        line.append((level, level ^ 1))
    return line + [(0, 0), (0, 0), (0, 1)]


def usb_line_decode(trace, bit=USB_BIT):
    """Per-clock (D+, D-) trace -> (bytes, eop_ok). Independent of the firmware."""
    start = next(i for i, (dp, dm) in enumerate(trace) if dp == 1 and dm == 0)  # first K
    t, prev, ones, bits = start + bit / 2, 0, 0, []
    while True:
        dp, dm = trace[int(t)]
        if dp == 0 and dm == 0:                           # SE0: measure the whole run
            s0 = e0 = int(t)
            while s0 > 0 and trace[s0 - 1] == (0, 0):
                s0 -= 1
            while e0 < len(trace) and trace[e0] == (0, 0):
                e0 += 1
            j_mid = e0 + int(bit / 2)
            after = trace[j_mid] if j_mid < len(trace) else None
            eop_ok = abs((e0 - s0) - 2 * bit) <= bit / 2 and after == (0, 1)
            break
        assert dm == dp ^ 1, f"D+/D- not differential at {int(t)}"
        b = 1 if dp == prev else 0
        prev = dp
        if ones == 6:                                     # stuff bit: must be 0, dropped
            assert b == 0, "missing stuff bit"
            ones = 0
        else:
            bits.append(b)
            ones = ones + 1 if b else 0
        t += bit
    assert len(bits) % 8 == 0, f"{len(bits)} bits is not whole bytes"
    return [sum(bits[i + k] << k for k in range(8)) for i in range(0, len(bits), 8)], eop_ok


async def usb_setup(dut, tx=True, rx=True):
    b = await boot(dut)
    h = b.host
    ptx = example("usb_ls_tx.pe")
    prx = example("usb_ls_rx.pe", origin=len(ptx.words))
    await h.load(ptx.words + prx.words)
    div = CLK_HZ / (4 * 1.5e6)
    if tx:
        await h.configure(0, ptx, clkdiv=div, out_base=8, out_count=2, set_base=8, set_count=2,
                          nrzi_tx=True, out_diff=True, stuff_len=6,
                          autopull=True, pull_thresh=32)
        await h.start(0, ptx.origin)
    if rx:
        await h.configure(1, prx, clkdiv=div, in_base=10, nrzi_rx=True, stuff_len=6,
                          stuff_path_rx=True, destuff=True, autopush=True, push_thresh=32,
                          sync_load=2 * 256)            # samples centred in each bit
        await h.start(1, prx.origin)
    return b, h


PACKETS = [
    usb_token_packet(PID_SETUP, 0, 0),
    usb_data_packet(PID_DATA0, [0x80, 0x06, 0x00, 0x01, 0x00, 0x00, 0x40, 0x00]),  # GET_DESCRIPTOR
    usb_data_packet(PID_DATA0, [0xFF, 0xFF, 0x7F, 0xFE, 0x3F, 0xFF]),            # heavy stuffing
]


@cocotb.test()
async def test_usb_ls_tx_line_coding(dut):
    """TX firmware: D+/D- waveform decoded by an independent USB line decoder gives back the
    packet bytes, with correct stuffing, differential signalling and a 2-bit SE0 + J EOP."""
    for pkt in PACKETS:
        b, h = await usb_setup(dut, rx=False)
        cap = cocotb.start_soon(capture_pair(dut, b, 8, 9, int((len(pkt) * 8 * 1.2 + 10) * USB_BIT)
                                             + 2000))
        await h.push(0, usb_tx_words(pkt))
        trace = await cap
        got, eop_ok = usb_line_decode(trace)
        assert got == pkt, f"{[hex(v) for v in got]} != {[hex(v) for v in pkt]}"
        assert eop_ok, "bad EOP"


async def capture_pair(dut, board, p_plus, p_minus, cycles):
    trace = []
    for _ in range(cycles):
        await FallingEdge(dut.clk)
        trace.append((board.out(p_plus), board.out(p_minus)))
    return trace


@cocotb.test()
async def test_usb_ls_rx_decodes_independent_encoder(dut):
    """RX firmware: packets from an independent USB line encoder are received byte-exact
    (SYNC dropped) with the sender's clock 0.5 % fast or slow (measured limit: +-0.6 % fails),
    and the USB CRC16 of the data packets checks out."""
    b, h = await usb_setup(dut, tx=False)
    b.set_in(10, 0)
    b.set_in(11, 1)                                      # idle J
    await ClockCycles(dut.clk, 50)
    for rate, pkt in [(r, p) for r in (1.001, 1.005, 0.995) for p in PACKETS]:
        bit = USB_BIT / rate
        line = usb_line_encode(pkt)
        t = 0.0
        now = 0
        for dp, dm in line:
            b.set_in(10, dp)
            b.set_in(11, dm)
            t += bit
            await ClockCycles(dut.clk, int(round(t)) - now)
            now = int(round(t))
        await ClockCycles(dut.clk, 300)
        st = await h.status()
        assert st["events"] & 1, "no end-of-packet event"
        got = usb_rx_bytes(await h.pop(1, st["rx"][1]))
        await h.write_reg(GLOBAL, G_EVENTS, 1 << 8)      # clear event 0
        assert got == pkt[1:], f"{[hex(v) for v in got]} != {[hex(v) for v in pkt[1:]]}"
        if len(pkt) > 4:
            assert usb_crc16(got[1:-2]) == got[-2] | got[-1] << 8


@cocotb.test()
async def test_usb_ls_loopback_two_engines(dut):
    """Engine 0 transmits, engine 1 receives (D+/D- wired P8->P10, P9->P11)."""
    b, h = await usb_setup(dut)

    async def wire():
        while True:
            await FallingEdge(dut.clk)
            b.set_in(10, b.out(8))
            b.set_in(11, b.out(9))
    w = cocotb.start_soon(wire())
    await ClockCycles(dut.clk, 50)
    for pkt in PACKETS:
        await h.push(0, usb_tx_words(pkt))
        await ClockCycles(dut.clk, int((len(pkt) * 8 * 1.2 + 10) * USB_BIT) + 1000)
        st = await h.status()
        got = usb_rx_bytes(await h.pop(1, st["rx"][1]))
        await h.write_reg(GLOBAL, G_EVENTS, 1 << 8)
        assert got == pkt[1:], f"{[hex(v) for v in got]} != {[hex(v) for v in pkt[1:]]}"
    w.cancel()


# ----------------------------------------------------------------------------
# Software-only protocols (no hardware support needed): WS2812, JTAG, PS/2
# ----------------------------------------------------------------------------
from pe_host import jtag_tdo, jtag_words, ps2_decode, ws2812_words  # noqa: E402


@cocotb.test()
async def test_ws2812_led_timing(dut):
    """3 LEDs: every high pulse is within the WS2812B datasheet windows (T0H 0.25-0.55 us,
    T1H 0.65-0.95 us, bit period 1.25 us +-0.15) and the decoded GRB bits are the colours."""
    b = await boot(dut)
    h = b.host
    p = example("ws2812.pe")
    await h.load(p.words)
    await h.configure(0, p, clkdiv=CLK_HZ / 8e6, side_base=8, out_shift_right=False,
                      autopull=True, pull_thresh=24)
    colors = [(255, 0, 0), (0, 128, 255), (0x5A, 0xA5, 0x0F)]
    cap = cocotb.start_soon(capture(dut, b, 8, int(3 * 24 * 1.25e-6 * CLK_HZ) + 3000))
    await h.start(0)
    await h.push(0, ws2812_words(colors))
    trace = await cap
    ns = 1e9 / CLK_HZ
    rises = [i for i in range(1, len(trace)) if trace[i] and not trace[i - 1]]
    bits = []
    for k, r in enumerate(rises):
        width = next(j for j in range(r, len(trace)) if not trace[j]) - r
        hi_ns = width * ns
        if k + 1 < len(rises):
            assert abs((rises[k + 1] - r) * ns - 1250) <= 150, f"bit {k} period"
        if 250 <= hi_ns <= 550:
            bits.append(0)
        elif 650 <= hi_ns <= 950:
            bits.append(1)
        else:
            raise AssertionError(f"bit {k}: high for {hi_ns:.0f} ns")
    assert len(bits) == 72 and trace[-1] == 0
    grb = [sum(bits[24 * i + j] << (23 - j) for j in range(24)) for i in range(3)]
    assert grb == [(g << 16) | (r << 8) | bl for r, g, bl in colors]


class JtagTap:
    """IEEE 1149.1 TAP model: 16-state controller, 4-bit IR (IDCODE = 0b1110 selected
    after reset, BYPASS = 0b1111), 32-bit IDCODE. Samples TMS/TDI on TCK rise, drives
    TDO on TCK fall. TCK = P10 (uo[2]), TDI = P8, TMS = P9, TDO = P12 (ui[4])."""
    NEXT = {"TLR": ("RTI", "TLR"), "RTI": ("RTI", "SelDR"), "SelDR": ("CapDR", "SelIR"),
            "CapDR": ("ShDR", "Ex1DR"), "ShDR": ("ShDR", "Ex1DR"), "Ex1DR": ("PauDR", "UpdDR"),
            "PauDR": ("PauDR", "Ex2DR"), "Ex2DR": ("ShDR", "UpdDR"), "UpdDR": ("RTI", "SelDR"),
            "SelIR": ("CapIR", "TLR"), "CapIR": ("ShIR", "Ex1IR"), "ShIR": ("ShIR", "Ex1IR"),
            "Ex1IR": ("PauIR", "UpdIR"), "PauIR": ("PauIR", "Ex2IR"), "Ex2IR": ("ShIR", "UpdIR"),
            "UpdIR": ("RTI", "SelDR")}
    IDCODE = 0x4BA00477

    def __init__(self, board):
        self.b, self.state, self.ir, self.irs, self.drs, self.drlen = board, "TLR", 0b1110, 0, 0, 1

    async def run(self, dut):
        prev = 0
        while True:
            await FallingEdge(dut.clk)
            tck = self.b.out(10)
            if tck and not prev:                           # rising: act, then move
                tms, tdi = self.b.out(9), self.b.out(8)
                s = self.state
                if s == "CapDR":
                    self.drs, self.drlen = (self.IDCODE, 32) if self.ir == 0b1110 else (0, 1)
                elif s == "ShDR":
                    self.drs = (self.drs >> 1) | (tdi << (self.drlen - 1))
                elif s == "CapIR":
                    self.irs = 0b0001
                elif s == "ShIR":
                    self.irs = (self.irs >> 1) | (tdi << 3)
                elif s == "UpdIR":
                    self.ir = self.irs
                self.state = self.NEXT[s][tms]
                if self.state == "TLR":
                    self.ir = 0b1110
            elif prev and not tck:                         # falling: drive TDO
                if self.state == "ShDR":
                    self.b.set_in(12, self.drs & 1)
                elif self.state == "ShIR":
                    self.b.set_in(12, self.irs & 1)
            prev = tck


async def jtag_run(dut, h, tms, tdi):
    n = len(tms)
    await h.push(0, jtag_words(tms, tdi)[:4])
    words = jtag_words(tms, tdi)
    sent, got = 4, []
    while len(got) < len(words):
        await ClockCycles(dut.clk, 200)
        st = await h.status()
        if st["rx"][0]:
            got += await h.pop(0, st["rx"][0])
        if sent < len(words) and st["tx"][0] < 4:
            k = min(4 - st["tx"][0], len(words) - sent)
            await h.push(0, words[sent:sent + k])
            sent += k
    return jtag_tdo(got, n)


@cocotb.test()
async def test_jtag_idcode_and_bypass(dut):
    """Read the IDCODE of a JTAG TAP model after reset, then load BYPASS into the IR and
    check the IR capture pattern and the 1-bit bypass delay."""
    b = await boot(dut)
    h = b.host
    p = example("jtag.pe")
    await h.load(p.words)
    await h.configure(0, p, clkdiv=4, out_base=8, out_count=2, side_base=10, in_base=12,
                      autopull=True, pull_thresh=32, autopush=True, push_thresh=16)
    tap = JtagTap(b)
    cocotb.start_soon(tap.run(dut))
    await h.start(0)
    # reset, RTI, Select-DR, Capture-DR, Shift-DR x32 (last with TMS=1), Update-DR, RTI
    tms = [1] * 5 + [0, 1, 0, 0] + [0] * 31 + [1] + [1, 0]
    tdo = await jtag_run(dut, h, tms, [0] * len(tms))
    idcode = sum(bit << i for i, bit in enumerate(tdo[9:41]))
    assert idcode == JtagTap.IDCODE, hex(idcode)
    # Select-DR, Select-IR, Capture-IR, Shift-IR x4 (BYPASS = 1111), Update-IR, RTI,
    # then Shift-DR 8 bits through bypass
    tms2 = [1, 1, 0, 0] + [0, 0, 0, 1] + [1, 0] + [1, 0, 0] + [0] * 7 + [1] + [1, 0]
    tdi2 = [0] * 4 + [1, 1, 1, 1] + [0, 0] + [0, 0, 0] + [1, 0, 1, 1, 0, 0, 1, 1] + [0, 0]
    tdo2 = await jtag_run(dut, h, tms2, tdi2)
    assert tdo2[4:8] == [1, 0, 0, 0], tdo2[4:8]               # IR capture pattern ...01
    assert tap.ir == 0b1111
    assert tdo2[13:21] == [0] + tdi2[13:20], (tdo2[13:21], tdi2[13:21])  # 1-bit delay


@cocotb.test()
async def test_ps2_keyboard_receive(dut):
    """A PS/2 keyboard model (12.5 kHz clock it drives itself) sends make/break codes; the
    host decodes them and catches a frame with a bad parity bit."""
    b = await boot(dut)
    h = b.host
    p = example("ps2_host_rx.pe")
    await h.load(p.words)
    await h.configure(0, p, in_base=0)
    await h.start(0)
    quarter = int(CLK_HZ / 12.5e3 / 4)

    async def send(byte, bad_parity=False):
        par = 1 ^ (bin(byte).count("1") & 1) ^ int(bad_parity)
        for v in [0] + [(byte >> i) & 1 for i in range(8)] + [par, 1]:
            b.set_in(0, v)                     # DATA changes while CLK is high
            await ClockCycles(dut.clk, quarter)
            b.set_in(1, 0)                     # host samples on this falling edge
            await ClockCycles(dut.clk, 2 * quarter)
            b.set_in(1, 1)
            await ClockCycles(dut.clk, quarter)
        await ClockCycles(dut.clk, 4 * quarter)

    for byte in (0x1C, 0xF0, 0x1C):            # 'A' pressed, then released
        await send(byte)
    await send(0x5A, bad_parity=True)
    st = await h.status()
    frames = [ps2_decode(w) for w in await h.pop(0, st["rx"][0])]
    assert frames == [(0x1C, True), (0xF0, True), (0x1C, True), (0x5A, False)], frames


# ----------------------------------------------------------------------------
# demo/micropython/protoemu_demo.py, run unchanged against the chip
# ----------------------------------------------------------------------------
# The demo's functions are ordinary blocking Python. cocotb's bridge() runs them in a thread
# and resume() lets each pin access advance the simulation, so the demo's own bit-banged SPI
# link (SpiLink) talks to the RTL exactly as it will talk to the chip on the demo board.
from cocotb._bridge import bridge, resume  # noqa: E402

sys.path.insert(0, os.path.join(HERE, "..", "demo", "micropython"))
import protoemu_demo as demo  # noqa: E402

PIN_CLOCKS = 10   # each pin access takes 250 ns: SCK high >= 5 clocks (the clk/10 limit);
                  # MicroPython on the RP2350 is several times slower still


async def _host_pin(board, bit, v):
    if v is None:
        r = (int(board.dut.uo_out.value) >> 7) & 1          # MISO
    else:
        board.host_bits = (board.host_bits & ~(1 << bit)) | (v << bit)
        board._apply()
        r = None
    await ClockCycles(board.dut.clk, PIN_CLOCKS)
    return r


class SimPin:
    """Stand-in for machine.Pin: pin() reads, pin(v) writes. bit: 2 = CS_N, 1 = SCK, 0 = MOSI;
    None = MISO (uo[7])."""

    def __init__(self, board, bit):
        self.board, self.bit = board, bit
        self._op = resume(_host_pin)

    def __call__(self, v=None):
        return self._op(self.board, self.bit, v)


async def demo_host(board):
    demo.MAX_POLLS = 200     # a poll takes ~50 us here; the board's default 2000 only shortens a failing run
    link = await bridge(demo.SpiLink)(SimPin(board, 2), SimPin(board, 1), SimPin(board, 0),
                                      SimPin(board, None))
    return ProtoEmuHost(link.xfer)


@cocotb.test()
async def test_demo_script_link_and_uart_loopback(dut):
    """Demo steps 1 and 2: chip ID and register read-back over the bit-banged link, then UART
    at 115200 out of uio[0] and back in through the same pad (the bidirectional pad is
    modelled: uio_in[0] follows the pin's own output while it is driven)."""
    b = await boot(dut)

    async def pad():
        while True:
            await FallingEdge(dut.clk)
            v = b.out(0)
            if (b.uio & 1) != v:
                b.set_in(0, v)
    cocotb.start_soon(pad())
    host = await demo_host(b)
    ident, ok = await bridge(demo.check_link)(host)
    assert ident == ProtoEmuHost.ID and ok
    msg = b"Hello from ProtoEmu!"
    assert await bridge(demo.uart_loopback)(host, msg) == msg


@cocotb.test()
async def test_demo_script_i2c_scan(dut):
    """Demo step 3: the I2C scan finds the one target on the bus (address 0x50) and nothing
    else, through the demo's own transfer loop and bit-banged link."""
    b = await boot(dut)
    t = I2CTarget(b, addr=0x50)
    cocotb.start_soon(t.run(dut))
    host = await demo_host(b)
    assert await bridge(demo.i2c_scan)(host, 0x4E, 0x52) == [0x50]
    assert t.log == ["S", "P"] * 5


# ----------------------------------------------------------------------------
# CAN: independent model (own CRC-15, stuffing, frame layout) on a wired-AND bus
# ----------------------------------------------------------------------------
from pe_host import can_tx_words, can_rx_frame, can_rx_words_needed  # noqa: E402

CAN_BIT = int(CLK_HZ / 500e3)        # 500 kbit/s: 80 clocks per bit
CAN_TXD, CAN_RXD = 0, 1               # chip pins: TXD open-drain on P0, RXD on P1
CAN_XCVR_DELAY = 4                    # clocks through the transceiver and back


def can_crc15(bits):
    crc = 0
    for b in bits:
        fb = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if fb:
            crc ^= 0x4599
    return crc


def can_model_frame(ident, data):
    """Unstuffed SOF..CRC bits, written from the CAN 2.0A frame format."""
    f = [0] + [int(c) for c in f"{ident:011b}"] + [0, 0, 0] + [int(c) for c in f"{len(data):04b}"]
    for b in data:
        f += [int(c) for c in f"{b:08b}"]
    return f + [int(c) for c in f"{can_crc15(f):015b}"]


def can_stuff(bits):
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out.append(1 - b)
            run, last = 1, 1 - b
    return out


class CanBus:
    """Wired-AND bus with a pull-up: dominant (0) if the chip's open-drain TXD pulls low or the
    model node drives dominant. The chip's RXD sees the bus a few clocks later."""

    def __init__(self, dut, board):
        self.dut, self.b = dut, board
        self.model_tx = 1
        self.level = 1
        self.hist = [1] * CAN_XCVR_DELAY

    def chip_tx(self):
        oe = (int(self.dut.uio_oe.value) >> CAN_TXD) & 1
        return 0 if oe and not ((int(self.dut.uio_out.value) >> CAN_TXD) & 1) else 1

    async def run(self):
        while True:
            await FallingEdge(self.dut.clk)
            self.level = self.chip_tx() & self.model_tx
            self.hist.append(self.level)
            d = self.hist.pop(0)
            self.b.uio = (self.b.uio & ~((1 << CAN_RXD) | (1 << CAN_TXD))) | (d << CAN_RXD) | (1 << CAN_TXD)
            self.b._apply()


async def can_model_receive(dut, bus, ack=True, bit=CAN_BIT):
    """A CAN node receiving one frame: hard sync on SOF, samples mid-bit, checks the stuffing
    rule, decodes, checks the CRC, drives the ACK slot. Returns (ident, data, crc_ok)."""
    while bus.level == 1:
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, bit // 2)               # middle of SOF
    raw, des, run, last = [0], [0], 1, 0
    need = None
    while need is None or len(des) < need:
        await ClockCycles(dut.clk, bit)
        b = bus.level
        raw.append(b)
        if run == 5:                                   # must be a stuff bit
            assert b != last, f"stuff error after {raw}"
            run, last = 1, b
            continue
        run = run + 1 if b == last else 1
        last = b
        des.append(b)
        if len(des) == 19:
            dlc = int("".join(map(str, des[15:19])), 2)
            need = 19 + 8 * dlc + 15
    if run == 5:                                       # stuff bit after the CRC
        await ClockCycles(dut.clk, bit)
        assert bus.level != last, "missing stuff bit after the CRC"
    await ClockCycles(dut.clk, bit)
    assert bus.level == 1, "CRC delimiter must be recessive"
    await ClockCycles(dut.clk, bit // 2)               # start of the ACK slot
    ident = int("".join(map(str, des[1:12])), 2)
    dlc = int("".join(map(str, des[15:19])), 2)
    data = [int("".join(map(str, des[19 + 8 * i:27 + 8 * i])), 2) for i in range(dlc)]
    crc_ok = can_crc15(des[:19 + 8 * dlc]) == int("".join(map(str, des[19 + 8 * dlc:])), 2)
    if ack and crc_ok:
        bus.model_tx = 0
    await ClockCycles(dut.clk, bit)
    bus.model_tx = 1
    for _ in range(8):                                 # ACK delimiter + EOF: recessive
        await ClockCycles(dut.clk, bit)
        assert bus.level == 1, "ACK delimiter / EOF must be recessive"
    return ident, data, crc_ok


async def can_model_send(dut, bus, ident, data, bit=CAN_BIT, corrupt_crc=False, rate=1.0):
    """A CAN node sending one frame; returns the bus level in the middle of the ACK slot."""
    f = can_model_frame(ident, data)
    if corrupt_crc:
        f[-1] ^= 1
    bits = can_stuff(f) + [1]                          # + CRC delimiter
    step = bit * rate
    t, now = 0.0, 0
    for b in bits:
        bus.model_tx = b
        t += step
        await ClockCycles(dut.clk, int(round(t)) - now)
        now = int(round(t))
    bus.model_tx = 1                                   # ACK slot: sent recessive
    await ClockCycles(dut.clk, int(round(step / 2)))
    ack = bus.level
    await ClockCycles(dut.clk, int(round(step * 10.5)))  # rest of slot, ACK delim, EOF, IFS
    return ack


async def can_setup(dut, prog):
    b = await boot(dut)
    h = b.host
    p = example(prog)
    await h.load(p.words)
    bus = CanBus(dut, b)
    cocotb.start_soon(bus.run())
    common = dict(clkdiv=CAN_BIT / 8, stuff_len=5, stuff_same=True, crc_width=15,
                  crc_poly=0x4599, crc_seed=0, out_shift_right=False, in_shift_right=False)
    if prog == "can_tx.pe":
        await h.configure(0, p, out_base=CAN_TXD, out_count=1, set_base=CAN_TXD, set_count=1,
                          in_base=CAN_RXD, autopull=True, pull_thresh=32, crc_feed_out=True, **common)
    else:
        await h.configure(0, p, in_base=CAN_RXD, set_base=CAN_TXD, set_count=1,
                          autopush=True, push_thresh=32, stuff_path_rx=True, destuff=True,
                          crc_feed_in=True, sync_load=CAN_SYNC_LOAD, **common)
    await h.set_pins(owner_e1=0, open_drain=1 << CAN_TXD)
    await h.start(0)
    return b, h, bus


CAN_SYNC_LOAD = 0x200   # 2 clocks: centres the samples (measured, see can_rx.pe)


@cocotb.test()
async def test_can_tx_frames_with_chip_crc(dut):
    """can_tx.pe sends frames the independent CAN node decodes: stuffing correct (the node
    checks every stuff bit), CRC-15 computed by the chip correct, ACK reported to the host.
    Identifier 0 and all-ones data force long stuffing runs."""
    b, h, bus = await can_setup(dut, "can_tx.pe")
    frames = [(0x123, [0xDE, 0xAD, 0xBE, 0xEF]), (0x000, []), (0x7FF, [0xFF] * 8),
              (0x555, [0x00, 0x0F, 0xF0])]
    for ident, data in frames:
        rx = cocotb.start_soon(can_model_receive(dut, bus))
        await h.push(0, can_tx_words(ident, data))
        got = await rx
        assert got == (ident, data, True), (hex(ident), got)
        for _ in range(200):
            st = await h.status()
            if st["rx"][0]:
                break
        assert [w & 1 for w in await h.pop(0, 1)] == [0], "ACK should be reported"
    # nobody acknowledges: the chip reports it
    rx = cocotb.start_soon(can_model_receive(dut, bus, ack=False))
    await h.push(0, can_tx_words(0x321, [1, 2]))
    await rx
    for _ in range(200):
        if (await h.status())["rx"][0]:
            break
    assert [w & 1 for w in await h.pop(0, 1)] == [1], "missing ACK should be reported"


async def can_read_frame(h):
    """Pop one frame's words from can_rx.pe (the first word says how many there are)."""
    words = []
    for _ in range(400):
        st = await h.status()
        if st["rx"][0]:
            words += await h.pop(0, st["rx"][0])
        if words and len(words) >= can_rx_words_needed(words[0]):
            return words
    raise AssertionError(f"frame not received: {words}")


@cocotb.test()
async def test_can_rx_frames_crc_check_and_ack(dut):
    """can_rx.pe receives frames from the independent CAN node: destuffs them, finds the length
    from the DLC, checks the CRC on chip and drives the ACK slot. A frame with a corrupted CRC
    is not acknowledged and raises event 1."""
    b, h, bus = await can_setup(dut, "can_rx.pe")
    await ClockCycles(dut.clk, 20 * CAN_BIT)           # bus idle
    frames = [(0x123, [0xDE, 0xAD, 0xBE, 0xEF]), (0x000, []), (0x7FF, [0xFF] * 8),
              (0x555, [0x00, 0x0F, 0xF0]), (0x0F0, [0x80])]
    for ident, data in frames:
        ack = await can_model_send(dut, bus, ident, data)
        assert ack == 0, f"chip did not acknowledge {ident:#x}"
        fr = can_rx_frame(await can_read_frame(h))
        assert (fr["ident"], fr["data"]) == (ident, data), (hex(ident), fr)
        assert (await h.status())["events"] == 0
    ack = await can_model_send(dut, bus, 0x2AA, [1, 2, 3], corrupt_crc=True)
    assert ack == 1, "a frame with a bad CRC must not be acknowledged"
    await can_read_frame(h)                            # its words still arrive
    assert (await h.status())["events"] & 2, "CRC error event"



@cocotb.test()
async def test_can_rx_tolerates_sender_clock_error(dut):
    """8-byte frames (the longest) from a sender whose clock is 0.3 % fast and 0.3 % slow:
    the receiver syncs once per frame on SOF, so the error adds up over ~140 bits. Measured
    limits are -0.45 % and +0.35 % (see can_rx.pe)."""
    b, h, bus = await can_setup(dut, "can_rx.pe")
    await ClockCycles(dut.clk, 20 * CAN_BIT)
    for rate in (0.997, 1.003):
        for ident, data in [(0x7FF, [0xFF] * 8), (0x555, [0xA5] * 8)]:
            ack = await can_model_send(dut, bus, ident, data, rate=rate)
            fr = can_rx_frame(await can_read_frame(h))
            assert ack == 0 and (fr["ident"], fr["data"]) == (ident, data), (rate, hex(ident), fr)

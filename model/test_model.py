# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""Reference-model tests: example programs against independent protocol models,
plus one test per rule in docs/isa.md section 11."""

import os
import random
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "sw"))

from pe_asm import assemble  # noqa: E402
from pe_model import System  # noqa: E402

EX = os.path.join(HERE, "..", "sw", "examples")


def setup(src, **cfg):
    """Assemble `src` (text or example name) into engine 0 and enable it."""
    if src.endswith(".pe"):
        src = open(os.path.join(EX, src)).read()
    prog = assemble(src)
    s = System()
    s.load(0, prog.words)
    e = s.engines[0]
    e.cfg.side_count = prog.side_count
    e.cfg.wrap_bottom, e.cfg.wrap_top = prog.wrap_bottom, prog.wrap_top
    for k, v in cfg.items():
        setattr(e.cfg, k, v)
    e.enable()
    return s, e, prog


def pin(v, p):
    return (v >> p) & 1


def run(s, cycles, drive=lambda t, out: 0):
    """Step `cycles` clocks; drive(t, pins_out) returns pins_in. Returns output trace."""
    trace = []
    for t in range(cycles):
        s.step(drive(t, s.pins_out))
        trace.append(s.pins_out)
    return trace


# ----------------------------------------------------------------------------
# independent protocol models
# ----------------------------------------------------------------------------
def uart_decode(levels, bit):
    """Decode 8N1 frames from a per-cycle level list (bit = cycles per bit)."""
    out, t = [], 0
    while t < len(levels) - 10 * bit:
        if t > 0 and levels[t] == 0 and levels[t - 1] == 1:
            mid = t + bit // 2
            assert levels[mid] == 0, f"glitch at {t}"
            v = sum(levels[mid + (i + 1) * bit] << i for i in range(8))
            assert levels[mid + 9 * bit] == 1, f"framing error at {t}"
            out.append(v)
            t = mid + 9 * bit
        t += 1
    return out


def uart_wave(data, bit, gap=3.0, start=20):
    """Per-cycle levels for 8N1 frames. `bit` may be fractional (baud mismatch)."""
    edges = []  # (time, level)
    t = float(start)
    for b in data:
        bits = [0] + [(b >> i) & 1 for i in range(8)] + [1]
        for v in bits:
            edges.append((t, v))
            t += bit
        t += gap * bit
    end = int(t) + 50

    def level(c):
        lv = 1
        for et, v in edges:
            if et <= c:
                lv = v
            else:
                break
        return lv
    return [level(c) for c in range(end)]


def crc_ref(data, width, poly, init, refin, xorout):
    """Bit-serial textbook CRC (Rocksoft model, refout == refin)."""
    crc = init
    top = 1 << (width - 1)
    m = (1 << width) - 1
    for byte in data:
        bits = [(byte >> i) & 1 for i in range(8)] if refin else [(byte >> (7 - i)) & 1 for i in range(8)]
        for b in bits:
            fb = b ^ (1 if crc & top else 0)
            crc = ((crc << 1) & m) ^ (poly if fb else 0)
    if refin:
        crc = int(f"{crc:0{width}b}"[::-1], 2)
    return crc ^ xorout


def refl(v, w):
    return int(f"{v:0{w}b}"[::-1], 2)


# ----------------------------------------------------------------------------
# example programs
# ----------------------------------------------------------------------------
def test_uart_tx_example():
    s, e, _ = setup("uart_tx.pe", clkdiv=2 << 8, out_base=8, set_base=8)  # 16 cycles/bit
    data = [0x55, 0x00, 0xFF, 0xA3, 0x5A]
    for b in data:
        assert e.host_push(b) or True
    out = []
    # keep the 4-deep FIFO fed
    pending = list(data[4:])
    for _ in range(2500):
        if pending and e.host_push(pending[0]):
            pending.pop(0)
        s.step(0)
        out.append(pin(s.pins_out, 8))
    assert uart_decode(out, 16) == data


@pytest.mark.parametrize("mismatch", [1.0, 0.97, 1.03])
def test_uart_rx_example(mismatch):
    """Receiver tolerates +-3 % baud mismatch thanks to WAIT ... sync per byte."""
    rng = random.Random(1)
    data = [0x00, 0xFF, 0x55, 0xAA] + [rng.randrange(256) for _ in range(4)]
    wave = uart_wave(data, 16 * mismatch, gap=0.5)
    s, e, _ = setup("uart_rx.pe", clkdiv=2 << 8, in_base=3, jmp_pin=3)
    got = []
    for t in range(len(wave)):
        s.step(wave[t] << 3)
        v = e.host_pop()
        if v is not None:
            got.append(v >> 24)
    assert got == data
    assert s.events.flags == 0  # no framing errors


def test_uart_rx_framing_error_raises_event():
    wave = uart_wave([0x41], 16)
    stop = 20 + 9 * 16
    wave[stop:stop + 16] = [0] * 16          # break the stop bit
    s, e, _ = setup("uart_rx.pe", clkdiv=2 << 8, in_base=3, jmp_pin=3)
    for lv in wave:
        s.step(lv << 3)
    assert s.events.flags & 1 and s.events.irq & 1
    assert e.host_pop() is None


def test_spi_mode0_loopback():
    s, e, _ = setup("spi_mode0.pe", clkdiv=4 << 8, side_base=0, out_base=1, in_base=2,
                    out_shift_right=False, in_shift_right=False,
                    autopull=True, pull_thresh=8, autopush=True, push_thresh=8)
    data = [0xA5, 0x3C, 0xFF, 0x01]
    for b in data:
        e.host_push(b << 24)
    got, sck = [], []
    for _ in range(4 * 8 * 2 * 2 * 4 + 40):
        mosi = pin(s.pins_out, 1)
        s.step(mosi << 2)                     # MISO wired to MOSI
        sck.append(pin(s.pins_out, 0))
        v = e.host_pop()
        if v is not None:
            got.append(v & 0xFF)
    assert got == data
    rises = sum(1 for a, b in zip(sck, sck[1:]) if a == 0 and b == 1)
    assert rises == 8 * len(data)             # stalls with SCK low once FIFO is empty


def i2c_bus(seq, hold=20):
    """seq of (sda, scl) states, each held `hold` cycles; returns per-cycle pin values."""
    return [(sda | (scl << 1)) for sda, scl in seq for _ in range(hold)]


def test_i2c_monitor_counts_exactly():
    """Exactly one START and one STOP event per transaction (host clears flags)."""
    s, e, _ = setup("i2c_monitor.pe", in_base=0, jmp_pin=0)
    seq = [(1, 1)]
    for _ in range(3):  # three transactions
        seq += [(0, 1), (0, 0)]
        for bit in [1, 1, 0, 1]:
            seq += [(bit, 0), (bit, 1), (bit, 0)]
        seq += [(0, 0), (0, 1), (1, 1), (1, 1)]
    seen = []
    prev = 0
    for v in i2c_bus(seq):
        s.step(v)
        f = s.events.flags & 0b110
        if f & ~prev:
            seen.append("S" if f & ~prev & 2 else "P")
        if f:  # host acknowledges
            for n in (1, 2):
                if f >> n & 1:
                    s.events.clear(n)
        prev = f
    assert seen == ["S", "P"] * 3


# ----------------------------------------------------------------------------
# section 11 rules
# ----------------------------------------------------------------------------
def toggles(trace, p):
    return sum(1 for a, b in zip(trace, trace[1:]) if pin(a, p) != pin(b, p))


def test_fractional_divider_rate():
    s, e, _ = setup("set pins, 1\nset pins, 0", clkdiv=int(2.5 * 256))
    tr = run(s, 1000)
    assert toggles(tr, 0) in (399, 400)       # one instruction per 2.5 cycles


def test_divider_below_one_is_one():
    s, e, _ = setup("set pins, 1\nset pins, 0", clkdiv=0)
    assert toggles(run(s, 100), 0) == 99


def test_delay_counts_ticks():
    s, e, _ = setup("set pins, 1 [3]\nset pins, 0 [3]")
    tr = run(s, 81)
    highs = [pin(v, 0) for v in tr]
    assert highs[:16] == [1] * 4 + [0] * 4 + [1] * 4 + [0] * 4


@pytest.mark.parametrize("phase", range(10))
def test_wait_sync_gives_constant_latency(phase):
    """With sync, input edge -> next instruction latency does not depend on divider phase."""
    src = "wait 1 gpio 5 sync\nset pins, 1\nwait 0 gpio 5\nset pins, 0"
    s, e, _ = setup(src, clkdiv=10 << 8, sync_load=0)
    edge_at = 37 + phase
    tr = run(s, 120, lambda t, o: (1 << 5) if t >= edge_at else 0)
    rise = next(t for t, v in enumerate(tr) if pin(v, 0))
    assert rise - edge_at == 2 + 10              # 2 sync flops + one full divider period


def test_wait_without_sync_latency_varies():
    lat = set()
    for phase in range(10):
        s, e, _ = setup("wait 1 gpio 5\nset pins, 1", clkdiv=10 << 8)
        edge_at = 37 + phase
        tr = run(s, 120, lambda t, o: (1 << 5) if t >= edge_at else 0)
        lat.add(next(t for t, v in enumerate(tr) if pin(v, 0)) - edge_at)
    assert len(lat) > 1


def test_wait_catches_one_cycle_pulse_between_ticks():
    s, e, _ = setup("wait 1 gpio 4\nset x, 9", clkdiv=50 << 8)
    run(s, 300, lambda t, o: (1 << 4) if t == 83 else 0)   # after the first tick (cycle 49)
    assert e.x == 9


def test_already_true_wait_costs_one_tick_at_any_divider():
    for div in (1, 3, 8):
        s, e, _ = setup("set x, 1\nwait 0 gpio 4\nset x, 2\nset x, 3\nwait 1 gpio 15", clkdiv=div << 8)
        ticks = []
        for t in range(10 * div):
            s.step(0)
            ticks.append(e.x)
        # set x,1 / wait / set x,2 / set x,3 : one instruction per tick
        assert ticks[3 * div - 1] == 2 and ticks[4 * div - 1] == 3, (div, ticks)


def test_wait_edge_needs_a_real_edge():
    s, e, _ = setup("wait 1 edge 2\nset x, 1\nwait 1 edge 2\nset x, 2\nwait 0 gpio 0 [0]")
    e.enable(False)
    run(s, 5, lambda t, o: (1 << 2))            # line already high before the engine starts
    e.enable()
    run(s, 30, lambda t, o: (1 << 2))           # stays high: no rising edge
    assert e.x == 0
    run(s, 30, lambda t, o: (1 << 2) if t > 10 else 0)
    assert e.x == 1


def test_timeout_sets_to_and_falls_through():
    src = """
        wait 1 gpio 5 timeout
        jmp to, timed
        set x, 1
        jmp done
    timed:
        set x, 2
    done:
        wait 1 gpio 15
    """
    s, e, _ = setup(src, timeout=6)
    run(s, 50)
    assert e.x == 2 and e.to == 1
    s, e, _ = setup(src, timeout=6)
    run(s, 50, lambda t, o: (1 << 5) if t > 1 else 0)   # seen at cycle 4 (2-flop sync)
    assert e.x == 1 and e.to == 0


def test_events_between_engines_and_pulse():
    s = System()
    p0 = assemble("set x, 0 [5]\nevt set 3\nwait 1 gpio 15").words
    p1 = assemble("wait 1 evt 3\nset y, 7\nwait 1 gpio 15").words
    s.load(0, p0)
    s.load(8, p1)
    e0, e1 = s.engines[0], s.engines[1]
    e1.pc = 8
    e0.enable()
    e1.enable()
    run(s, 20)
    assert e1.y == 7
    assert s.events.flags & 8 == 0              # consumed by the wait
    # pulse is visible for exactly one cycle
    s2 = System()
    s2.load(0, assemble("evt pulse 2\nwait 1 gpio 15").words)
    s2.engines[0].enable()
    vis = []
    for _ in range(6):
        s2.step(0)
        vis.append(s2.events.flags >> 2 & 1)
    assert vis.count(1) == 1


def test_alu_and_flags():
    src = """
        set x, 10
        sub x, 3          ; 7
        cmpeq x, 7
        jmp !z, bad
        add x, -7         ; 0 -> Z
        jmp !z, bad
        set y, 200
        cmplt y, 201
        jmp !z, bad
        and y, 0x0F       ; 200 & 15 = 8
        set x, 1
        jmp done
    bad:
        set x, 99
    done:
        wait 1 gpio 15
    """
    s, e, _ = setup(src)
    run(s, 40)
    assert e.x == 1 and e.y == 8


def test_jmp_xdec_loops_n_plus_one_times():
    s, e, _ = setup("set x, 4\nloop:\nadd y, 1\njmp x--, loop\nwait 1 gpio 15")
    run(s, 40)
    assert e.y == 5 and e.x == 0xFFFFFFFF


def test_autopush_stalls_when_rx_full():
    s, e, _ = setup("in null, 8", autopush=True, push_thresh=8)
    run(s, 40)
    assert len(e.rx_fifo) == 4 and e.isr_count == 0   # stalled before shifting
    e.host_pop()
    run(s, 3)
    assert len(e.rx_fifo) == 4


def test_side_set_driven_while_stalled():
    s, e, _ = setup(".side_set 1\npull block side 1\nnop side 0", side_base=6)
    tr = run(s, 10)
    assert all(pin(v, 6) == 1 for v in tr)


def test_reserved_exec_encodings_are_no_ops():
    """OUT dst 7 acts as NULL and MOV dst 4 does nothing (EXEC removed, decision 6)."""
    out7 = (3 << 20) | (7 << 11) | 8           # out <dst 7>, 8
    mov4 = (5 << 20) | (4 << 11) | (1 << 5)    # mov <dst 4>, x
    s = System()
    s.load(0, [assemble("set x, 9").words[0], out7, mov4] + assemble("set y, 5\nwait 1 gpio 15").words)
    e = s.engines[0]
    e.osr, e.osr_count = 0xAB, 0
    e.enable()
    run(s, 10)
    assert e.pc == 4 and e.x == 9 and e.y == 5 and e.osr == 0 and e.osr_count == 8


def test_mov_status_and_time():
    s, e, _ = setup("mov x, status\nmov y, time\nwait 1 gpio 15")
    e.host_push(1)
    e.host_push(2)
    run(s, 10)
    assert (e.x >> 8) & 15 == 2
    assert e.y == 1                              # second instruction ran at cycle 1


# ----------------------------------------------------------------------------
# CRC, NRZI, bit stuffing
# ----------------------------------------------------------------------------
CHECK = b"123456789"


@pytest.mark.parametrize("name,width,poly,init,refin,xorout,check", [
    ("CRC-5/USB", 5, 0x05, 0x1F, True, 0x1F, 0x19),
    ("CRC-16/USB", 16, 0x8005, 0xFFFF, True, 0xFFFF, 0xB4C8),
    ("CRC-32", 32, 0x04C11DB7, 0xFFFFFFFF, True, 0xFFFFFFFF, 0xCBF43926),
    ("CRC-15/CAN", 15, 0x4599, 0x0000, False, 0x0000, 0x059E),
    ("CRC-8/MAXIM", 8, 0x31, 0x00, True, 0x00, 0xA1),
])
def test_crc_engine_matches_standard_check_values(name, width, poly, init, refin, xorout, check):
    assert crc_ref(CHECK, width, poly, init, refin, xorout) == check, "reference model wrong"
    s, e, _ = setup(".program crc\n    crc reset\n    crc on\n.wrap_target\n    out pins, 1\n.wrap",
                    crc_width=width, crc_poly=refl(poly, width) if refin else poly,
                    crc_reflect=refin, crc_seed=refl(init, width) if refin else init,
                    crc_feed_out=True, autopull=True, pull_thresh=8, out_shift_right=refin)
    pending = list(CHECK)
    for _ in range(200):
        if pending and e.host_push(pending[0] if refin else pending[0] << 24):
            pending.pop(0)
        s.step(0)
    crc = e.crc
    if not refin:
        pass
    assert crc ^ xorout == check, f"{name}: got {crc ^ xorout:#x}"


def usb_encode(bits):
    """Independent USB line encoder: bit stuffing after six 1s, then NRZI (0 toggles)."""
    stuffed, ones = [], 0
    for b in bits:
        stuffed.append(b)
        ones = ones + 1 if b else 0
        if ones == 6:
            stuffed.append(0)
            ones = 0
    level, line = 1, []
    for b in stuffed:
        if b == 0:
            level ^= 1
        line.append(level)
    return line


def test_nrzi_tx_matches_usb_encoder_without_stuffing():
    s, e, _ = setup("out pins, 1", clkdiv=4 << 8, nrzi_tx=True, autopull=True, pull_thresh=8)
    data = [0x80, 0x3C, 0x00, 0xA5]             # no runs of six 1s
    bits = [(b >> i) & 1 for b in data for i in range(8)]
    pending = list(data)
    line = []
    for t in range(4 * len(bits) + 8):
        if pending and e.host_push(pending[0]):
            pending.pop(0)
        s.step(0)
        if t % 4 == 3:
            line.append(pin(s.pins_out, 0))
    assert line[:len(bits)] == usb_encode(bits)


def test_usb_rx_nrzi_decode_and_destuff():
    rng = random.Random(3)
    data = [0xFF, 0xFF, 0x7E, 0xFE] + [rng.randrange(256) for _ in range(8)]
    bits = [(b >> i) & 1 for b in data for i in range(8)]
    line = usb_encode(bits)
    assert len(line) > len(bits)                # stuffing really happened
    s, e, _ = setup("in pins, 1", clkdiv=8 << 8, in_base=0, nrzi_rx=True,
                    stuff_len=6, stuff_path_rx=True, destuff=True,
                    autopush=True, push_thresh=8)
    got = []
    for t in range(8 * len(line) + 20):
        k = t // 8
        s.step(line[k] if k < len(line) else 1)
        v = e.host_pop()
        if v is not None:
            got.append(v >> 24)
    assert got == data


def test_stuff_condition_for_tx_firmware():
    """JMP stuff lets TX firmware insert USB stuff bits; line matches the USB encoder."""
    src = """
    .wrap_target
    top:
        out pins, 1
        jmp stuff, dostuff
        jmp top
    dostuff:
        mov pins, null       ; stuff bit 0 (through NRZI, resets the run counter)
    .wrap
    """
    s, e, _ = setup(src, nrzi_tx=True, stuff_len=6, autopull=True, pull_thresh=8)
    rng = random.Random(5)
    data = [0xFF, 0x0F, 0xFE, 0x7F] + [rng.randrange(256) for _ in range(4)]
    bits = [(b >> i) & 1 for b in data for i in range(8)]
    pending = list(data)
    line = []
    for _ in range(400):
        if pending and e.host_push(pending[0]):
            pending.pop(0)
        w = s.imem[e.pc]
        op, dst = w >> 20, (w >> 11) & 7
        writes_pin = e.dly == 0 and (op == 3 or (op == 5 and dst == 0))
        s.step(0)
        if writes_pin and not (op == 3 and e.pc == 0):  # OUT stalled on empty FIFO
            line.append(e.out_val & 1)
    exp = usb_encode(bits)
    assert len(exp) > len(bits)
    assert line[:len(exp)] == exp


def test_out_diff_drives_complement_on_next_pin():
    """USB-style pair: D+ carries NRZI, D- is always its complement; SET drives both directly."""
    s, e, _ = setup("set pins, 2\nout pins, 1\nout pins, 1\nmov pins, null\nwait 1 gpio 15",
                    nrzi_tx=True, out_diff=True, out_base=4, out_count=2, set_base=4, set_count=2)
    e.osr, e.osr_count = 0b10, 0
    levels = []
    for _ in range(5):
        s.step(0)
        levels.append((pin(e.out_val, 4), pin(e.out_val, 5)))
    assert levels[0] == (0, 1)                       # J (SET, bypasses the coder)
    assert all(dp != dm for dp, dm in levels[1:4])   # always complementary while coding
    assert levels[1] == (1, 0) and levels[2] == (1, 0) and levels[3] == (0, 1)  # 0 toggles, 1 holds


def test_status_reports_isr_bit_count():
    s, e, _ = setup("in null, 5\nin null, 6\nmov x, status\nwait 1 gpio 15")
    run(s, 6)
    assert (e.x >> 18) & 63 == 11

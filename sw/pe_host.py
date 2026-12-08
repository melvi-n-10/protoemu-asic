# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""ProtoEmu host library: builds SPI frames for the chip (docs/host_interface.md).

Transport-agnostic: give it a `xfer(bytes) -> bytes` function that performs one
full-duplex SPI transaction (CS low for the whole frame). Works with a cocotb
driver in simulation, and on the demo board's RP2350 with MicroPython's
machine.SPI (mode 0, <= 5 MHz).

    host = ProtoEmuHost(xfer)
    assert host.read_id() == ProtoEmuHost.ID
    host.load(prog.words, origin=0)
    host.configure(0, prog, clkdiv=6.25, out_base=8, set_base=8)
    host.start(0, prog.origin)
    host.push(0, [0x41, 0x42])
"""

OP_WR, OP_RD, OP_IMEM, OP_PUSH, OP_POP, OP_STAT = 1, 2, 3, 4, 5, 6
GLOBAL = 15

# per-engine registers
R_CTRL, R_CLKDIV, R_EXEC, R_SHIFT, R_PINS, R_CODEC, R_POLY, R_SEED, R_TIMEOUT, R_SYNC, R_DBG = range(11)
# global registers
G_OWNER, G_OPEN_DRAIN, G_EVENTS, G_IRQ, G_IRQ_MASK, G_ID, G_TIME, G_CFG = range(8)


def _b32(v):
    v &= 0xFFFFFFFF
    return bytes([(v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255])


def _u32(b):
    return (b[0] << 24) | (b[1] << 16) | (b[2] << 8) | b[3]


def fixed_16_8(x):
    """Divider value (float or int cycles per tick) -> 16.8 register value."""
    return int(round(float(x) * 256)) & 0xFFFFFF


def pack_config(prog=None, **f):
    """Engine settings (EngineConfig field names) -> {register: value}."""
    g = dict(wrap_bottom=0, wrap_top=31, jmp_pin=0, side_count=0, in_shift_right=True,
             out_shift_right=True, autopush=False, push_thresh=32, autopull=False,
             pull_thresh=32, in_base=0, out_base=0, out_count=1, set_base=0, set_count=1,
             side_base=0, nrzi_tx=False, nrzi_rx=False, nrzi_toggle_on_one=False, out_diff=False,
             stuff_len=0,
             stuff_same=False, stuff_path_rx=False, destuff=False, crc_poly=0, crc_width=16,
             crc_reflect=False, crc_seed=0, crc_feed_out=False, crc_feed_in=False, timeout=0,
             sync_load=0, clkdiv=1)
    if prog is not None:
        g.update(wrap_bottom=prog.wrap_bottom, wrap_top=prog.wrap_top, side_count=prog.side_count)
    for k, v in f.items():
        if k not in g:
            raise KeyError(f"unknown engine setting '{k}'")
        g[k] = v
    t = lambda n: n & 63  # thresholds 1..32
    return {
        R_CLKDIV: fixed_16_8(g["clkdiv"]),
        R_EXEC: g["wrap_bottom"] | g["wrap_top"] << 8 | g["jmp_pin"] << 16 | g["side_count"] << 20,
        R_SHIFT: int(g["in_shift_right"]) | int(g["out_shift_right"]) << 1 | int(g["autopush"]) << 2
        | int(g["autopull"]) << 3 | t(g["push_thresh"]) << 8 | t(g["pull_thresh"]) << 16,
        R_PINS: g["in_base"] | g["out_base"] << 4 | g["out_count"] << 8 | g["set_base"] << 16
        | g["set_count"] << 20 | g["side_base"] << 24,
        R_CODEC: int(g["nrzi_tx"]) | int(g["nrzi_rx"]) << 1 | int(g["nrzi_toggle_on_one"]) << 2
        | int(g["out_diff"]) << 3
        | g["stuff_len"] << 4 | int(g["stuff_same"]) << 8 | int(g["stuff_path_rx"]) << 9
        | int(g["destuff"]) << 10 | int(g["crc_reflect"]) << 16 | int(g["crc_feed_out"]) << 17
        | int(g["crc_feed_in"]) << 18 | g["crc_width"] << 24,
        R_POLY: g["crc_poly"], R_SEED: g["crc_seed"], R_TIMEOUT: g["timeout"],
        R_SYNC: g["sync_load"],
    }


# ---- operations, written once as generators: `reply = yield frame` -----------
def _write_reg(eng, addr, value):
    yield bytes([OP_WR << 4 | eng, addr]) + _b32(value)


def _read_reg(eng, addr):
    r = yield bytes([OP_RD << 4 | eng, addr, 0, 0, 0, 0, 0])
    return _u32(r[3:7])


def _load(words, origin=0):
    data = bytearray([OP_IMEM << 4, origin])
    for w in words:
        data += bytes([(w >> 16) & 255, (w >> 8) & 255, w & 255])
    yield bytes(data)


def _push(eng, values):
    yield bytes([OP_PUSH << 4 | eng]) + b"".join(_b32(v) for v in values)


def _pop(eng, n=1):
    r = yield bytes([OP_POP << 4 | eng, 0]) + bytes(4 * n)
    return [_u32(r[2 + 4 * i: 6 + 4 * i]) for i in range(n)]


def _status():
    r = yield bytes([OP_STAT << 4, 0, 0, 0, 0, 0])
    s = _u32(r[2:6])
    return dict(irq=s >> 24, events=(s >> 16) & 255,
                tx=[s & 7, (s >> 8) & 7], rx=[(s >> 4) & 7, (s >> 12) & 7])


def _configure(eng, prog=None, **settings):
    for addr, v in pack_config(prog, **settings).items():
        yield from _write_reg(eng, addr, v)


def _start(eng, start_pc=0):
    """Restart engine at start_pc and enable it."""
    yield from _write_reg(eng, R_CTRL, (start_pc & 31) << 8 | 0b11)


def _stop(eng):
    yield from _write_reg(eng, R_CTRL, 0)


def _set_pins(owner_e1=0, open_drain=0):
    yield from _write_reg(GLOBAL, G_OWNER, owner_e1)
    yield from _write_reg(GLOBAL, G_OPEN_DRAIN, open_drain)


def _read_id():
    return (yield from _read_reg(GLOBAL, G_ID))


_OPS = dict(write_reg=_write_reg, read_reg=_read_reg, load=_load, push=_push, pop=_pop,
            status=_status, configure=_configure, start=_start, stop=_stop,
            set_pins=_set_pins, read_id=_read_id)


def _run_sync(xfer, gen):
    try:
        frame = next(gen)
        while True:
            frame = gen.send(xfer(frame))
    except StopIteration as e:
        return e.value


async def _run_async(xfer, gen):
    try:
        frame = next(gen)
        while True:
            frame = gen.send(await xfer(frame))
    except StopIteration as e:
        return e.value


class ProtoEmuHost:
    """Blocking host: xfer(bytes) -> bytes (e.g. MicroPython machine.SPI + CS pin)."""
    ID = 0x50454D32  # "PEM2"

    def __init__(self, xfer):
        self.xfer = xfer

    def __getattr__(self, name):
        op = _OPS[name]
        return lambda *a, **k: _run_sync(self.xfer, op(*a, **k))


class AsyncProtoEmuHost(ProtoEmuHost):
    """Same API with `await`: async xfer(bytes) -> bytes (cocotb driver)."""

    def __getattr__(self, name):
        op = _OPS[name]
        return lambda *a, **k: _run_async(self.xfer, op(*a, **k))


# ---- I2C controller helpers (sw/examples/i2c_controller.pe) -------------------
I2C_START, I2C_STOP, I2C_RSTART = 1 << 30, 2 << 30, 3 << 30


def i2c_write_byte(b):
    """TX word: send b, then release SDA for the target's ACK."""
    return ((b & 0xFF) << 1 | 1) << 21


def i2c_read_byte(nack=False):
    """TX word: release SDA for 8 data bits, then send ACK (or NACK for the last byte)."""
    return (0xFF << 1 | int(nack)) << 21


def i2c_result(word):
    """RX word -> (byte, acked)."""
    return (word >> 1) & 0xFF, (word & 1) == 0


# ---- I2C target helpers (sw/examples/i2c_target.pe) ---------------------------
def i2c_target_read_words(data):
    """TX words for one read transaction: frame = [ACK slot][8 data bits], MSB first.
    The first frame's slot is 0 (the target ACKs its address); later slots are 1 (release
    SDA while the controller ACKs the previous byte)."""
    return [((0 if i == 0 else 1) << 31) | ((b & 0xFF) << 23) for i, b in enumerate(data)]


def i2c_target_written(words):
    """RX words -> bytes the controller wrote."""
    return [w & 0xFF for w in words]


# ---- USB low-speed helpers (sw/examples/usb_ls_tx.pe, usb_ls_rx.pe) ---------
USB_SYNC = 0x80
PID_OUT, PID_IN, PID_SETUP, PID_DATA0, PID_DATA1, PID_ACK, PID_NAK = (
    0x1, 0x9, 0xD, 0x3, 0xB, 0x2, 0xA)


def usb_pid(pid):
    """PID byte: 4-bit PID and its complement."""
    return (pid & 15) | ((~pid & 15) << 4)


def usb_crc5(value, nbits=11):
    """USB CRC5 over `nbits` LSB-first bits (token address + endpoint)."""
    crc = 0x1F
    for i in range(nbits):
        b = (value >> i) & 1
        crc = ((crc >> 1) ^ 0x14) if ((crc ^ b) & 1) else (crc >> 1)
    return crc ^ 0x1F


def usb_crc16(data):
    """USB CRC16 over bytes, LSB first; append as two bytes, low byte first."""
    crc = 0xFFFF
    for byte in data:
        for i in range(8):
            b = (byte >> i) & 1
            crc = ((crc >> 1) ^ 0xA001) if ((crc ^ b) & 1) else (crc >> 1)
    return crc ^ 0xFFFF


def usb_data_packet(pid, payload):
    crc = usb_crc16(payload)
    return [USB_SYNC, usb_pid(pid)] + list(payload) + [crc & 255, crc >> 8]


def usb_token_packet(pid, addr, endp):
    v = (addr & 0x7F) | ((endp & 15) << 7)
    v |= usb_crc5(v) << 11
    return [USB_SYNC, usb_pid(pid), v & 255, v >> 8]


def usb_tx_words(packet):
    """TX FIFO words for usb_ls_tx.pe: [bits - 1, packet bytes packed little-endian]."""
    words = [8 * len(packet) - 1]
    for i in range(0, len(packet), 4):
        words.append(sum(b << (8 * k) for k, b in enumerate(packet[i:i + 4])))
    return words


def usb_rx_bytes(words):
    """RX FIFO words of one packet (full words, partial word, STATUS) -> PID, data, CRC."""
    *data, partial, status = words
    nbits = (status >> 18) & 63
    out = []
    for w in data:
        out += [(w >> (8 * k)) & 255 for k in range(4)]
    tail = partial >> (32 - nbits) if nbits else 0
    out += [(tail >> (8 * k)) & 255 for k in range(nbits // 8)]
    return out


# ---- WS2812, JTAG, PS/2 helpers ------------------------------------------------
def ws2812_words(colors):
    """(r, g, b) tuples -> TX words for ws2812.pe (GRB order, MSB first, in [31:8])."""
    return [((g & 255) << 24) | ((r & 255) << 16) | ((b & 255) << 8) for r, g, b in colors]


def jtag_words(tms, tdi):
    """Bit lists (one entry per TCK) -> TX words for jtag.pe, 16 TCK cycles per word.
    Pads with TMS = previous value and TDI = 0 to a multiple of 16."""
    n = len(tms)
    pad = (-n) % 16
    tms = list(tms) + [tms[-1] if tms else 0] * pad
    tdi = list(tdi) + [0] * pad
    words = []
    for i in range(0, len(tms), 16):
        w = 0
        for k in range(16):
            w |= (tdi[i + k] & 1) << (2 * k) | (tms[i + k] & 1) << (2 * k + 1)
        words.append(w)
    return words


def jtag_tdo(words, n):
    """RX words from jtag.pe (autopush 16, shift right) -> first n TDO bits."""
    bits = []
    for w in words:
        bits += [(w >> (16 + k)) & 1 for k in range(16)]
    return bits[:n]


def ps2_decode(word):
    """RX word from ps2_host_rx.pe -> (byte, ok): checks start = 0, odd parity, stop = 1."""
    bits = [(word >> (21 + k)) & 1 for k in range(11)]
    byte = sum(bits[1 + k] << k for k in range(8))
    ok = bits[0] == 0 and bits[10] == 1 and (sum(bits[1:10]) % 2 == 1)
    return byte, ok


# ---- CAN helpers (sw/examples/can_tx.pe, can_rx.pe) ----------------------------
# The chip stuffs the frame, computes and checks the CRC-15 and handles the ACK slot; the
# host only packs and unpacks the frame fields.
def can_frame_bits(ident, data, rtr=False):
    """SOF .. end of the data field of a CAN 2.0A frame (11-bit identifier), unstuffed."""
    if not 0 <= ident < 2048 or len(data) > 8:
        raise ValueError("11-bit identifier and at most 8 data bytes")
    dlc = len(data)
    bits = [0] + [(ident >> i) & 1 for i in range(10, -1, -1)] + [int(rtr), 0, 0]
    bits += [(dlc >> i) & 1 for i in range(3, -1, -1)]
    for b in data:
        bits += [(b >> i) & 1 for i in range(7, -1, -1)]
    return bits


def can_tx_words(ident, data, rtr=False):
    """TX words for can_tx.pe: [frame bits - 1, frame bits MSB first in 32-bit words]."""
    bits = can_frame_bits(ident, data, rtr)
    words = [len(bits) - 1]
    for i in range(0, len(bits), 32):
        chunk = bits[i:i + 32]
        w = 0
        for b in chunk:
            w = (w << 1) | b
        words.append(w << (32 - len(chunk)))
    return words


def can_rx_words_needed(first_word):
    """How many RX words can_rx.pe pushes for the frame whose first word this is."""
    dlc = (first_word >> 14) & 15
    return (8 * dlc + 33 + 31) // 32


def can_rx_frame(words):
    """RX words from can_rx.pe -> dict(ident, rtr, dlc, data, crc). The words hold the frame
    from the identifier to the end of the CRC (SOF dropped), destuffed, MSB first; the last
    word holds the remaining bits in its low end."""
    dlc = (words[0] >> 14) & 15
    n = 8 * dlc + 33
    bits = []
    for w in words[:n // 32]:
        bits += [(w >> i) & 1 for i in range(31, -1, -1)]
    rem = n % 32
    if rem:
        bits += [(words[n // 32] >> i) & 1 for i in range(rem - 1, -1, -1)]

    def num(lo, k):
        v = 0
        for b in bits[lo:lo + k]:
            v = (v << 1) | b
        return v
    return dict(ident=num(0, 11), rtr=bits[11], dlc=dlc,
                data=[num(18 + 8 * i, 8) for i in range(dlc)], crc=num(18 + 8 * dlc, 15))

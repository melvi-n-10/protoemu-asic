# SPDX-FileCopyrightText: © 2026 Melvin Biju
# SPDX-License-Identifier: Apache-2.0
"""Assembler tests: known encodings, round trip through the disassembler, errors."""

import glob
import os
import random

import pytest

from pe_asm import AsmError, assemble, disassemble

HERE = os.path.dirname(__file__)


def enc(line, side_set=0):
    hdr = f".side_set {side_set}\n" if side_set else ""
    return assemble(hdr + line).words[0]


# Hand-computed encodings from docs/isa.md section 3/4
@pytest.mark.parametrize("line,word", [
    ("jmp 5",                0x000005),
    ("jmp x--, 3",           (0 << 20) | (2 << 10) | 3),
    ("jmp evt 6, 1",         (12 << 10) | (6 << 6) | 1),
    ("wait 0 pin 0 sync",    (1 << 20) | (0 << 13) | (1 << 10) | (1 << 8)),
    ("wait 1 edge 2 timeout", (1 << 20) | (1 << 13) | (3 << 10) | (1 << 9) | 2),
    ("wait 1 pattern 3, 2",  (1 << 20) | (1 << 13) | (4 << 10) | 0x32),
    ("in pins, 32",          (2 << 20) | (0 << 11) | 0),
    ("out pindirs, 4 [3]",   (3 << 20) | (3 << 14) | (4 << 11) | 4),
    ("pull",                 (4 << 20) | (1 << 13) | (1 << 11)),
    ("push iffull noblock",  (4 << 20) | (1 << 12)),
    ("mov x, ~crc",          (5 << 20) | (1 << 11) | (1 << 9) | (7 << 5)),
    ("mov isr, ::osr",       (5 << 20) | (6 << 11) | (2 << 9) | (6 << 5)),
    ("set pins, 255 [63]",   (6 << 20) | (63 << 14) | 255),
    ("sub y, 1",             (7 << 20) | (1 << 13) | 0x3FF),
    ("cmplt x, 1000",        (7 << 20) | (2 << 10) | 1000),
    ("evt pulse 7 irq",      (8 << 20) | (2 << 12) | 8 | 7),
    ("crc on",               (9 << 20) | (1 << 12)),
])
def test_known_encodings(line, word):
    assert enc(line) == word, f"{line}: {enc(line):06x} != {word:06x}"


def test_side_set_and_delay_share_field():
    w = enc("out pins, 1 side 1 [31]", side_set=1)
    assert (w >> 14) & 0x3F == (1 << 5) | 31
    with pytest.raises(AsmError):
        enc("out pins, 1 side 1 [32]", side_set=1)  # only 5 delay bits left


@pytest.mark.parametrize("path", sorted(glob.glob(os.path.join(HERE, "examples", "*.pe"))))
def test_examples_assemble_and_round_trip(path):
    prog = assemble(open(path).read())
    assert 0 < len(prog.words) <= 32
    for w in prog.words:
        text = disassemble(w, prog.side_count)
        assert enc(text, prog.side_count) == w, text


def test_random_round_trip():
    """Every valid instruction text re-encodes to the same word."""
    rng = random.Random(7)
    lines = []
    for _ in range(2000):
        lines.append(rng.choice([
            f"jmp {rng.choice(['', '!x, ', 'x--, ', '!y, ', 'y--, ', 'x!=y, ', 'pin, ', '!pin, ', '!osre, ', 'rx, ', 'z, ', '!z, ', 'to, ', 'stuff, ', 'txe, '])}{rng.randrange(32)}",
            f"jmp evt {rng.randrange(8)}, {rng.randrange(32)}",
            f"wait {rng.randrange(2)} {rng.choice(['gpio', 'pin', 'edge'])} {rng.randrange(16)}{rng.choice(['', ' timeout', ' sync', ' timeout sync'])}",
            f"wait {rng.randrange(2)} evt {rng.randrange(8)}",
            f"in {rng.choice(['pins', 'x', 'y', 'null', 'isr', 'osr'])}, {rng.randint(1, 32)}",
            f"out {rng.choice(['pins', 'x', 'y', 'null', 'pindirs', 'pc', 'isr'])}, {rng.randint(1, 32)}",
            f"mov {rng.choice(['pins', 'x', 'pindirs', 'pc', 'isr', 'osr'])}, {rng.choice(['', '~', '::'])}{rng.choice(['pins', 'x', 'y', 'null', 'status', 'isr', 'osr', 'crc', 'time'])}",
            f"set {rng.choice(['pins', 'x', 'y', 'pindirs'])}, {rng.randrange(256)}",
            f"add {rng.choice('xy')}, {rng.randint(-512, 511)}",
            f"cmplt {rng.choice('xy')}, {rng.randrange(1024)}",
            f"evt {rng.choice(['set', 'clr', 'pulse'])} {rng.randrange(8)}{rng.choice(['', ' irq'])}",
            f"crc {rng.choice(['reset', 'on', 'off'])}",
            "nop", "push", "pull ifempty noblock",
        ]) + rng.choice(["", f" [{rng.randrange(64)}]"]))
    for line in lines:
        w = enc(line)
        assert enc(disassemble(w)) == w, (line, disassemble(w))


@pytest.mark.parametrize("bad", [
    "jmp nowhere", "jmp 32", "set x, 256", "in pins, 0", "in pins, 33",
    "wait 2 pin 0", "wait 1 evt 8", "wait 1 pattern 1, 2", "add x, 512",
    "frob x", "out pins, 1 side 1", "evt set 8", "jmp evt 9, 0",
    "out exec, 32", "mov exec, x",          # EXEC was removed (isa.md decision 6)
])
def test_errors(bad):
    with pytest.raises(AsmError):
        assemble(bad)


def test_program_too_long():
    with pytest.raises(AsmError):
        assemble("nop\n" * 33)


def test_labels_and_wrap():
    p = assemble(open(os.path.join(HERE, "examples", "uart_rx.pe")).read())
    assert p.labels["start"] == 1 and p.labels["bit"] == 3
    assert p.wrap_bottom == 1 and p.wrap_top == len(p.words) - 1


def test_origin_offsets_labels_and_wrap():
    src = open(os.path.join(HERE, "examples", "uart_rx.pe")).read()
    p0, p8 = assemble(src), assemble(src, origin=8)
    assert p8.labels["start"] == p0.labels["start"] + 8
    assert (p8.wrap_bottom, p8.wrap_top) == (p0.wrap_bottom + 8, p0.wrap_top + 8)
    jmp_start = [w for w in p8.words if w >> 20 == 0 and (w >> 10) & 15 == 0]
    assert jmp_start and all((w & 31) == p8.labels["start"] for w in jmp_start)
    with pytest.raises(AsmError):
        assemble("nop\n" * 10, origin=25)


def test_defines_override_and_expressions():
    src = ".define ADDR 0x50\ncmpeq x, ADDR * 2 + 1\nset y, (ADDR >> 4) - 1"
    p = assemble(src)
    assert disassemble(p.words[0]) == "cmpeq x, 161" and disassemble(p.words[1]) == "set y, 4"
    p = assemble(src, defines={"ADDR": 0x3C})
    assert disassemble(p.words[0]) == "cmpeq x, 121"
    with pytest.raises(AsmError):
        assemble("set x, __import__('os')")

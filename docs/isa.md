# ProtoEmu instruction set (v0.2)

Status: **v0.2, approved 2026-12-01** (4 engines × 32 words, 24-bit format, stretch goals USB LS then CAN). Nothing here is implemented yet. Once approved, the Python reference
model (`model/`) and the assembler (`sw/`) are written from this document, and the RTL is
then checked against the model.

## 1. Execution model

- ProtoEmu has **2 engines** (E0, E1; a third if area allows, see section 10). Each engine is a small state machine that runs
  its own program from a shared **32-word instruction memory**.
- Each engine has a **fractional clock divider** (16.8 format). An engine executes at
  most one instruction per divider *tick*. Divider = 1.0 means one instruction per
  system clock (40 MHz → 25 ns resolution).
- Every instruction takes **1 tick**, plus an optional **delay** of 0 to 63 extra ticks
  encoded in the instruction. `WAIT`, blocking `PUSH`/`PULL` and stalled `OUT`/`IN`
  (autopush/autopull) hold the engine until their condition is met, then the delay runs.
- **Exception, for clock recovery:** a `WAIT` with the `sync` flag polls its condition on
  *every system clock*, not just on ticks. When it completes, the engine's divider phase
  is reloaded from `SYNC_LOAD`. This puts the following ticks at a fixed offset from the
  edge that was just seen, so sampling lands mid-bit (UART RX, USB, CAN).
- **Program wrap:** when the PC passes `WRAP_TOP` it returns to `WRAP_BOTTOM` at no cost,
  so loops need no closing `JMP`.

## 2. Engine state

| State | Width | Notes |
|---|---|---|
| `PC` | 5 | |
| `X`, `Y` | 32 each | scratch registers / loop counters |
| `ISR`, `OSR` | 32 each | input and output shift registers, each with a shift count |
| `Z` | 1 | set by `ALU` compares |
| `TO` | 1 | set when the last `WAIT` ended by timeout |
| TX FIFO, RX FIFO | 4 × 32 each | (joining was dropped for area, decision 5) |
| `CRC` | 32 | programmable CRC engine (section 6) |
| `RUN` | 1 | length of the current run of identical line bits, for bit stuffing (section 7) |

## 3. Instruction format (24 bits)

```
 23    20 19        14 13                                   0
+--------+------------+--------------------------------------+
| opcode | delay/side |            operands (14 bits)        |
+--------+------------+--------------------------------------+
```

**delay/side field (6 bits):** the top `SIDE_COUNT` bits (0 to 3, set per engine) drive
the side-set pins *during* this instruction. The remaining bits are the delay in ticks.
Example: `SIDE_COUNT = 1` gives 1 side-set bit and a delay of up to 31.

## 4. Instructions

| Op | Mnemonic | Operands (bits 13:0) | What it does |
|---|---|---|---|
| 0 | `JMP cond, target` | cond[13:10] arg[9:6] addr[4:0] (bit 5 reserved, 0) | Jump if the condition holds (table below). |
| 1 | `WAIT pol, src, idx [timeout] [sync]` | pol[13] src[12:10] timeout[9] sync[8] arg[7:0] | Stall until the source condition equals `pol`. |
| 2 | `IN src, n` | src[13:11] n[4:0] | Shift `n` bits (1 to 32) from `src` into ISR. |
| 3 | `OUT dst, n` | dst[13:11] n[4:0] | Shift `n` bits out of OSR into `dst`. |
| 4 | `PUSH` / `PULL` | dir[13] ifcond[12] block[11] | ISR → RX FIFO, or TX FIFO → OSR. |
| 5 | `MOV dst, op src` | dst[13:11] op[10:9] src[8:5] | Copy with optional invert or bit-reverse. |
| 6 | `SET dst, imm` | dst[13:11] imm[7:0] | Load an 8-bit immediate. |
| 7 | `ALU dst, op, imm` | dst[13] op[12:10] imm[9:0] | Arithmetic on X or Y with a signed 10-bit immediate. |
| 8 | `EVT op, n` | op[13:12] irq[3] n[2:0] | Set, clear or pulse one of 8 shared event flags. |
| 9 | `CRC op` | op[13:12] | Reset the CRC to its seed, or enable / pause bit feeding. |
| 10–15 | reserved | | Executes as NOP; the assembler rejects these opcodes. |

### `JMP` conditions

| cond | Meaning | cond | Meaning |
|---|---|---|---|
| 0 | always | 8 | OSR not empty |
| 1 | `X == 0` | 9 | RX FIFO not empty |
| 2 | `X != 0`, then `X--` | 10 | `Z` set |
| 3 | `Y == 0` | 11 | `Z` clear |
| 4 | `Y != 0`, then `Y--` | 12 | event `arg` set (and clear it) |
| 5 | `X != Y` | 13 | `TO` set (last `WAIT` timed out) |
| 6 | `JMP_PIN` high | 14 | `RUN == STUFF_LEN` (a stuff bit is due) |
| 7 | `JMP_PIN` low | 15 | TX FIFO empty |

### `WAIT` sources

| src | Meaning | arg |
|---|---|---|
| 0 | absolute pin level | pin number 0–15 |
| 1 | pin level, relative to `IN_BASE` | offset 0–15 |
| 2 | event flag (a `WAIT 1` consumes, i.e. clears, the flag) | event 0–7 |
| 3 | **edge** on a relative pin (`pol` 1 = rising, 0 = falling) | offset 0–15 |
| 4 | **pin pattern**: `(pins[IN_BASE+3:IN_BASE] & mask) == match` | mask[7:4], match[3:0] |
| 5–7 | reserved | |

- **`timeout`:** the wait gives up after `TIMEOUT` ticks (a per-engine register) and sets
  `TO`, so firmware can recover from a stuck bus (I2C clock stretching, missing ACK).
- **`sync`:** see section 1.

### `IN` sources, `OUT` destinations, `MOV`, `SET`

| field | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
|---|---|---|---|---|---|---|---|---|
| `IN` src | PINS | X | Y | NULL | ISR | OSR | — | — |
| `OUT` dst | PINS | X | Y | NULL | PINDIRS | PC | ISR | (reserved, = NULL) |
| `MOV` dst | PINS | X | Y | PINDIRS | (reserved, no effect) | PC | ISR | OSR |
| `SET` dst | PINS | X | Y | PINDIRS | — | — | — | — |

`MOV` sources (4 bits): `PINS, X, Y, NULL, STATUS, ISR, OSR, CRC, TIME` (TIME is the
free-running 32-bit cycle counter, for timestamps). `MOV` ops: none, invert (`~`),
bit-reverse (`::`). Invert covers the final XOR of CRC-16 and CRC-32.

### `ALU` ops

`ADD` (signed imm), `CMPEQ` (Z = dst == sign-extended imm), `CMPLT` (Z = dst < imm,
unsigned, zero-extended), `AND` (dst &= imm, zero-extended). `ADD` and `AND` write X or Y and
set `Z` when the result is 0; the compares only set `Z`.

## 5. Pins

Protocols use 16 logical pins `P0` to `P15`, mapped onto the Tiny Tapeout pads:

| Logical pin | Input from | Output to | Notes |
|---|---|---|---|
| P0–P7 | `uio_in[0..7]` | `uio_out[0..7]` | true bidirectional; push-pull or **open-drain** per pin (I2C, 1-Wire) |
| P8–P12 | `ui_in[0..4]` | `uo_out[0..4]` | **split pins**: separate input and output pads, for external transceivers (CAN, RS-485, USB PHY) |
| P13–P14 | — (read 0) | `uo_out[5..6]` | output only |
| P15 | — (read 0) | — | reserved |

Host SPI link (fixed): `ui_in[7]` CS_N, `ui_in[6]` SCK, `ui_in[5]` MOSI, `uo_out[7]` MISO.

**Pin ownership:** each output pin has a 2-bit owner register naming which engine drives
it. This avoids two engines fighting over a pin, and lets one engine's line coder
(section 7) drive its data pin. Each engine sees pins through its own `IN_BASE`,
`OUT_BASE / OUT_COUNT`, `SET_BASE / SET_COUNT`, `SIDE_BASE / SIDE_COUNT` and `JMP_PIN`.
Inputs pass through 2-flop synchronizers (2 cycles of latency, documented and
modelled). Synchronizers reset to 0, so firmware for an idle-high line must wait for
it to read 1 before looking for a falling edge (found by the reference model, see `uart_rx.pe`).

## 6. CRC engine (per engine)

Fed one bit at a time by bits leaving OSR towards pins and/or bits entering ISR from pins
(`CRC_CFG.feed`). Only 1-bit `OUT PINS, 1` and `IN PINS, 1` feed the CRC (protocols with a CRC
move one bit per instruction anyway, and this keeps the CRC logic to one bit per cycle). Programmable polynomial (up to 32 bits), width, seed and bit order (normal
or reflected). Read the result with `MOV X, CRC` or `MOV X, ~CRC`. One engine covers
USB CRC5 and CRC16, Ethernet CRC32, CAN CRC15 and Dallas CRC8 with no extra firmware cost.

**Limit found while writing the USB firmware.** The CRC itself costs nothing per bit, but
switching from data bits to CRC bits at the end of a packet does. At 4 ticks per bit,
`usb_ls_tx.pe` uses every tick (send, stuffing check, count, loop), so the 1–2 instructions
needed to load the CRC into OSR would stretch one bit by 25–50 %. Checking the CRC on receive
fits in time but adds about 7 instructions, and TX plus RX then exceed the 32-word memory.
The USB examples therefore leave the CRC to the host (`usb_crc5`/`usb_crc16` in
`sw/pe_host.py`). A future version could let `OUT` draw from the CRC register directly, or
give each engine its own instruction memory.

CAN, at 8 ticks per bit, has the spare ticks: `can_tx.pe` appends the CRC the chip computed
and `can_rx.pe` checks the received CRC on chip, both with this unit.

## 7. Line-coding helpers (per engine)

- **NRZI encode and decode** on the engine's data pin (`OUT_BASE` bit 0 for output,
  `IN_BASE` bit 0 for input). The convention is selectable: toggle on 0 (USB) or toggle
  on 1.
- **Bit-stuff detection:** the `RUN` counter tracks identical consecutive line bits
  (or only 1s, configurable). When it reaches `STUFF_LEN`, `JMP` condition 14 is true. The
  firmware then sends or skips the stuff bit. Doing this in firmware keeps it flexible:
  USB (6 ones), CAN (5 identical bits) and HDLC (5 ones) all use the same hardware.
- **Differential output** (`CODEC.out_diff`): `OUT PINS` / `MOV PINS` also drive `OUT_BASE+1`
  with the complement of the coded bit 0, e.g. USB D− = NOT D+ while D+ carries NRZI data.
  `SET PINS` writes both pins directly (for SE0 and J/K idle states).
- **Manchester** (10BASE-T, DALI, RC5 IR) is done in firmware with edge `WAIT ... sync`
  for decoding, and side-set for encoding.

## 8. What is different from RP2040 PIO

| Feature | RP2040 PIO | ProtoEmu |
|---|---|---|
| Waiting for an edge | needs two waits | `WAIT` on edge, one instruction |
| Multi-pin conditions (I2C START/STOP) | several instructions, racy | `WAIT` pin pattern, mask and match |
| Timeouts | none, so a stuck bus hangs the engine | per-engine `TIMEOUT` + `TO` flag |
| Clock recovery | firmware can't move the divider phase | `WAIT ... sync` realigns the divider to the edge |
| Arithmetic | decrement and compare only | `ALU`: add, compare to immediate, AND |
| CRC | CPU computes it | hardware CRC fed straight from the shift path |
| NRZI and bit stuffing | firmware only, too slow for USB | NRZI coder + stuff-due condition |
| Timestamps | none | `MOV x, TIME` (logic-analyzer and capture modes) |
| Pin contention | highest engine wins silently | explicit per-pin owner |

## 9. Example programs (sketch syntax)

**UART TX, 8N1** (divider = 8 ticks per bit):

```
    pull block            ; wait for a byte from the host
    set x, 7
    set pins, 0 [7]       ; start bit, 8 ticks
bit:
    out pins, 1 [6]       ; data bit, LSB first
    jmp x--, bit          ;   7 + 1 = 8 ticks per bit
    set pins, 1 [7]       ; stop bit
```

**UART RX** (divider = 8 ticks per bit; the edge wait realigns timing every byte):

```
    wait 1 pin 0          ; synchronizers reset to 0: wait for the idle line first
start:
    wait 0 pin 0 sync     ; falling edge of the start bit, divider realigned
    set x, 7 [10]         ; skip to the middle of data bit 0 (about 1.5 bits)
bit:
    in pins, 1 [6]
    jmp x--, bit
    jmp !pin, frame_err   ; stop bit must be high
    push
    jmp start
frame_err:
    evt set, 0            ; tell the host
```

**I2C START detection** (IN_BASE bit 0 = SDA, bit 1 = SCL):

```
    wait 1 pattern 0b11, 0b11   ; bus idle: SCL = 1, SDA = 1
    wait 1 pattern 0b11, 0b10   ; START: SDA falls while SCL stays high
```

**SPI mode 0 controller** (side-set = SCK, autopush/autopull at 8 bits):

```
.side_set 1
    out pins, 1   side 0 [1]    ; MOSI changes while SCK is low
    in  pins, 1   side 1 [1]    ; sample MISO on the rising edge
```

## 10. Decisions (2026-12-01)

1. **4 engines × 32 words** of shared instruction memory (3.8K cells instead of 7.7K for 64).
   The JMP address field keeps 6 bits so a 64-word memory stays possible without an ISA change.
2. **24-bit instructions** as specified above.
3. Stretch goals: **USB low speed first, then CAN**. 10BASE-T is dropped.
4. **(M3, 2026-12-01) 2 engines, not 4.** The synthesized engine is ~7.9K cells, so 4 do not fit
   (`architecture.md` §7). The ISA is unchanged; the third engine is the target if the M6 area
   pass gets the engine to about 5K cells. Event flags, pin owner bits and the host map keep room
   for 4 engines so nothing else changes if engines are added back.
5. **(M4) No FIFO joining.** Each engine has a fixed 4-deep TX and RX FIFO.
6. **(2026-12-02) EXEC removed.** `OUT EXEC` / `MOV EXEC` (run a data word as the next
   instruction) were used by no program or host feature, cost 487 cells and 48 flops, and the
   EXEC select was the start of every failing path in the first layout's slow corner. Their
   encodings (`OUT` dst 7, `MOV` dst 4) are reserved: `OUT` dst 7 behaves like `NULL`,
   `MOV` dst 4 does nothing. The assembler rejects `exec`.
7. **(2026-12-02) USB support additions.** `CODEC.out_diff` (bit 3) drives `OUT_BASE+1` with the
   complement of the coded bit (USB D−), and STATUS[23:18] reports the ISR bit count so a
   receiver can hand the host a partial final word. Both are cheap and covered by the engine
   differential test.

## 11. Cycle-level semantics (contract between RTL and the Python model)

All times are in system clock cycles. `model/pe_model.py` implements exactly this.

1. **Divider.** Each engine has a 24-bit phase accumulator `acc` (16.8 format), cleared on
   enable or restart. Every cycle: `acc += 1.0`; if `acc >= CLKDIV` the cycle is a *tick* and
   `acc -= CLKDIV`. A `CLKDIV` below 1.0 is treated as 1.0.
2. **Delay.** After an instruction completes with delay `d`, the engine skips `d` ticks, then
   evaluates the next instruction on the following tick.
3. **Evaluation.** With no delay pending, the current instruction is evaluated on every tick,
   so every instruction, including a `WAIT` whose condition is already true, costs at least one
   tick whatever the divider. Once a `WAIT` has stalled, it is also re-evaluated on every
   non-tick cycle, so pulses and edges are caught within one clock and `sync` aligns to the edge
   exactly. A stalled instruction leaves the PC unchanged and does not start its delay.
   (Changed in M4: an earlier rule let an already-true WAIT finish between ticks, which made
   it cost 0 or 1 ticks depending on the divider; found by the I2C 100 kHz timing test.)
4. **Side-set** is driven on every cycle on which the instruction is evaluated, including
   stalled ones. Side-set wins over `OUT`/`SET`/`MOV` on the same pin.
5. **WAIT.**
   - Edge sources compare this cycle's synchronized pin with the previous cycle's.
   - With `sync`, completion also sets `acc = SYNC_LOAD`.
   - With `timeout` and `TIMEOUT != 0`, a counter starts at the first evaluation and counts
     ticks; reaching `TIMEOUT` completes the wait with `TO = 1`. Otherwise `TO = 0` on completion.
6. **Events** are registered. Changes from `EVT`, and clears from a consuming `WAIT` or `JMP evt`,
   become visible on the next cycle. `EVT pulse` makes the flag visible for exactly one cycle.
   The `irq` bit also sets the matching bit in the host-visible IRQ register (cleared by the host).
7. **Autopull.** `OUT` with autopull, when `osr_count >= PULL_THRESH`: if the TX FIFO is empty the
   instruction stalls; otherwise OSR is refilled and the shift happens in the same cycle.
8. **Autopush.** `IN` with autopush stalls if `isr_count + n >= PUSH_THRESH` and the RX FIFO is
   full. Otherwise it shifts, and if the count reaches the threshold it pushes in the same cycle.
9. **PUSH / PULL.** A blocking push or pull stalls on a full or empty FIFO. A non-blocking push to a
   full FIFO drops the data. A non-blocking pull from an empty FIFO copies X into OSR. Either way
   the shift count is reset. `iffull`/`ifempty` make the instruction a no-op unless the threshold
   is reached.
10. **Pins written by OUT and MOV.** `OUT PINS` and `MOV PINS` write `OUT_COUNT` pins from
    `OUT_BASE`. Bit 0 goes through the line coder (NRZI if enabled) and the bit-stuff run counter
    (if `STUFF_PATH = tx`). `SET PINS` bypasses the coder and sets the NRZI level directly (for
    SE0 or idle states).
11. **IN PINS** reads 16 pins rotated so `IN_BASE` is bit 0. Bit 0 is NRZI-decoded if enabled, and
    updates the run counter if `STUFF_PATH = rx`. With `DESTUFF` set, a bit read while
    `RUN == STUFF_LEN` is dropped: no shift into ISR, no CRC feed.
12. **Run counter.** Mode *ones*: a 1 adds one and a 0 clears it. Mode *same*: a bit equal to the
    previous bit adds one, otherwise the count restarts at 1. It saturates at 15.
13. **STATUS** (for `MOV x, STATUS`): bits 7:0 event flags, 11:8 TX FIFO level, 15:12 RX FIFO
    level, 16 `Z`, 17 `TO`, 23:18 ISR bit count (0–32; lets a receiver report a partial word).
    Other bits are 0.
14. **JMP.** `X--` and `Y--` test before decrementing and always decrement. `JMP evt n` consumes
    the flag when it jumps.
15. **Reserved destinations.** `OUT` dst 7 shifts OSR like `NULL`; `MOV` dst 4 has no effect
    (EXEC was removed, decision 6).

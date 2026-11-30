## How it works

ProtoEmu is a firmware-programmable protocol emulator: small state machines with an
instruction set built for reading and writing pins with cycle-exact timing, so protocols
such as UART, SPI and I2C are implemented in software rather than fixed logic.

**Current status (milestone M0):** placeholder design. An 8-bit counter on `uo_out`
advances on every clock while `ui[0]` is high. It exists to prove the RTL → GDS flow.

## How to test

Hold `rst_n` low for a few clocks, release it, then drive `ui[0]` high. `uo_out` counts up
once per clock and holds its value while `ui[0]` is low.

## External hardware

None for M0.

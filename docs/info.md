## How it works

ProtoEmu is a firmware-programmable protocol emulator: small state machines with an
instruction set built for reading and writing pins with cycle-exact timing, so protocols
such as UART, SPI and I2C are implemented in software rather than fixed logic.

**Current status (milestone M1):** a fixed UART transmitter (8N1) that proves pin timing
end to end. It is replaced by the programmable engine in later milestones.

| Pin | Function |
|---|---|
| `ui[0]` START | rising edge sends the byte on `uio[7:0]` |
| `ui[2:1]` BAUD | 0: 115200, 1: 9600, 2: 1 000 000, 3: 921600 (50 MHz clock) |
| `uio[7:0]` DATA | byte to send (inputs) |
| `uo[0]` TX | UART output, idles high |
| `uo[1]` BUSY | high while a frame is being sent |

## How to test

Run the clock at 50 MHz. Release reset, set BAUD and DATA, then raise START. Connect
`uo[0]` to a USB-UART adapter's RX at the chosen baud; each START rising edge sends one byte.

## External hardware

A 3.3 V USB-UART adapter (for example on a Pmod) to receive the bytes.

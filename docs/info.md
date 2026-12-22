<!--- Tiny Tapeout datasheet page. The Writer role keeps this true to the evidence. -->

## How it works

Modus is a programmable protocol emulator. Protocols such as UART, SPI and I2C are programs loaded
into it, not circuits on it. The design has not started: `src/project.v` is still the Tiny Tapeout
template adder, kept only to prove that the build flow works.

## How to test

Set `ui_in` and `uio_in` and read their sum on `uo_out`. This page is rewritten once the real design
lands.

## External hardware

None yet.

# Modus browser simulator

`index.html` shows the Modus chip in the browser: load a program, watch the pins, change the program. It runs a port of the golden model
(`model/chip.py`), not the RTL. It is a simulation, not silicon and not an FPGA. Open `index.html` from the local `site/` folder in a browser with JavaScript and WebAssembly enabled. Keep the files together. No server, installation or network connection is needed to run the demo.

## Try it

1. Select **Load UART, then CAN, then MIL-STD-1553**. Watch the program memory change. Select **Skip to the end** to see the decoded messages immediately.
2. Select a message to inspect the pins and the active instructions. Focus the waveform and press Shift plus the left or right arrow to move by one cycle.
3. Under **Change the program**, select **CAN sender: One instruction too slow**. The assembler explains which instruction misses its deadline. Loading the rejected program in the simulator demonstrates the chip's LATE flag.
4. Switch the chip off and on, change the UART text and select **UART** to see the echo.

## Rebuild and verify

Use the repository's Python environment and a recent Node.js with built-in WebSocket support. Rebuilding the browser assembler also requires Cargo and the Rust `wasm32-unknown-unknown` target. Run the commands below from the repository root. Replace `CHROME` with the path to your Chrome executable.

| Folder | What |
|---|---|
| `js/chip.js` | the port of `model/chip.py`; `link.js` is the host link of `spec/architecture.md` section 7, `devices.js` are the devices of the scenarios |
| `js/session.js`, `js/decoders.js` | what the host does, and what the pins say in plain words |
| `js/view.js`, `js/app.js` | the pictures and the buttons |
| `gen/` | generated, do not edit: instruction table, programs, certificates, runs, facts, the assembler of `tools/asm` as WebAssembly, and the licences of the Rust library in it |
| `episodes.yaml`, `facts.yaml` | what the page shows of each program; each fact with the file and the words it rests on |

    .venv/bin/python site/tools/generate.py            # writes gen/; needs the Rust target wasm32-unknown-unknown
    .venv/bin/python site/tools/generate.py --check    # only compares
    .venv/bin/python site/tests/run.py --slow          # the port against the model and the oracle; needs node
    .venv/bin/python site/tests/plant.py               # planted bugs in the port: does run.py find them?
    node site/tests/browser.js CHROME                  # uses the page in Chrome without a window

`run.py` compares runs: every pin in every cycle, every instruction, every answer to the host. It proves nothing about programs and
inputs that are not among them. It also interrupts loads by other loads in many orders and cycles (`tests/interrupt.js`); that is a sample, not all of them. The decoders and the pictures are not compared cycle by cycle, only by what they read. The W19 long-read regression must pass the same oracle and decoder checks as other scenarios.

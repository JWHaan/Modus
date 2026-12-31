# Modus browser simulator

[Run the simulator](https://jwhaan.github.io/Modus/play/) · [Simulator and layout viewer](https://jwhaan.github.io/Modus/)

[Download the offline ZIP](https://jwhaan.github.io/Modus/Modus-offline.zip), extract it and open **`Modus/index.html`**. In a repository clone, open **`site/index.html`**. Keep `gen/`, `js/` and `style.css` beside it. No installation, server or internet connection is needed after download.

The browser runs a JavaScript port of the [reference model](../model/chip.py) and simulated devices. For RTL and physical evidence, see the [verification summary](../README.md#verification).

## Try it

1. Select **Load UART, then CAN, then MIL-STD-1553**. Watch the program memory change. Select **Skip to the end** to see the decoded messages immediately.
2. Select a message to inspect the pins and the active instructions. Focus the waveform and press Shift plus the left or right arrow to move by one cycle.
3. Under **Change the program**, select **CAN sender: One instruction too slow**. The assembler explains which instruction misses its deadline. Loading the rejected program in the simulator demonstrates the chip's LATE flag.
4. Switch the chip off and on, change the UART text and select **UART** to see the echo.

## What the checks cover

The [browser checks](tests/browser.js) exercise both a local file and a site served from a subfolder. The [model comparison](tests/run.py) skips scenarios whose programs are absent and prints every omission. For each device scenario the comparison also checks the displayed output pins and direction bits against the model at every cycle, including the cycle in which a thread stops. The host link supplies HMISO separately. The [mutation test](tests/plant.py) introduces faults in temporary copies to check whether the suite detects them.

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

## Publishing

[Modus Pages](../.github/workflows/pages.yaml) builds the homepage, simulator and offline ZIP from `main`. It restores the combined site after the Tiny Tapeout viewer workflow publishes the layout. The GDS, OAS and render keep their original URLs. Only a successful main GDS run supplies layout files.

To preview locally, download the `tt_submission` and `gds_render` artifacts from the same run. Use a fresh output directory.

```bash
run=$(gh run list --workflow gds.yaml --branch main --status success --limit 1 --json databaseId --jq '.[0].databaseId')
tmp=$(mktemp -d)
gh run download "$run" -n tt_submission -n gds_render -D "$tmp/layout"
python3 site/tools/pages.py "$tmp/layout" "$tmp/public" "$run"
python3 -m http.server --bind 127.0.0.1 --directory "$tmp/public"
```

If the artifacts expire, the workflow stops before deployment. After the next successful main GDS run it can publish again. Use the Pages workflow’s manual dispatch to retry a failed deployment.

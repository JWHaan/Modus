# Modus source and licence guide

Modus includes the [Apache License 2.0](https://github.com/JWHaan/Modus/blob/main/LICENSE). The repository retains the following notices and source information.

| Material | Source and notices |
|---|---|
| Tiny Tapeout project scaffolding | [IHP Verilog template](https://github.com/TinyTapeout/ttihp-verilog-template). The build uses Tiny Tapeout actions. |
| SRAM physical abstracts | Copyright 2025 IHP PDK Authors, Apache-2.0. The input under `factory/tests/power/sources/` and modified LEF under `librelane_plugin_modus_power/` retain the headers. The latter records the Metal4 change and layout digest. See the [IHP PDK](https://github.com/IHP-GmbH/IHP-Open-PDK/tree/e73adb40). |
| Power grid configuration | `librelane_plugin_modus_power/pdn_cfg.tcl` derives from LibreLane 3.1.0 and OpenLane. The file lists changes and retains the Apache-2.0 notices for LibreLane Contributors (2025) and Efabless Corporation (2020–2022). |
| Browser assembler | `site/gen/assembler.js` embeds the Modus assembler compiled to WebAssembly with Rust library code. The [generated Rust notices](https://github.com/JWHaan/Modus/blob/main/site/gen/rust-licences.txt) include the applicable component licences. The offline package carries these in `gen/rust-licences.txt`. |

The SRAM simulation model in `factory/fixtures/macros/model/` was written for Modus. Its header identifies the upstream models used for comparison. The browser package contains the simulator, its generated data and notices. The layout files on Pages come from the linked Tiny Tapeout run.

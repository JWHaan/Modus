//! modus-asm: assembler and disassembler for the instruction set in spec/isa.md.
mod asm;
mod disasm;
mod expr;
mod flow;
mod isa;
mod isa_table;
mod sha256;

use std::io::Write;
use std::process::ExitCode;
use std::{env, fs, io};

const USAGE: &str = "usage: modus-asm build IN.asm -o OUT.hex --cert OUT.cert.json\n       modus-asm disasm IN.hex";
const CLOCK_HZ: u32 = 60_000_000;

/// What is wrong, and the line of the input, counted from 1.
pub struct Error {
    pub line: usize,
    pub message: String,
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args_os().skip(1).map(|a| a.to_string_lossy().into_owned()).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let result = match args[..] {
        ["build", source, "-o", hex, "--cert", cert] => build(source, hex, cert),
        ["disasm", hex] => disassemble(hex),
        _ => Err(USAGE.to_string()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

fn build(source: &str, hex_path: &str, cert_path: &str) -> Result<(), String> {
    let bytes = read(source)?;
    let program = asm::assemble(&String::from_utf8_lossy(&bytes)).map_err(|e| located(source, &e))?;
    let hex: String = program.words.iter().map(|w| format!("{w:04x}\n")).collect();
    // `threads` lists the entries whose timing was checked (spec/isa.md section 7). There is no timing
    // checker yet, so the list is empty and the certificate certifies nothing.
    let cert = format!(
        "{{\n  \"format\": 1,\n  \"source_sha256\": \"{}\",\n  \"hex_sha256\": \"{}\",\n  \"clock_hz\": {CLOCK_HZ},\n  \
         \"base\": {},\n  \"words\": {},\n  \"threads\": []\n}}\n",
        sha256::hex_digest(&bytes),
        sha256::hex_digest(hex.as_bytes()),
        program.base,
        program.words.len(),
    );
    // The certificate first: if one of the two cannot be written, no hex file is left without it.
    write(cert_path, &cert)?;
    write(hex_path, &hex)
}

fn disassemble(path: &str) -> Result<(), String> {
    let bytes = read(path)?;
    let text = disasm::disassemble(&String::from_utf8_lossy(&bytes)).map_err(|e| located(path, &e))?;
    io::stdout().write_all(text.as_bytes()).map_err(|e| format!("cannot write the output: {e}"))
}

fn located(path: &str, error: &Error) -> String {
    format!("{path}:{}: error: {}", error.line, error.message)
}

fn read(path: &str) -> Result<Vec<u8>, String> {
    fs::read(path).map_err(|e| format!("{path}:1: error: cannot read the file: {e}"))
}

fn write(path: &str, text: &str) -> Result<(), String> {
    fs::write(path, text).map_err(|e| format!("{path}:1: error: cannot write the file: {e}"))
}

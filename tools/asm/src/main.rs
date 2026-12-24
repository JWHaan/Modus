//! modus-asm: assembler and disassembler for the instruction set in spec/isa.md.
mod asm;
mod disasm;
mod expr;
mod isa;
mod isa_table;
mod sha256;
mod timing;

use std::io::Write;
use std::os::unix::fs::MetadataExt;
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
    let checked = asm::assemble(&String::from_utf8_lossy(&bytes)).and_then(|p| timing::check(&p).map(|t| (p, t)));
    let (program, threads) = match checked {
        Ok(checked) => checked,
        Err(error) => {
            let message = located(source, &error);
            return Err(match delete_old(hex_path, source) {
                Ok(()) => message,
                Err(e) => format!("{message}\n{hex_path}:1: error: cannot delete the old file: {e}"),
            });
        }
    };
    let hex: String = program.words.iter().map(|w| format!("{w:04x}\n")).collect();
    let cert = certificate(&bytes, &hex, &program, &threads);
    // The certificate first: if one of the two cannot be written, no hex file is left without it.
    write(cert_path, &cert)?;
    write(hex_path, &hex)
}

/// Removes the hex file of an earlier build, so that nobody loads it by mistake, but never the source.
fn delete_old(hex_path: &str, source: &str) -> io::Result<()> {
    let old = match fs::symlink_metadata(hex_path) {
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        old => old?,
    };
    let id = |m: &fs::Metadata| (m.dev(), m.ino());
    // The source can be a link, and neither the link nor its file may go.
    let is_source = [fs::symlink_metadata(source)?, fs::metadata(source)?].iter().any(|m| id(m) == id(&old));
    if is_source || !(old.is_file() || old.is_symlink()) {
        return Ok(());
    }
    fs::remove_file(hex_path)
}

/// The JSON of spec/isa.md section 7.6. No string in it needs an escape.
fn certificate(source: &[u8], hex: &str, program: &asm::Program, threads: &[timing::Thread]) -> String {
    let threads = threads.iter().map(|t| {
        let pins: Vec<String> = t.pins.iter().map(|p| format!("\"{p}\"")).collect();
        let events = t.events.iter().map(|e| {
            format!(
                "{{\"line\": {}, \"address\": {}, \"instruction\": \"{}\", \"start_lag_max\": {}, \"spare_cycles\": {}}}",
                e.line, e.address, e.instruction, e.start_lag_max, e.spare_cycles
            )
        });
        let patches = t.patches.iter().map(|p| {
            let least = p.least.map_or("null".to_string(), |v| v.to_string());
            format!(
                "{{\"register\": \"{}\", \"address\": {}, \"value\": {}, \"low\": {}, \"high\": {}, \"least\": {least}}}",
                p.register, p.address, p.value, p.low, p.high
            )
        });
        format!(
            "{{\n      \"thread\": {}, \"entry\": {},\n      \"pins\": [{}],\n      \"events\": {},\n      \"patches\": {}\n    }}",
            t.thread,
            t.entry,
            pins.join(", "),
            list(events, 6),
            list(patches, 6)
        )
    });
    format!(
        "{{\n  \"format\": 1,\n  \"source_sha256\": \"{}\",\n  \"hex_sha256\": \"{}\",\n  \"clock_hz\": {CLOCK_HZ},\n  \
         \"base\": {},\n  \"words\": {},\n  \"threads\": {}\n}}\n",
        sha256::hex_digest(source),
        sha256::hex_digest(hex.as_bytes()),
        program.base,
        program.words.len(),
        list(threads, 2),
    )
}

/// A JSON list with one item on each line, inside something that is indented by `indent`.
fn list(items: impl Iterator<Item = String>, indent: usize) -> String {
    let items: Vec<String> = items.map(|item| format!("\n{:indent$}  {item}", "")).collect();
    if items.is_empty() {
        return "[]".to_string();
    }
    format!("[{}\n{:indent$}]", items.join(","), "")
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

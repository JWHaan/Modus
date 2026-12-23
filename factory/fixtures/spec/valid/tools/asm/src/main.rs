//! Fixture for the `programs` gate: the smallest assembler that follows the command line contract.
//! A source line is a name and one number for each operand, then the second word if there is one.
mod isa_table;

use isa_table::{Field, Instruction, INSTRUCTIONS};
use std::process::ExitCode;
use std::{env, fs};

fn main() -> ExitCode {
    let args: Vec<String> = env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let result = match args[..] {
        ["build", source, "-o", hex, "--cert", cert] => build(source, hex, cert),
        ["disasm", hex] => disasm(hex),
        _ => Err("usage: modus-asm build IN.asm -o OUT.hex --cert OUT.cert.json | disasm IN.hex".into()),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(message) => {
            eprintln!("{message}");
            ExitCode::FAILURE
        }
    }
}

fn read(path: &str) -> Result<String, String> {
    fs::read_to_string(path).map_err(|e| format!("{path}:1: error: {e}"))
}

fn write(path: &str, text: String) -> Result<(), String> {
    fs::write(path, text).map_err(|e| format!("{path}:1: error: {e}"))
}

fn build(source: &str, hex: &str, cert: &str) -> Result<(), String> {
    let (mut words, mut cycles) = (Vec::new(), 0);
    for (i, line) in read(source)?.lines().enumerate() {
        let tokens: Vec<&str> = line.split(';').next().unwrap_or("").split_whitespace().collect();
        if let [name, values @ ..] = &tokens[..] {
            cycles += encode(name, values, &mut words).map_err(|e| format!("{source}:{}: error: {e}", i + 1))?;
        }
    }
    write(hex, words.iter().map(|w| format!("{w:04x}\n")).collect())?;
    let count = words.len();
    let threads = "[{\"thread\": 0, \"entry\": 0, \"events\": [{\"address\": 0}]}]";
    write(cert, format!("{{\"source\": \"{source}\", \"words\": {count}, \"cycles\": {cycles}, \"threads\": {threads}}}\n"))
}

fn encode(name: &str, values: &[&str], words: &mut Vec<u16>) -> Result<u32, String> {
    let item = INSTRUCTIONS.iter().find(|i| i.name == name).ok_or(format!("unknown instruction {name}"))?;
    let operands = item.fields.len();
    if values.len() != operands + usize::from(item.words) - 1 {
        return Err(format!("{name} needs {operands} operands and {} more words", item.words - 1));
    }
    let numbers: Result<Vec<u16>, _> = values.iter().map(|v| v.parse::<u16>()).collect();
    let numbers = numbers.map_err(|_| "a number from 0 to 65535 is expected".to_string())?;
    let mut word = item.value;
    for (field, &value) in item.fields.iter().zip(&numbers) {
        word |= scatter(field, value).ok_or(format!("{value} is too large for operand {}", field.letter))?;
    }
    words.push(word);
    words.extend(&numbers[operands..]);
    Ok(item.cycles)
}

/// Put `value` into the bits of the operand, or None if it does not fit.
fn scatter(field: &Field, mut value: u16) -> Option<u16> {
    let mut word = 0;
    for bit in (0..16).filter(|b| field.mask >> b & 1 == 1) {
        word |= (value & 1) << bit;
        value >>= 1;
    }
    (value == 0).then_some(word)
}

fn gather(field: &Field, word: u16) -> u16 {
    let bits = (0..16).rev().filter(|b| field.mask >> b & 1 == 1);
    bits.fold(0, |value, b| value << 1 | (word >> b & 1))
}

fn disasm(hex: &str) -> Result<(), String> {
    let text = read(hex)?;
    let mut lines = text.lines().enumerate();
    while let Some((i, line)) = lines.next() {
        let bad = |what: &str| format!("{hex}:{}: error: {what}", i + 1);
        let word = u16::from_str_radix(line, 16).map_err(|_| bad("not a word"))?;
        let item: &Instruction =
            INSTRUCTIONS.iter().find(|n| word & n.mask == n.value).ok_or_else(|| bad("no such instruction"))?;
        let mut out: Vec<String> = item.fields.iter().map(|f| gather(f, word).to_string()).collect();
        for _ in 1..item.words {
            let (_, next) = lines.next().ok_or_else(|| bad("the second word is missing"))?;
            out.push(u16::from_str_radix(next, 16).map_err(|_| bad("not a word"))?.to_string());
        }
        println!("{} {}", item.name, out.join(" "));
    }
    Ok(())
}

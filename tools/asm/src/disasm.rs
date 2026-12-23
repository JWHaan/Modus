//! From words back to source (spec/isa.md section 6).
use crate::isa::{self, Operand};
use crate::Error;

pub fn disassemble(hex: &str) -> Result<String, Error> {
    let mut words = Vec::new();
    for (i, line) in hex.lines().enumerate() {
        let fail = |message: String| Error { line: i + 1, message };
        let digits = line.len() == 4 && line.bytes().all(|b| b.is_ascii_hexdigit());
        let word = u16::from_str_radix(line, 16).ok().filter(|_| digits);
        words.push(word.ok_or_else(|| fail(format!("expected a word of four hex digits, found {line:?}")))?);
        if words.len() > isa::MEMORY_WORDS {
            return Err(fail(format!("more than {} words", isa::MEMORY_WORDS)));
        }
    }
    // A target outside the file has no line that could carry its label.
    let target = |word| jump_target(word).filter(|&t| t < words.len());
    let mut labelled = vec![false; words.len()];
    for t in words.iter().filter_map(|&w| target(w)) {
        labelled[t] = true;
    }
    let mut text = String::from("        .raw\n");
    for (address, &word) in words.iter().enumerate() {
        let leaves = jump_target(word).is_some() && target(word).is_none();
        let code = statement(word).filter(|_| !leaves).unwrap_or_else(|| format!(".word 0x{word:04x}"));
        let label = if labelled[address] { format!("{}:", label(address)) } else { String::new() };
        text += &format!("{label:<8}{code}\n");
    }
    Ok(text)
}

fn label(address: usize) -> String {
    format!("a{address:02x}")
}

fn jump_target(word: u16) -> Option<usize> {
    let instruction = isa::decode(word).filter(|i| matches!(i.name, "JMP" | "DJNZ" | "JAL"))?;
    Some(usize::from(instruction.get('a', word)))
}

/// The statement that gives this word, or None if there is none.
fn statement(word: u16) -> Option<String> {
    let instruction = isa::decode(word)?;
    let name = instruction.name;
    let get = |letter| instruction.get(letter, word);
    let register = |letter| format!("r{}", get(letter));
    if let Some(operands) = isa::operands(name) {
        if name == "MOV" && get('d') == 0 && get('s') == 0 {
            return Some("NOP".to_string());
        }
        let written = operands.iter().map(|&(letter, operand)| match operand {
            Operand::Register => register(letter),
            Operand::Unsigned => get(letter).to_string(),
            Operand::Signed => {
                let (value, width) = (i32::from(get(letter)), instruction.width(letter));
                (if value >> (width - 1) == 1 { value - (1 << width) } else { value }).to_string()
            }
            Operand::Lane => format!("L{}", get(letter)),
            Operand::Label => label(usize::from(get(letter))),
            Operand::Name(names) => names[usize::from(get(letter))].to_string(),
        });
        return Some(line(name, &written.collect::<Vec<_>>()));
    }
    let step = || Some(isa::STEPS[usize::from(get('s'))]).filter(|s| !s.is_empty()).map(|s| format!("+{s}"));
    let mut items = Vec::new();
    match name {
        "SET" | "OUT" => {
            let toggle = name == "SET" && get('m') == 1;
            for (lane, letter) in isa::LANE_FIELDS.into_iter().enumerate().filter(|&(_, l)| get(l) != 0) {
                items.push(format!("L{lane}={}", isa::lane_codes(name, lane, toggle)[usize::from(get(letter))]));
            }
            if toggle && !items.iter().any(|i| i.ends_with("=t")) {
                return None;
            }
            items.extend(step());
            items.extend((get('u') == 1).then(|| "in".to_string()));
            items.extend((name == "OUT" && get('k') == 0).then(|| "peek".to_string()));
            if name == "OUT" && items.is_empty() {
                return None;
            }
        }
        "WAIT" => {
            items.push(format!("L{}={}", get('l'), get('v')));
            items.extend(step());
            items.extend((get('e') == 1).then(|| "edge".to_string()));
            items.extend((get('t') != 0).then(|| format!("to={}", register('t'))));
        }
        "CFG" => {
            items.push(isa::CONFIG[usize::from(get('r'))].to_string());
            items.extend(config(get('r'), get('i'))?);
        }
        "JMP" => {
            items.extend((get('c') != 0).then(|| isa::CONDITIONS[usize::from(get('c'))].to_string()));
            items.push(label(usize::from(get('a'))));
        }
        _ => return None,
    }
    Some(line(name, &items))
}

fn line(name: &str, items: &[String]) -> String {
    format!("{name:<4} {}", items.join(", ")).trim_end().to_string()
}

/// The arguments of CFG, or None if the value has a bit that none of them sets.
fn config(register: u16, value: u16) -> Option<Vec<String>> {
    Some(match register {
        0..=3 if value == 0 => vec!["off".to_string()],
        0..=3 if value & !15 == isa::CFG_MAP => vec![isa::pin_name("uo", value & 15)],
        4..=7 if value < 16 => vec![isa::pin_name("ui", value)],
        8 | 9 if value & !(15 | isa::CFG_MSB | isa::CFG_AUTO) == 0 => {
            let mut arguments = vec![((value & 15) + 1).to_string()];
            arguments.extend((value & isa::CFG_MSB != 0).then(|| "msb".to_string()));
            arguments.extend((value & isa::CFG_AUTO != 0).then(|| "auto".to_string()));
            arguments
        }
        10 if value < 4 => vec![format!("L{value}")],
        _ => return None,
    })
}

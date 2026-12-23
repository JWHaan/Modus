//! Access to the generated instruction table, and the names that the language gives to field values.
use crate::isa_table::{Field, Instruction, INSTRUCTIONS};

pub const MEMORY_WORDS: usize = 256;

/// Fields of SET and OUT with the codes of lanes 0 to 3.
pub const LANE_FIELDS: [char; 4] = ['a', 'b', 'c', 'd'];
pub const STEPS: [&str; 4] = ["", "A", "B", "C"];
/// The number of register A; B and C follow.
pub const STEP_REGISTERS: usize = 5;
pub const CONDITIONS: [&str; 16] = [
    "AL", "Z", "NZ", "TO", "NTO", "LB", "NLB", "TXE", "RXF", "OSN", "P0", "P1", "P2", "P3", "TXN", "MORE",
];
pub const SOURCES: &[&str] = &["D", "OSR", "ISR", "S", "ID"];
pub const DESTINATIONS: &[&str] = &["D", "OSR"];
pub const CONFIG: [&str; 11] =
    ["OUT0", "OUT1", "OUT2", "OUT3", "IN0", "IN1", "IN2", "IN3", "OSR", "ISR", "INLANE"];

// Bits of the immediate of CFG, spec/isa.md section 5.4.
pub const CFG_MAP: u16 = 1 << 4;
pub const CFG_MSB: u16 = 1 << 4;
pub const CFG_AUTO: u16 = 1 << 5;

/// The output pin of the host link, uo5.
pub const HOST_LINK_PIN: u16 = 5;

/// How an operand is written.
#[derive(Clone, Copy)]
pub enum Operand {
    Register,
    Unsigned,
    Signed,
    Lane,
    Label,
    Name(&'static [&'static str]),
}

/// Fields in the order in which they are written. None: the instruction has a syntax of its own.
pub fn operands(name: &str) -> Option<&'static [(char, Operand)]> {
    use Operand::*;
    Some(match name {
        "LDI" | "LDIH" | "CMPI" | "ANDI" | "TSTI" => &[('d', Register), ('i', Unsigned)],
        "ADDI" => &[('d', Register), ('i', Signed)],
        "MOV" | "ADD" | "SUB" | "AND" | "OR" | "XOR" | "SHL" | "SHR" | "CRC" | "SWAP" | "CMP" | "LTU" => {
            &[('d', Register), ('s', Register)]
        }
        "GET" => &[('d', Register), ('p', Name(SOURCES))],
        "PUT" => &[('p', Name(DESTINATIONS)), ('s', Register)],
        "PULL" | "PUSH" | "BIT" | "HALT" => &[],
        "IN" => &[('l', Lane)],
        "JR" => &[('s', Register)],
        "DJNZ" | "JAL" => &[('r', Register), ('a', Label)],
        "LD" | "ST" => &[('d', Register), ('s', Register), ('o', Unsigned)],
        "NOW" | "ADV" => &[('n', Unsigned)],
        _ => return None,
    })
}

/// The names of the codes 0 to 3 of a lane in SET or OUT; code 0 keeps the lane and has none.
pub fn lane_codes(name: &str, lane: usize, toggle: bool) -> [&'static str; 4] {
    match (name, lane) {
        ("OUT", 0 | 1) => ["", "d", "n", "o"],
        _ if toggle => ["", "0", "1", "t"],
        _ => ["", "0", "1", "z"],
    }
}

/// Pin 0 to 15 of an output lane (`port` is "uo") or an input lane ("ui").
pub fn pin_name(port: &str, pin: u16) -> String {
    if pin < 8 {
        format!("{port}{pin}")
    } else {
        format!("uio{}", pin - 8)
    }
}

/// `r0` to `r4`, `A`, `B` or `C`.
pub fn register_name(register: u16) -> String {
    let step = usize::from(register).checked_sub(STEP_REGISTERS);
    step.map_or_else(|| format!("r{register}"), |s| STEPS[s + 1].to_string())
}

/// The output pin that the word maps to a lane.
pub fn claimed_pin(word: u16) -> Option<u16> {
    let cfg = decode(word).filter(|i| i.name == "CFG" && i.get('r', word) < 4)?;
    let value = cfg.get('i', word);
    (value & CFG_MAP != 0).then_some(value & 15)
}

pub fn find(name: &str) -> Option<&'static Instruction> {
    INSTRUCTIONS.iter().find(|i| i.name.eq_ignore_ascii_case(name))
}

/// The instruction of a word, or None if the word is illegal.
pub fn decode(word: u16) -> Option<&'static Instruction> {
    let found = INSTRUCTIONS.iter().find(|i| word & i.mask == i.value)?;
    let named = match found.name {
        "GET" => usize::from(found.get('p', word)) < SOURCES.len(),
        "PUT" => usize::from(found.get('p', word)) < DESTINATIONS.len(),
        "CFG" => usize::from(found.get('r', word)) < CONFIG.len(),
        _ => true,
    };
    named.then_some(found)
}

impl Instruction {
    fn field(&self, letter: char) -> &Field {
        let field = self.fields.iter().find(|f| f.letter == letter);
        field.unwrap_or_else(|| panic!("spec/isa.yaml: {} has no operand {letter}", self.name))
    }

    /// Number of bits of an operand.
    pub fn width(&self, letter: char) -> u32 {
        self.field(letter).mask.count_ones()
    }

    pub fn get(&self, letter: char, word: u16) -> u16 {
        let mask = self.field(letter).mask;
        let bits = (0..16).rev().filter(|b| mask >> b & 1 == 1);
        bits.fold(0, |value, b| value << 1 | (word >> b & 1))
    }

    pub fn get_signed(&self, letter: char, word: u16) -> i32 {
        let (value, width) = (i32::from(self.get(letter, word)), self.width(letter));
        if value >> (width - 1) == 1 {
            value - (1 << width)
        } else {
            value
        }
    }

    /// The bits of an operand in the word. The caller has checked that `value` fits.
    pub fn put(&self, letter: char, value: u16) -> u16 {
        let mask = self.field(letter).mask;
        let bits = (0..16).filter(|b| mask >> b & 1 == 1);
        bits.enumerate().fold(0, |word, (i, b)| word | (value >> i & 1) << b)
    }
}

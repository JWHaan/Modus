//! From source to words (spec/isa.md section 6).
use crate::expr::Tokens;
use crate::isa::{self, Operand};
use crate::isa_table::{Instruction, THREADS};
use crate::Error;
use std::collections::HashMap;

pub struct Program {
    pub base: usize,
    pub words: Vec<u16>,
    lines: Vec<usize>, // of each word
    pub entries: Vec<Entry>,
    pub loads: Vec<Load>,
}

/// A `.thread` line. `word` is the index of the word that follows.
pub struct Entry {
    pub thread: u16,
    pub word: usize,
    line: usize,
}

/// An LDW. `word` is the index of its first word; without `in`, `low` and `high` equal `value`.
pub struct Load {
    pub word: usize,
    pub register: u16,
    pub value: u16,
    pub low: u16,
    pub high: u16,
    pub ranged: bool,
}

impl Program {
    /// Every word with its address.
    pub fn addressed(&self) -> impl Iterator<Item = (usize, u16)> + '_ {
        self.words.iter().enumerate().map(|(i, &word)| (self.base + i, word))
    }

    /// The source line of the word at an address of this file.
    pub fn line(&self, address: usize) -> usize {
        self.lines[address - self.base]
    }

    /// The name of the instruction at an address of this file.
    pub fn instruction(&self, address: usize) -> &'static str {
        isa::decode(self.words[address - self.base]).map_or("illegal word", |i| i.name)
    }
}

#[derive(Default)]
struct Assembler {
    line: usize,
    raw: bool,
    base: Option<usize>,
    entries: Vec<Entry>,
    loads: Vec<Load>,
    words: Vec<u16>,
    lines: Vec<usize>, // of each word
    constants: HashMap<String, i128>,
    lanes: HashMap<String, u16>, // in lower case
    labels: HashMap<String, usize>,
    jumps: Vec<(usize, String)>, // words that still need the address of a label
}

pub fn assemble(source: &str) -> Result<Program, Error> {
    let mut asm = Assembler::default();
    for (i, text) in source.lines().enumerate() {
        asm.line = i + 1;
        let code = text.split(';').next().unwrap_or_default();
        asm.statement(code).map_err(|message| Error { line: i + 1, message })?;
    }
    asm.finish()
}

impl Assembler {
    fn base(&self) -> usize {
        self.base.unwrap_or(0)
    }

    fn finish(mut self) -> Result<Program, Error> {
        let base = self.base();
        for (word, name) in &self.jumps {
            let fail = |message| Error { line: self.lines[*word], message };
            let address = self.labels.get(name).ok_or_else(|| fail(format!("label {name} is not defined")))? + base;
            if address >= isa::MEMORY_WORDS {
                return Err(fail(format!("label {name} is behind the last address")));
            }
            let jump = isa::decode(self.words[*word]);
            self.words[*word] |= jump.map_or(0, |j| j.put('a', address as u16));
        }
        if !self.raw && self.entries.is_empty() {
            return Err(Error { line: 1, message: "the file has neither .thread nor .raw".to_string() });
        }
        if let Some(entry) = self.entries.iter().find(|e| e.word == self.words.len()) {
            return Err(Error { line: entry.line, message: "no word follows this .thread".to_string() });
        }
        if !self.raw {
            let host_link = self.words.iter().position(|&w| isa::claimed_pin(w) == Some(isa::HOST_LINK_PIN));
            if let Some(word) = host_link {
                let message = "uo5 belongs to the host link; no thread can claim it".to_string();
                return Err(Error { line: self.lines[word], message });
            }
        }
        Ok(Program { base, words: self.words, lines: self.lines, entries: self.entries, loads: self.loads })
    }

    fn statement(&mut self, code: &str) -> Result<(), String> {
        let mut tokens = Tokens::read(code)?;
        while tokens.peek_second() == Some(":") {
            let name = tokens.name("a label")?;
            tokens.expect(":")?;
            if self.labels.insert(name.to_string(), self.words.len()).is_some() {
                return Err(format!("label {name} is already defined"));
            }
        }
        if tokens.peek().is_none() {
            return Ok(());
        }
        let word = tokens.take("a statement")?;
        if word.starts_with('.') {
            self.directive(&word.to_ascii_lowercase(), &mut tokens)?;
        } else if word.eq_ignore_ascii_case("NOP") {
            self.push(encode("MOV", &[('d', 0), ('s', 0)]))?;
        } else if word.eq_ignore_ascii_case("LDW") {
            self.load_word(&mut tokens)?;
        } else {
            let instruction = isa::find(word).ok_or_else(|| format!("unknown instruction `{word}`"))?;
            let value = self.instruction(instruction, &mut tokens)?;
            self.push(value)?;
        }
        tokens.end()
    }

    fn push(&mut self, word: u16) -> Result<(), String> {
        if self.base() + self.words.len() >= isa::MEMORY_WORDS {
            return Err(format!("this word is behind the last address, {}", isa::MEMORY_WORDS - 1));
        }
        self.words.push(word);
        self.lines.push(self.line);
        Ok(())
    }

    fn directive(&mut self, name: &str, tokens: &mut Tokens) -> Result<(), String> {
        const EXCLUDED: &str = ".raw cannot stand together with .thread or .org";
        match name {
            ".raw" => {
                if self.base.is_some() || !self.entries.is_empty() {
                    return Err(EXCLUDED.to_string());
                }
                self.raw = true;
            }
            ".thread" | ".org" if self.raw => return Err(EXCLUDED.to_string()),
            ".thread" => {
                let thread = within(tokens.number()?, 0, i128::from(THREADS) - 1)? as u16;
                self.entries.push(Entry { thread, word: self.words.len(), line: self.line });
            }
            ".org" => {
                if self.base.is_some() || !self.words.is_empty() {
                    return Err(".org may occur only once, and only before the first word".to_string());
                }
                self.base = Some(within(tokens.number()?, 0, isa::MEMORY_WORDS as i128 - 1)? as usize);
            }
            ".word" => {
                let value = within(tokens.number()?, 0, 0xffff)?;
                self.push(value as u16)?;
            }
            ".equ" => {
                let constant = tokens.name("a name")?;
                let value = tokens.expression(&self.constants)?;
                if self.constants.insert(constant.to_string(), value).is_some() {
                    return Err(format!("constant {constant} is already defined"));
                }
            }
            ".lane" => {
                let lane_name = tokens.name("a name")?;
                let lane = self.lane(tokens)?;
                let key = lane_name.to_ascii_lowercase();
                if numbered("L", 4, lane_name).is_some() || self.lanes.insert(key, lane).is_some() {
                    return Err(format!("lane {lane_name} is already defined"));
                }
            }
            _ => return Err(format!("unknown directive `{name}`")),
        }
        Ok(())
    }

    /// `LDW reg, x [in lo..hi]`: the low byte, then the high byte.
    fn load_word(&mut self, tokens: &mut Tokens) -> Result<(), String> {
        let register = register(tokens)?;
        tokens.expect(",")?;
        let value = within(tokens.expression(&self.constants)?, 0, 0xffff)?;
        let (mut low, mut high) = (value, value);
        let ranged = tokens.eat("in");
        if ranged {
            low = within(tokens.expression(&self.constants)?, 0, 0xffff)?;
            tokens.expect("..")?;
            high = within(tokens.expression(&self.constants)?, 0, 0xffff)?;
            within(value, low, high)?;
        }
        let (value, low, high) = (value as u16, low as u16, high as u16);
        self.loads.push(Load { word: self.words.len(), register, value, low, high, ranged });
        self.push(encode("LDI", &[('d', register), ('i', value % 256)]))?;
        self.push(encode("LDIH", &[('d', register), ('i', value / 256)]))
    }

    fn instruction(&mut self, instruction: &Instruction, tokens: &mut Tokens) -> Result<u16, String> {
        let fields = match instruction.name {
            "SET" | "OUT" => self.pin_out(instruction.name, tokens)?,
            "WAIT" => self.wait(tokens)?,
            "CFG" => self.config(tokens)?,
            "JMP" => {
                let mut condition = 0;
                if tokens.peek_second() == Some(",") {
                    condition = one_of(&isa::CONDITIONS, tokens.name("a condition")?)?;
                    tokens.expect(",")?;
                }
                self.jump(tokens)?;
                vec![('c', condition)]
            }
            name => {
                let operands = isa::operands(name).ok_or_else(|| format!("{name} has no syntax in this assembler"))?;
                let mut fields = Vec::new();
                for (i, &(letter, operand)) in operands.iter().enumerate() {
                    if i > 0 {
                        tokens.expect(",")?;
                    }
                    let end = 1i128 << instruction.width(letter);
                    let value = match operand {
                        Operand::Register => register(tokens)?,
                        Operand::Unsigned => within(tokens.expression(&self.constants)?, 0, end - 1)? as u16,
                        Operand::Signed => {
                            within(tokens.expression(&self.constants)?, -end / 2, end / 2 - 1)?.rem_euclid(end) as u16
                        }
                        Operand::Lane => self.lane(tokens)?,
                        Operand::Name(names) => one_of(names, tokens.take("a name")?)?,
                        Operand::Label => {
                            self.jump(tokens)?;
                            0
                        }
                    };
                    fields.push((letter, value));
                }
                fields
            }
        };
        Ok(encode(instruction.name, &fields))
    }

    /// Notes that the next word needs the address of a label.
    fn jump(&mut self, tokens: &mut Tokens) -> Result<(), String> {
        let label = tokens.name("a label")?;
        self.jumps.push((self.words.len(), label.to_string()));
        Ok(())
    }

    fn pin_out(&self, name: &str, tokens: &mut Tokens) -> Result<Vec<(char, u16)>, String> {
        let mut levels: [Option<String>; 4] = [const { None }; 4];
        let (mut step, mut shift_in, mut peek) = (0, false, false);
        let mut more = name == "OUT" || tokens.peek().is_some();
        while more {
            if tokens.peek() == Some("+") {
                read_step(tokens, &mut step)?;
            } else if tokens.peek_second() == Some("=") {
                let lane = usize::from(self.lane(tokens)?);
                tokens.expect("=")?;
                let level = tokens.take("a level")?.to_ascii_lowercase();
                if levels[lane].replace(level).is_some() {
                    return Err(format!("lane L{lane} is given twice"));
                }
            } else if tokens.eat("in") {
                once(&mut shift_in, "in")?;
            } else if name == "OUT" && tokens.eat("peek") {
                once(&mut peek, "peek")?;
            } else {
                return Err(format!("`{}` is no item of {name}", tokens.take("an item")?));
            }
            more = tokens.eat(",");
        }
        let has = |level: &str| levels.iter().flatten().any(|l| l == level);
        let toggle = name == "SET" && has("t");
        if toggle && has("z") {
            return Err("z and t cannot stand in one SET".to_string());
        }
        let mut fields = vec![('s', step), ('u', u16::from(shift_in))];
        fields.push(if name == "SET" { ('m', u16::from(toggle)) } else { ('k', u16::from(!peek)) });
        for (lane, letter) in isa::LANE_FIELDS.into_iter().enumerate() {
            if let Some(level) = &levels[lane] {
                let code = isa::lane_codes(name, lane, toggle).iter().position(|c| c == level);
                fields.push((letter, code.ok_or_else(|| format!("{name} cannot do L{lane}={level}"))? as u16));
            }
        }
        Ok(fields)
    }

    fn wait(&self, tokens: &mut Tokens) -> Result<Vec<(char, u16)>, String> {
        let lane = self.lane(tokens)?;
        tokens.expect("=")?;
        let level = one_of(&["0", "1"], tokens.take("0 or 1")?)?;
        let (mut step, mut edge, mut limit) = (0, false, 0);
        while tokens.eat(",") {
            if tokens.peek() == Some("+") {
                read_step(tokens, &mut step)?;
            } else if tokens.eat("edge") {
                once(&mut edge, "edge")?;
            } else if tokens.eat("to") {
                tokens.expect("=")?;
                if limit != 0 {
                    return Err("to= is given twice".to_string());
                }
                limit = register(tokens)?;
                if limit == 0 {
                    return Err("r0 cannot hold the limit: its number means that there is none".to_string());
                }
            } else {
                return Err(format!("`{}` is no item of WAIT", tokens.take("an item")?));
            }
        }
        Ok(vec![('l', lane), ('v', level), ('s', step), ('e', u16::from(edge)), ('t', limit)])
    }

    fn config(&self, tokens: &mut Tokens) -> Result<Vec<(char, u16)>, String> {
        let register = one_of(&isa::CONFIG, tokens.name("a configuration register")?)?;
        tokens.expect(",")?;
        let value = match register {
            0..=3 if tokens.eat("off") => 0,
            0..=3 => isa::CFG_MAP | pin("uo", tokens)?,
            4..=7 => pin("ui", tokens)?,
            8 | 9 => self.shift_config(tokens)?,
            _ => self.lane(tokens)?,
        };
        Ok(vec![('r', register), ('i', value)])
    }

    /// The threshold, `msb` and `auto`, in any order.
    fn shift_config(&self, tokens: &mut Tokens) -> Result<u16, String> {
        let (mut threshold, mut msb, mut auto) = (None, false, false);
        loop {
            if tokens.eat("msb") {
                once(&mut msb, "msb")?;
            } else if tokens.eat("auto") {
                once(&mut auto, "auto")?;
            } else {
                let value = within(tokens.expression(&self.constants)?, 1, 16)?;
                if threshold.replace(value as u16).is_some() {
                    return Err("the threshold is given twice".to_string());
                }
            }
            if !tokens.eat(",") {
                break;
            }
        }
        let threshold = threshold.ok_or("the threshold is missing")?;
        Ok(threshold - 1 | if msb { isa::CFG_MSB } else { 0 } | if auto { isa::CFG_AUTO } else { 0 })
    }

    fn lane(&self, tokens: &mut Tokens) -> Result<u16, String> {
        let name = tokens.name("a lane")?;
        let lane = numbered("L", 4, name).or_else(|| self.lanes.get(&name.to_ascii_lowercase()).copied());
        lane.ok_or_else(|| format!("lane {name} is not defined on an earlier line"))
    }
}

/// The word of an instruction. Fields that are not given are 0.
fn encode(name: &str, fields: &[(char, u16)]) -> u16 {
    let instruction = isa::find(name).unwrap_or_else(|| panic!("spec/isa.yaml has no {name}"));
    fields.iter().fold(instruction.value, |word, &(letter, value)| word | instruction.put(letter, value))
}

fn within(value: i128, low: i128, high: i128) -> Result<i128, String> {
    if (low..=high).contains(&value) {
        Ok(value)
    } else {
        Err(format!("{value} is out of range, {low} to {high}"))
    }
}

fn once(flag: &mut bool, name: &str) -> Result<(), String> {
    if std::mem::replace(flag, true) {
        return Err(format!("{name} is given twice"));
    }
    Ok(())
}

fn one_of(names: &[&str], token: &str) -> Result<u16, String> {
    let found = names.iter().position(|n| n.eq_ignore_ascii_case(token));
    found.map(|i| i as u16).ok_or_else(|| format!("expected one of {}, found `{token}`", names.join(", ")))
}

/// The number of a name such as `L2`, if it is below `count`.
fn numbered(prefix: &str, count: u16, token: &str) -> Option<u16> {
    (0..count).find(|n| format!("{prefix}{n}").eq_ignore_ascii_case(token))
}

fn register(tokens: &mut Tokens) -> Result<u16, String> {
    let token = tokens.take("a register")?;
    let step = isa::STEPS.iter().position(|s| s.eq_ignore_ascii_case(token)).map(|i| i as u16 + 4);
    step.or_else(|| numbered("r", 8, token)).ok_or_else(|| format!("expected a register, found `{token}`"))
}

fn pin(port: &str, tokens: &mut Tokens) -> Result<u16, String> {
    let token = tokens.take("a pin")?;
    let found = (0..16).find(|&n| isa::pin_name(port, n).eq_ignore_ascii_case(token));
    found.ok_or_else(|| format!("expected {port}0 to {port}7 or uio0 to uio7, found `{token}`"))
}

fn read_step(tokens: &mut Tokens, step: &mut u16) -> Result<(), String> {
    tokens.expect("+")?;
    if *step != 0 {
        return Err("only one step is possible".to_string());
    }
    *step = one_of(&isa::STEPS[1..], tokens.name("A, B or C")?)? + 1;
    Ok(())
}

//! Where a thread can get to, and which output pins it claims there.
use crate::isa::{self, CFG_MAP, MEMORY_WORDS};
use std::collections::BTreeMap;

/// For each register the return addresses that it may hold, one bit for each address.
type Returns = [[bool; MEMORY_WORDS]; 8];

/// The pins that a reachable CFG OUTn claims, each with the index of the first such word.
///
/// The successors are those of spec/isa.md section 7.3. A JR whose register may hold something other than a
/// return address, and a path that leaves the file, are for the timing checker to refuse; here they end.
pub fn claimed_pins(words: &[u16], base: usize, entry: usize) -> BTreeMap<u16, usize> {
    let mut before: Vec<Option<Box<Returns>>> = vec![None; words.len()];
    before[entry] = Some(Box::new([[false; MEMORY_WORDS]; 8]));
    let mut work = vec![entry];
    while let Some(index) = work.pop() {
        let Some(mut returns) = before[index].clone() else { continue };
        for address in step(words[index], base + index, &mut returns) {
            let Some(target) = address.checked_sub(base).filter(|&t| t < words.len()) else { continue };
            if join(&mut before[target], &returns) {
                work.push(target);
            }
        }
    }
    let mut pins = BTreeMap::new();
    for (index, &word) in words.iter().enumerate().filter(|(i, _)| before[*i].is_some()) {
        if let Some(cfg) = isa::decode(word).filter(|i| i.name == "CFG") {
            let value = cfg.get('i', word);
            if cfg.get('r', word) < 4 && value & CFG_MAP != 0 {
                pins.entry(value & 15).or_insert(index);
            }
        }
    }
    pins
}

/// Does what the word does to `returns` and gives the addresses of its successors.
fn step(word: u16, address: usize, returns: &mut Returns) -> Vec<usize> {
    let next = (address + 1) % MEMORY_WORDS;
    let Some(instruction) = isa::decode(word) else { return vec![] };
    let get = |letter| usize::from(instruction.get(letter, word));
    match instruction.name {
        "HALT" => vec![],
        "JR" => (0..MEMORY_WORDS).filter(|&a| returns[get('s')][a]).collect(),
        "JMP" if get('c') == 0 => vec![get('a')],
        "JMP" => vec![get('a'), next],
        "JAL" => {
            returns[get('r')] = [false; MEMORY_WORDS];
            returns[get('r')][next] = true;
            vec![get('a')]
        }
        "DJNZ" => {
            returns[get('r')] = [false; MEMORY_WORDS];
            vec![get('a'), next]
        }
        "MOV" if get('d') == get('s') => vec![next],
        "LDI" | "LDIH" | "ADDI" | "ANDI" | "MOV" | "ADD" | "SUB" | "AND" | "OR" | "XOR" | "SHL" | "SHR" | "CRC"
        | "SWAP" | "GET" | "LD" => {
            returns[get('d')] = [false; MEMORY_WORDS];
            vec![next]
        }
        _ => vec![next],
    }
}

/// Adds what comes along a path. True if that is new.
fn join(before: &mut Option<Box<Returns>>, new: &Returns) -> bool {
    let Some(old) = before else {
        *before = Some(Box::new(*new));
        return true;
    };
    let mut changed = false;
    for (old, &new) in old.iter_mut().flatten().zip(new.iter().flatten()) {
        changed |= new && !*old;
        *old |= new;
    }
    changed
}

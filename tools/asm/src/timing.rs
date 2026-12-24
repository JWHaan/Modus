//! Proves that no timed instruction of a program is ever late (spec/isa.md section 7).
use crate::asm::Program;
use crate::isa::{self, MEMORY_WORDS, STEP_REGISTERS};
use crate::Error;
use std::collections::{BTreeMap, VecDeque};

/// What the certificate says about one `.thread` line.
pub struct Thread {
    pub thread: u16,
    pub entry: usize,
    pub pins: Vec<String>,
    pub events: Vec<Event>,
    pub patches: Vec<Patch>,
}

pub struct Event {
    pub line: usize,
    pub address: usize,
    pub instruction: &'static str,
    pub start_lag_max: i32,
    pub spare_cycles: i32,
}

pub struct Patch {
    pub register: String,
    pub address: usize,
    pub value: u16,
    pub low: u16,
    pub high: u16,
    pub least: Option<u16>,
}

/// The least and the greatest value that a register can have.
type Range = (i32, i32);
/// A set of addresses, one bit for each.
type Addresses = [u64; MEMORY_WORDS / 64];
/// The state before each address, or None where the program cannot get to.
type Inputs = Vec<Option<State>>;

const UNKNOWN: Range = (0, 0xffff);
/// Bounds of the lag at the start of a timed instruction.
const LATEST_PIN_OUT: i32 = -2;
const LATEST_WAIT: i32 = 13;
const EARLIEST: i32 = -32_767;

/// What a word means for the analysis. Registers are numbers, targets are addresses.
#[derive(Clone, Copy)]
enum Op {
    PinOut { step: usize },
    Wait { step: usize },
    Now(i32),
    Adv(i32),
    PutD,
    Ldi(usize, i32),
    Ldih(usize, i32),
    /// The second word of an LDW.
    Load(usize, Range),
    Andi(usize, i32),
    Addi(usize, i32),
    Mov(usize, usize),
    Shr(usize, usize),
    /// Any other write.
    Write(usize),
    Djnz(usize, usize),
    Jal(usize, usize),
    Jr(usize),
    Jump(usize),
    Branch(usize),
    Stop,
    Other,
}

#[derive(Clone, Copy, PartialEq)]
struct State {
    /// H and L of the lag; None is an infinite bound.
    high: Option<i32>,
    low: Option<i32>,
    ranges: [Range; 8],
    /// The return addresses that a register can hold; None if it can hold anything else.
    returns: [Option<Addresses>; 8],
}

struct Code {
    /// By address; None where the file has no word.
    ops: Vec<Option<Op>>,
    words: usize,
}

/// Why a program is refused, and the address to blame.
struct Fault {
    address: usize,
    message: Message,
}

enum Message {
    Late,
    TooEarly,
    Text(&'static str),
}

/// Checks every entry of a program. A `.raw` file has none.
pub fn check(program: &Program) -> Result<Vec<Thread>, Error> {
    let mut code = Code::new(program);
    let mut threads = Vec::new();
    let mut owners: BTreeMap<u16, (u16, usize)> = BTreeMap::new();
    for entry in &program.entries {
        let start = program.base + entry.word;
        let inputs = code.analyse(start);
        if let Some(fault) = code.fault(&inputs) {
            let line = program.line(fault.address);
            return Err(Error { line, message: code.explain(program, start, &inputs, &fault) });
        }
        let mut pins = BTreeMap::new();
        for (address, word) in program.addressed().filter(|&(a, _)| inputs[a].is_some()) {
            if let Some(pin) = isa::claimed_pin(word) {
                pins.entry(pin).or_insert(program.line(address));
            }
        }
        for (&pin, &line) in &pins {
            let &mut (thread, first) = owners.entry(pin).or_insert((entry.thread, line));
            if thread != entry.thread {
                let (name, other) = (isa::pin_name("uo", pin), entry.thread);
                let message = format!("thread {other} claims {name}, which thread {thread} claims on line {first}");
                return Err(Error { line, message });
            }
        }
        threads.push(Thread {
            thread: entry.thread,
            entry: start,
            pins: pins.keys().map(|&pin| isa::pin_name("uo", pin)).collect(),
            events: code.events(program, &inputs),
            patches: Vec::new(),
        });
    }
    // The least steps last: they take the most time, and a refused program needs none.
    for thread in &mut threads {
        let inputs = code.analyse(thread.entry);
        for load in &program.loads {
            let address = program.base + load.word;
            let is_step = usize::from(load.register) >= STEP_REGISTERS;
            if inputs[address].is_some() && (load.ranged || is_step) {
                thread.patches.push(Patch {
                    register: isa::register_name(load.register),
                    address,
                    value: load.value,
                    low: load.low,
                    high: load.high,
                    least: is_step.then(|| code.least(thread.entry, address + 1, load.value)),
                });
            }
        }
    }
    Ok(threads)
}

impl Code {
    fn new(program: &Program) -> Self {
        let mut ops = vec![None; MEMORY_WORDS];
        for (address, word) in program.addressed() {
            ops[address] = Some(Op::new(word));
        }
        for load in &program.loads {
            let range = (i32::from(load.low), i32::from(load.high));
            ops[program.base + load.word + 1] = Some(Op::Load(usize::from(load.register), range));
        }
        Code { ops, words: program.words.len() }
    }

    /// The rounds of section 7.3. An instruction whose input did not change has nothing new to say, so only the
    /// others are computed again.
    fn analyse(&self, entry: usize) -> Inputs {
        let widen_from = 3 * self.words + 21;
        let mut inputs: Inputs = vec![None; MEMORY_WORDS];
        inputs[entry] = Some(State::START);
        let mut arriving: Inputs = vec![None; MEMORY_WORDS];
        let mut changed = vec![entry];
        let mut count = 0;
        while !changed.is_empty() {
            count += 1;
            let mut targets = Vec::new();
            for at in changed.drain(..) {
                let (Some(op), Some(input)) = (self.ops[at], &inputs[at]) else { continue };
                let output = op.apply(at, input);
                op.successors(at, input, |to| match &mut arriving[to] {
                    _ if self.ops[to].is_none() => {}
                    Some(others) => *others = others.join(&output),
                    none => {
                        *none = Some(output);
                        targets.push(to);
                    }
                });
            }
            let mut restart = false;
            for to in targets {
                let Some(new) = arriving[to].take() else { continue };
                if let Some(old) = &mut inputs[to] {
                    let joined = old.join(&new);
                    if joined == *old {
                        continue;
                    }
                    restart |= joined.returns != old.returns;
                    *old = if count >= widen_from { joined.widened(old) } else { joined };
                } else {
                    inputs[to] = Some(new);
                    restart = true;
                }
                changed.push(to);
            }
            if restart {
                count = 0;
            }
        }
        inputs
    }

    /// The instructions that the analysis reached, each with the state before it.
    fn reached<'a>(&'a self, inputs: &'a Inputs) -> impl Iterator<Item = (usize, Op, &'a State)> {
        let all = self.ops.iter().zip(inputs).enumerate();
        all.filter_map(|(address, (op, input))| Some((address, (*op)?, input.as_ref()?)))
    }

    /// The first reached instruction that breaks a rule.
    fn fault(&self, inputs: &Inputs) -> Option<Fault> {
        self.reached(inputs).find_map(|(address, op, input)| {
            let mut found = None;
            if let Some((step, latest)) = op.timed() {
                let (high, low) = input.start(step);
                if high.is_none_or(|h| h > latest) {
                    found = Some(Message::Late);
                } else if low.is_none_or(|l| l < EARLIEST) {
                    found = Some(Message::TooEarly);
                }
            }
            if matches!(op, Op::Jr(register) if input.returns[register].is_none()) {
                found = Some(Message::Text("the register of this JR can hold something other than the return address of a JAL"));
            }
            op.successors(address, input, |to| {
                if self.ops[to].is_none() {
                    found = Some(Message::Text("execution can leave the words of this file from here"));
                } else if matches!(self.ops[to], Some(Op::Load(..))) && to != address + 1 {
                    found = Some(Message::Text("execution can go from here to the second word of an LDW"));
                }
            });
            found.map(|message| Fault { address, message })
        })
    }

    fn explain(&self, program: &Program, entry: usize, inputs: &Inputs, fault: &Fault) -> String {
        let at = fault.address;
        let late = match fault.message {
            Message::Text(text) => return text.to_string(),
            Message::Late => true,
            Message::TooEarly => false,
        };
        let timed = self.ops[at].and_then(|op| op.timed()).zip(inputs[at].as_ref());
        let ((step, latest), input) = timed.unwrap_or_else(|| panic!("address {at} has no timed instruction"));
        let name = program.instruction(at);
        let (high, low) = input.start(step);
        let mut text = match (late, high, low) {
            (true, Some(lag), _) => {
                format!("{name} can start {} cycles too late (lag {lag}, at most {latest} is allowed)", lag - latest)
            }
            (true, None, _) => format!("{name} can start any number of cycles too late: its lag has no upper bound"),
            (false, _, Some(lag)) => {
                format!("{name} can start {} cycles too early (lag {lag}, at least {EARLIEST} is allowed)", EARLIEST - lag)
            }
            (false, _, None) => format!("{name} can start any number of cycles too early: its lag has no lower bound"),
        };
        if step != 0 {
            let (low, high) = input.step(step);
            text += &format!(", with {} from {low} to {high}", isa::STEPS[step]);
        }
        let (path, exact) = self.path(entry, inputs, at, |state| if late { state.high } else { state.low });
        if !exact {
            text += ", because a loop can move the lag without end";
        }
        let lines: Vec<String> = path.iter().map(|&a| program.line(a).to_string()).collect();
        text + "; path over the lines " + &lines.join(" > ")
    }

    /// A shortest path to `at` on which its bound arises. It begins where the bound does not depend on the past: at the
    /// entry or at an instruction such as NOW. If no path gives the bound, because a loop was widened, any
    /// path is taken and the flag is false.
    fn path(&self, entry: usize, inputs: &Inputs, at: usize, bound: impl Fn(&State) -> Option<i32>) -> (Vec<usize>, bool) {
        for exact in [true, false] {
            let mut next = [None; MEMORY_WORDS];
            let mut queue = VecDeque::from([at]);
            while let Some(to) = queue.pop_front() {
                if to == entry {
                    return (follow(&next, to, at), exact);
                }
                for (from, op, input) in self.reached(inputs) {
                    let mut leads = false;
                    op.successors(from, input, |a| leads |= a == to);
                    let reached = bound(&op.apply(from, input));
                    if !leads || next[from].is_some() || (exact && Some(reached) != inputs[to].as_ref().map(&bound)) {
                        continue;
                    }
                    next[from] = Some(to);
                    let far = State { high: Some(-1 << 24), low: Some(1 << 24), ..*input };
                    if bound(&op.apply(from, &far)) == reached {
                        return (follow(&next, from, at), exact);
                    }
                    queue.push_back(from);
                }
            }
        }
        (vec![at], false)
    }

    fn events(&self, program: &Program, inputs: &Inputs) -> Vec<Event> {
        let timed = self.reached(inputs).filter_map(|(address, op, input)| {
            let (step, latest) = op.timed()?;
            let start_lag_max = input.start(step).0?;
            Some(Event {
                line: program.line(address),
                address,
                instruction: program.instruction(address),
                start_lag_max,
                spare_cycles: latest - start_lag_max,
            })
        });
        timed.collect()
    }

    /// Section 7.4: the smallest value from which on every single one up to `value` is accepted in the LDW whose second word
    /// is at `address`. A value below a bad one can be good again, so each is tried.
    fn least(&mut self, entry: usize, address: usize, value: u16) -> u16 {
        let whole = self.ops[address];
        let Some(Op::Load(register, _)) = whole else { panic!("address {address} is not in an LDW") };
        let first_bad = (0..value).rev().find(|&v| {
            self.ops[address] = Some(Op::Load(register, (i32::from(v), i32::from(v))));
            self.fault(&self.analyse(entry)).is_some()
        });
        self.ops[address] = whole;
        first_bad.map_or(0, |v| v + 1)
    }
}

/// The addresses from `from` to the next `at`.
fn follow(next: &[Option<usize>], from: usize, at: usize) -> Vec<usize> {
    let mut path = vec![from];
    let mut here = from;
    while let Some(to) = next[here].filter(|_| here != at || path.len() == 1) {
        path.push(to);
        here = to;
    }
    path
}

impl Op {
    fn new(word: u16) -> Self {
        let Some(instruction) = isa::decode(word) else { return Op::Stop };
        let get = |letter| usize::from(instruction.get(letter, word));
        let number = |letter| i32::from(instruction.get(letter, word));
        match instruction.name {
            "SET" | "OUT" => Op::PinOut { step: get('s') },
            "WAIT" => Op::Wait { step: get('s') },
            "NOW" => Op::Now(number('n')),
            "ADV" => Op::Adv(number('n')),
            "PUT" if isa::DESTINATIONS[get('p')] == "D" => Op::PutD,
            "LDI" => Op::Ldi(get('d'), number('i')),
            "LDIH" => Op::Ldih(get('d'), number('i')),
            "ANDI" => Op::Andi(get('d'), number('i')),
            "ADDI" => Op::Addi(get('d'), instruction.get_signed('i', word)),
            "MOV" if get('d') == get('s') => Op::Other,
            "MOV" => Op::Mov(get('d'), get('s')),
            "SHR" => Op::Shr(get('d'), get('s')),
            "ADD" | "SUB" | "AND" | "OR" | "XOR" | "SHL" | "CRC" | "SWAP" | "GET" | "LD" => Op::Write(get('d')),
            "DJNZ" => Op::Djnz(get('r'), get('a')),
            "JAL" => Op::Jal(get('r'), get('a')),
            "JR" => Op::Jr(get('s')),
            "JMP" if get('c') == 0 => Op::Jump(get('a')),
            "JMP" => Op::Branch(get('a')),
            "HALT" => Op::Stop,
            _ => Op::Other,
        }
    }

    /// The step of a timed instruction and the greatest lag with which it may start.
    fn timed(self) -> Option<(usize, i32)> {
        match self {
            Op::PinOut { step } => Some((step, LATEST_PIN_OUT)),
            Op::Wait { step } => Some((step, LATEST_WAIT)),
            _ => None,
        }
    }

    /// The state after the instruction at address `at`.
    fn apply(self, at: usize, input: &State) -> State {
        let mut state = *input;
        (state.high, state.low) = match self {
            Op::PinOut { .. } => (Some(-2), Some(-5)),
            Op::Wait { step } => (input.start(step).0.map(|h| h.max(5)), Some(2)),
            Op::Now(n) => (Some(-n), Some(-n)),
            Op::Adv(n) => (input.high.map(|h| h + 4 - n), input.low.map(|l| l + 4 - n)),
            Op::PutD => (None, None),
            _ => (input.high.map(|h| h + 4), input.low.map(|l| l + 4)),
        };
        let (register, range) = match self {
            Op::Ldi(d, i) => (d, (i, i)),
            Op::Ldih(d, i) => {
                let (low, high) = input.ranges[d];
                let (low, high) = if low >> 8 == high >> 8 { (low & 255, high & 255) } else { (0, 255) };
                (d, (i << 8 | low, i << 8 | high))
            }
            Op::Load(d, range) => (d, range),
            Op::Andi(d, i) => (d, (0, i.min(input.ranges[d].1))),
            Op::Addi(d, i) => {
                let (low, high) = (input.ranges[d].0 + i, input.ranges[d].1 + i);
                (d, if low >= UNKNOWN.0 && high <= UNKNOWN.1 { (low, high) } else { UNKNOWN })
            }
            Op::Mov(d, s) => (d, input.ranges[s]),
            Op::Shr(d, s) => (d, (input.ranges[s].0 >> 1, input.ranges[s].1 >> 1)),
            Op::Write(d) | Op::Djnz(d, _) | Op::Jal(d, _) => (d, UNKNOWN),
            _ => return state,
        };
        state.ranges[register] = range;
        state.returns[register] = matches!(self, Op::Jal(..)).then(|| {
            let mut only = Addresses::default();
            only[after(at) / 64] = 1 << (after(at) % 64);
            only
        });
        state
    }

    /// Calls `visit` with the address of each successor, whether or not the file has a word there.
    fn successors(self, at: usize, input: &State, mut visit: impl FnMut(usize)) {
        match self {
            Op::Stop => {}
            Op::Jump(a) | Op::Jal(_, a) => visit(a),
            Op::Branch(a) | Op::Djnz(_, a) => {
                visit(after(at));
                visit(a);
            }
            Op::Jr(register) => {
                let set = input.returns[register].unwrap_or_default();
                (0..MEMORY_WORDS).filter(|a| set[a / 64] >> (a % 64) & 1 == 1).for_each(visit);
            }
            _ => visit(after(at)),
        }
    }
}

/// The next address; after the last one comes 0.
fn after(address: usize) -> usize {
    (address + 1) % MEMORY_WORDS
}

impl State {
    const START: State = State { high: None, low: None, ranges: [(0, 0); 8], returns: [None; 8] };

    /// The range of a step; 0 is no step.
    fn step(&self, step: usize) -> Range {
        if step == 0 {
            (0, 0)
        } else {
            self.ranges[STEP_REGISTERS - 1 + step]
        }
    }

    /// The greatest and the least lag, against the new deadline, with which a timed instruction starts here.
    fn start(&self, step: usize) -> (Option<i32>, Option<i32>) {
        let (low, high) = self.step(step);
        (self.high.map(|h| h + 4 - low), self.low.map(|l| l + 4 - high))
    }

    fn join(&self, other: &State) -> State {
        let mut joined = *self;
        joined.high = self.high.zip(other.high).map(|(a, b)| a.max(b));
        joined.low = self.low.zip(other.low).map(|(a, b)| a.min(b));
        for (range, new) in joined.ranges.iter_mut().zip(&other.ranges) {
            *range = (range.0.min(new.0), range.1.max(new.1));
        }
        for (set, new) in joined.returns.iter_mut().zip(&other.returns) {
            *set = set.zip(*new).map(|(a, b)| std::array::from_fn(|i| a[i] | b[i]));
        }
        joined
    }

    /// Gives up every single value that is not the one in `old`.
    fn widened(mut self, old: &State) -> State {
        self.high = self.high.filter(|_| self.high == old.high);
        self.low = self.low.filter(|_| self.low == old.low);
        for (range, old) in self.ranges.iter_mut().zip(&old.ranges) {
            if range != old {
                *range = UNKNOWN;
            }
        }
        self
    }
}

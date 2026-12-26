
// ---- Added for formal/method: prints what the analysis above found. Nothing above this line is changed. ----

fn bound(value: Option<i32>) -> String {
    value.map_or("null".to_string(), |v| v.to_string())
}

fn set(value: &Option<Addresses>) -> String {
    // Address 255 first, as one hexadecimal number.
    value.map_or("null".to_string(), |s| format!("\"{:016x}{:016x}{:016x}{:016x}\"", s[3], s[2], s[1], s[0]))
}

/// One line of JSON: the words, the LDW and, for each entry, the state before each address that the analysis reached.
pub fn dump(program: &Program) -> Result<String, Error> {
    check(program)?;
    let code = Code::new(program);
    let entries: Vec<String> = program.entries.iter().map(|entry| {
        let start = program.base + entry.word;
        let inputs = code.analyse(start);
        let states: Vec<String> = inputs.iter().enumerate().filter_map(|(a, s)| s.as_ref().map(|s| {
            let ranges: Vec<String> = s.ranges.iter().map(|r| format!("[{},{}]", r.0, r.1)).collect();
            let returns: Vec<String> = s.returns.iter().map(set).collect();
            format!("\"{a}\":[{},{},[{}],[{}]]", bound(s.high), bound(s.low), ranges.join(","), returns.join(","))
        })).collect();
        format!("{{\"thread\":{},\"entry\":{start},\"states\":{{{}}}}}", entry.thread, states.join(","))
    }).collect();
    let loads: Vec<String> = program.loads.iter()
        .map(|l| format!("[{},{},{},{},{}]", program.base + l.word, l.register, l.value, l.low, l.high)).collect();
    let words: Vec<String> = program.words.iter().map(|w| w.to_string()).collect();
    Ok(format!("{{\"base\":{},\"words\":[{}],\"loads\":[{}],\"entries\":[{}]}}", program.base, words.join(","), loads.join(","), entries.join(",")))
}

/// What one operation does to one state: "H L|register:low,high,set ...|successors|verdict of `fault`".
fn effect(op: Op, at: usize, input: &State) -> String {
    let out = op.apply(at, input);
    let changed: Vec<String> = (0..8).filter(|&k| out.ranges[k] != input.ranges[k] || out.returns[k] != input.returns[k])
        .map(|k| format!("{k}:{},{},{}", out.ranges[k].0, out.ranges[k].1, set(&out.returns[k]))).collect();
    let mut to = Vec::new();
    op.successors(at, input, |a| to.push(a));
    to.sort();
    to.dedup();
    let to: Vec<String> = to.iter().map(|a| a.to_string()).collect();
    let mut code = Code { ops: vec![Some(Op::Other); MEMORY_WORDS], words: MEMORY_WORDS };
    code.ops[at] = Some(op);
    let mut inputs: Inputs = vec![None; MEMORY_WORDS];
    inputs[at] = Some(*input);
    let verdict = if code.fault(&inputs).is_some() { "bad" } else { "good" };
    format!("{} {}|{}|{}|{verdict}", bound(out.high), bound(out.low), changed.join(" "), to.join(","))
}

/// Reads states, one on each line: address, H, L, 16 bounds, 8 sets (64 hex digits, address 255 first, or null).
/// For each it prints the effect of all 65,536 words and then of the second word of LDW for each register with the range of register 0.
pub fn effects(states: &str, out: &mut impl std::io::Write) -> std::io::Result<()> {
    for line in states.lines() {
        let f: Vec<&str> = line.split(' ').collect();
        let number = |i: usize| f[i].parse::<i32>().ok();
        let sets = |i: usize| (f[i] != "null").then(|| std::array::from_fn(|w| {
            u64::from_str_radix(&f[i][48 - 16 * w..64 - 16 * w], 16).unwrap()
        }));
        let state = State {
            high: number(1),
            low: number(2),
            ranges: std::array::from_fn(|k| (number(3 + 2 * k).unwrap(), number(4 + 2 * k).unwrap())),
            returns: std::array::from_fn(|k| sets(19 + k)),
        };
        let at = number(0).unwrap() as usize;
        for word in 0..=0xffffu16 {
            writeln!(out, "{}", effect(Op::new(word), at, &state))?;
        }
        for register in 0..8 {
            writeln!(out, "{}", effect(Op::Load(register, state.ranges[0]), at, &state))?;
        }
    }
    Ok(())
}

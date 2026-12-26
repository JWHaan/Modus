
// ---- Added for formal/method. ----

/// `dump`: sources on stdin, separated by a zero byte; one line of JSON for each, `null` if the assembler refuses it.
/// `effects`: see timing::effects.
fn extra(command: &str) -> io::Result<()> {
    let text = io::read_to_string(io::stdin())?;
    let mut out = io::BufWriter::new(io::stdout().lock());
    if command == "effects" {
        return timing::effects(&text, &mut out);
    }
    for source in text.split('\0') {
        match asm::assemble(source).and_then(|p| timing::dump(&p)) {
            Ok(line) => writeln!(out, "{line}")?,
            Err(_) => writeln!(out, "null")?,
        }
    }
    Ok(())
}

//! The assembler of tools/asm for the page. site/tools/generate.py copies the sources of tools/asm beside this file,
//! writes `certificate.rs` with two functions cut out of its main.rs, and builds all of it for wasm32-unknown-unknown.
//! Nothing of the assembler is changed or written again here: this file only passes text in and out.
#[allow(dead_code)]
mod asm;
mod expr;
#[allow(dead_code)]
mod isa;
#[allow(dead_code)]
mod isa_table;
mod sha256;
mod timing;

const CLOCK_HZ: u32 = 60_000_000;

/// What is wrong, and the line of the input, counted from 1.
pub struct Error {
    pub line: usize,
    pub message: String,
}

include!("certificate.rs");

/// Room for `length` bytes of source. The page writes the text there and gives it back to `assemble`.
#[no_mangle]
pub extern "C" fn room(length: usize) -> *mut u8 {
    Box::into_raw(vec![0u8; length].into_boxed_slice()).cast()
}

/// The answer: 4 bytes with the length, lowest first, then text. Its first line is `ok`, `late` or `error`.
/// ok: the source line of each word, the words, the certificate. With `quick` the timing is not checked, and there is none.
/// error: line and message; the source has no words.
/// late: line and message of the timing check, then the lines and the words, which the command line tool would not write.
///
/// # Safety
/// `source` must come from `room(length)`, and only once.
#[no_mangle]
pub unsafe extern "C" fn assemble(source: *mut u8, length: usize, quick: bool) -> *mut u8 {
    let bytes = Box::from_raw(std::ptr::slice_from_raw_parts_mut(source, length));
    let text = answer(&bytes, quick);
    let mut out = (text.len() as u32).to_le_bytes().to_vec();
    out.extend(text.as_bytes());
    Box::into_raw(out.into_boxed_slice()).cast()
}

/// Gives the memory of an answer back.
///
/// # Safety
/// `answer` must come from `assemble`, and only once.
#[no_mangle]
pub unsafe extern "C" fn done(answer: *mut u8) {
    let mut length = [0u8; 4];
    std::ptr::copy_nonoverlapping(answer, length.as_mut_ptr(), 4);
    let length = u32::from_le_bytes(length) as usize + 4;
    drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(answer, length)));
}

fn answer(bytes: &[u8], quick: bool) -> String {
    let program = match asm::assemble(&String::from_utf8_lossy(bytes)) {
        Ok(program) => program,
        Err(e) => return format!("error\n{}\n{}", e.line, e.message),
    };
    let lines: Vec<String> = program.addressed().map(|(address, _)| program.line(address).to_string()).collect();
    let lines = lines.join(" ");
    let hex: String = program.words.iter().map(|w| format!("{w:04x}\n")).collect();
    let words = hex.trim_end().replace('\n', " ");
    if quick {
        return format!("ok\n{lines}\n{words}\n");
    }
    match timing::check(&program) {
        Ok(threads) => format!("ok\n{lines}\n{words}\n{}", certificate(bytes, &hex, &program, &threads)),
        Err(e) => {
            let entries: Vec<String> =
                program.entries.iter().map(|e| format!("{}:{}", e.thread, program.base + e.word)).collect();
            format!("late\n{}\n{}\n{lines}\n{words}\n{} {}", e.line, e.message, program.base, entries.join(" "))
        }
    }
}

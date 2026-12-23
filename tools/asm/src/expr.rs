//! Splits a line into tokens and computes integer expressions.
use std::collections::HashMap;

/// The tokens of one statement and the place of the next one.
pub struct Tokens<'a> {
    list: Vec<&'a str>,
    at: usize,
}

fn is_name(token: &str) -> bool {
    token.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
}

fn is_word(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

impl<'a> Tokens<'a> {
    pub fn read(code: &'a str) -> Result<Self, String> {
        let mut list = Vec::new();
        let mut rest = code.trim_ascii_start();
        while let Some(first) = rest.chars().next() {
            let after = &rest[first.len_utf8()..];
            let length = if is_word(first) || (first == '.' && is_name(after)) {
                1 + after.find(|c| !is_word(c)).unwrap_or(after.len())
            } else if rest.starts_with("..") {
                2
            } else if ":,=+-*/%()".contains(first) {
                1
            } else {
                return Err(format!("unexpected character {first:?}"));
            };
            let (token, tail) = rest.split_at(length);
            if first.is_ascii_digit() && !is_number(token) {
                return Err(format!("{token} is neither a number nor a name"));
            }
            list.push(token);
            rest = tail.trim_ascii_start();
        }
        Ok(Tokens { list, at: 0 })
    }

    pub fn peek(&self) -> Option<&'a str> {
        self.list.get(self.at).copied()
    }

    pub fn peek_second(&self) -> Option<&'a str> {
        self.list.get(self.at + 1).copied()
    }

    /// The next token, whatever it is.
    pub fn take(&mut self, wanted: &str) -> Result<&'a str, String> {
        let token = self.peek().ok_or_else(|| format!("expected {wanted} at the end of the line"))?;
        self.at += 1;
        Ok(token)
    }

    /// Steps over `text`, in either case, if it is next.
    pub fn eat(&mut self, text: &str) -> bool {
        let found = self.peek().is_some_and(|t| t.eq_ignore_ascii_case(text));
        self.at += usize::from(found);
        found
    }

    pub fn expect(&mut self, text: &str) -> Result<(), String> {
        if self.eat(text) {
            return Ok(());
        }
        Err(format!("expected `{text}` {}", self.place()))
    }

    pub fn end(&self) -> Result<(), String> {
        match self.peek() {
            None => Ok(()),
            Some(_) => Err(format!("expected the end of the statement {}", self.place())),
        }
    }

    fn place(&self) -> String {
        self.peek().map_or("at the end of the line".to_string(), |t| format!("before `{t}`"))
    }

    pub fn name(&mut self, wanted: &str) -> Result<&'a str, String> {
        let token = self.take(wanted)?;
        if is_name(token) {
            Ok(token)
        } else {
            Err(format!("expected {wanted}, found `{token}`"))
        }
    }

    pub fn number(&mut self) -> Result<i128, String> {
        let token = self.take("a number")?;
        if !is_number(token) {
            return Err(format!("expected a number, found `{token}`"));
        }
        let parsed = match hex_digits(token) {
            Some(digits) => i128::from_str_radix(digits, 16),
            None => token.parse(),
        };
        parsed.map_err(|_| format!("{token} is out of range"))
    }

    /// Reads the longest expression. It keeps its own stack, so no depth of brackets can overflow the program's.
    pub fn expression(&mut self, constants: &HashMap<String, i128>) -> Result<i128, String> {
        let mut values: Vec<i128> = Vec::new();
        let mut waiting: Vec<&str> = Vec::new(); // operators and open brackets
        loop {
            while let Some(sign) = self.peek().filter(|t| ["-", "("].contains(t)) {
                waiting.push(if sign == "-" { NEGATE } else { sign });
                self.at += 1;
            }
            values.push(match self.peek().filter(|t| is_name(t)) {
                Some(name) => {
                    self.at += 1;
                    *constants.get(name).ok_or_else(|| format!("constant {name} is not defined on an earlier line"))?
                }
                None => self.number()?,
            });
            while self.peek() == Some(")") && waiting.contains(&"(") {
                self.at += 1;
                while let Some(operator) = waiting.pop().filter(|&o| o != "(") {
                    apply(operator, &mut values)?;
                }
            }
            let next = self.peek().filter(|t| ["+", "-", "*", "/", "%"].contains(t));
            let strength = next.map_or(1, binding);
            while let Some(operator) = waiting.pop_if(|o| binding(o) >= strength) {
                apply(operator, &mut values)?;
            }
            let Some(operator) = next else { break };
            waiting.push(operator);
            self.at += 1;
        }
        match values.pop() {
            Some(value) if waiting.is_empty() => Ok(value),
            _ => Err(format!("expected `)` {}", self.place())),
        }
    }
}

fn hex_digits(token: &str) -> Option<&str> {
    token.strip_prefix("0x").or_else(|| token.strip_prefix("0X"))
}

fn is_number(token: &str) -> bool {
    match hex_digits(token) {
        Some(digits) => !digits.is_empty() && digits.bytes().all(|b| b.is_ascii_hexdigit()),
        None => !token.is_empty() && token.bytes().all(|b| b.is_ascii_digit()),
    }
}

const NEGATE: &str = "negate";

fn binding(operator: &str) -> u8 {
    match operator {
        "(" => 0,
        "+" | "-" => 1,
        NEGATE => 3,
        _ => 2,
    }
}

fn apply(operator: &str, values: &mut Vec<i128>) -> Result<(), String> {
    const MISSING: &str = "an operand is missing";
    let b = values.pop().ok_or(MISSING)?;
    let result = if operator == NEGATE {
        b.checked_neg()
    } else {
        let a = values.pop().ok_or(MISSING)?;
        if b == 0 && matches!(operator, "/" | "%") {
            return Err("division by 0".to_string());
        }
        // `/` rounds down, and a = (a / b) * b + a % b.
        let below = a.checked_rem(b).is_some_and(|r| r != 0) && (a < 0) != (b < 0);
        match operator {
            "+" => a.checked_add(b),
            "-" => a.checked_sub(b),
            "*" => a.checked_mul(b),
            "/" => a.checked_div(b).map(|q| q - i128::from(below)),
            _ => a.checked_rem(b).map(|r| if below { r + b } else { r }),
        }
    };
    values.push(result.ok_or("a value in the expression is too large")?);
    Ok(())
}

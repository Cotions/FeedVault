//! JSON as Flask's jsonify writes it, byte for byte: keys sorted, ASCII
//! only (``\uXXXX``, surrogate pairs above the BMP), no spaces, floats as
//! Python's repr, and a final newline. The ETag is the SHA-1 of these bytes,
//! so the same body here and there means the same ETag.

use std::fmt::Write;

/// A JSON value as the backend's Python builds it.
#[derive(Clone, Debug, PartialEq)]
pub enum J {
    Null,
    Bool(bool),
    Int(i64),
    Float(f64),
    Str(String),
    Arr(Vec<J>),
    /// Keys in any order: they are sorted when written (sort_keys=True).
    Obj(Vec<(String, J)>),
}

/// The cases Python would write and this does not: the request goes to the
/// backend instead.
#[derive(Debug)]
pub struct Unsupported;

impl From<&str> for J {
    fn from(s: &str) -> J {
        J::Str(s.to_string())
    }
}

impl From<String> for J {
    fn from(s: String) -> J {
        J::Str(s)
    }
}

impl From<i64> for J {
    fn from(n: i64) -> J {
        J::Int(n)
    }
}

impl From<bool> for J {
    fn from(b: bool) -> J {
        J::Bool(b)
    }
}

impl<T: Into<J>> From<Option<T>> for J {
    fn from(v: Option<T>) -> J {
        v.map_or(J::Null, Into::into)
    }
}

/// An object from (key, value) pairs.
pub fn obj<const N: usize>(pairs: [(&str, J); N]) -> J {
    J::Obj(pairs.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}

impl J {
    /// Sets ``key`` in an object, replacing it (dict assignment).
    pub fn set(&mut self, key: &str, value: J) {
        if let J::Obj(pairs) = self {
            match pairs.iter_mut().find(|(k, _)| k == key) {
                Some(slot) => slot.1 = value,
                None => pairs.push((key.to_string(), value)),
            }
        }
    }
}

/// Python's repr() of a finite float: the shortest digits that read back
/// the same, in positional notation from 1e-4 up to 1e16 and scientific
/// (``1e+16``, ``1.5e-05``) outside.
pub fn py_float(x: f64) -> Result<String, Unsupported> {
    if !x.is_finite() {
        return Err(Unsupported); // NaN, Infinity: valid for Python's json, not worth reproducing
    }
    if x == 0.0 {
        return Ok(if x.is_sign_negative() { "-0.0" } else { "0.0" }.to_string());
    }
    // Rust's {:e} gives the shortest round-trip digits too: d.ddddde±N.
    let sci = format!("{:e}", x);
    let (mant, exp) = sci.split_once('e').ok_or(Unsupported)?;
    let exp: i32 = exp.parse().map_err(|_| Unsupported)?;
    let (neg, mant) = match mant.strip_prefix('-') {
        Some(m) => (true, m),
        None => (false, mant),
    };
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let mut out = String::new();
    if neg {
        out.push('-');
    }
    if (-4..16).contains(&exp) {
        if exp >= 0 {
            let int_len = exp as usize + 1;
            if digits.len() <= int_len {
                out.push_str(&digits);
                out.extend(std::iter::repeat('0').take(int_len - digits.len()));
                out.push_str(".0");
            } else {
                out.push_str(&digits[..int_len]);
                out.push('.');
                out.push_str(&digits[int_len..]);
            }
        } else {
            out.push_str("0.");
            out.extend(std::iter::repeat('0').take((-exp - 1) as usize));
            out.push_str(&digits);
        }
    } else {
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        let _ = write!(out, "e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs());
    }
    Ok(out)
}

fn write_str(out: &mut String, s: &str) {
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            _ => {
                let mut buf = [0u16; 2];
                for unit in c.encode_utf16(&mut buf) {
                    let _ = write!(out, "\\u{:04x}", unit);
                }
            }
        }
    }
    out.push('"');
}

fn write(out: &mut String, v: &J) -> Result<(), Unsupported> {
    match v {
        J::Null => out.push_str("null"),
        J::Bool(true) => out.push_str("true"),
        J::Bool(false) => out.push_str("false"),
        J::Int(n) => {
            let _ = write!(out, "{n}");
        }
        J::Float(x) => out.push_str(&py_float(*x)?),
        J::Str(s) => write_str(out, s),
        J::Arr(items) => {
            out.push('[');
            for (i, item) in items.iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write(out, item)?;
            }
            out.push(']');
        }
        J::Obj(pairs) => {
            let mut sorted: Vec<&(String, J)> = pairs.iter().collect();
            sorted.sort_by(|a, b| a.0.cmp(&b.0));
            if sorted.windows(2).any(|w| w[0].0 == w[1].0) {
                return Err(Unsupported); // a dict cannot hold a key twice
            }
            out.push('{');
            for (i, (k, val)) in sorted.into_iter().enumerate() {
                if i > 0 {
                    out.push(',');
                }
                write_str(out, k);
                out.push(':');
                write(out, val)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

/// The body jsonify makes of ``v``.
pub fn dumps(v: &J) -> Result<Vec<u8>, Unsupported> {
    let mut out = String::with_capacity(4096);
    write(&mut out, v)?;
    out.push('\n');
    Ok(out.into_bytes())
}

/// json.loads of a stored JSON text, for the shapes the backend keeps
/// (hashtags, side files): None for what Python would read differently
/// (NaN, huge numbers, lone surrogates are refused by serde_json already).
pub fn loads(text: &str) -> Result<J, Unsupported> {
    fn conv(v: serde_json::Value) -> Result<J, Unsupported> {
        Ok(match v {
            serde_json::Value::Null => J::Null,
            serde_json::Value::Bool(b) => J::Bool(b),
            serde_json::Value::Number(n) => {
                if let Some(i) = n.as_i64() {
                    J::Int(i)
                } else if n.is_f64() {
                    J::Float(n.as_f64().ok_or(Unsupported)?)
                } else {
                    return Err(Unsupported); // an integer past i64: Python keeps it whole
                }
            }
            serde_json::Value::String(s) => J::Str(s),
            serde_json::Value::Array(a) => J::Arr(a.into_iter().map(conv).collect::<Result<_, _>>()?),
            serde_json::Value::Object(o) => J::Obj(
                o.into_iter()
                    .map(|(k, v)| Ok((k, conv(v)?)))
                    .collect::<Result<_, _>>()?,
            ),
        })
    }
    let v: serde_json::Value = serde_json::from_str(text).map_err(|_| Unsupported)?;
    conv(v)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn floats_as_python_writes_them() {
        for (x, s) in [
            (1.0, "1.0"),
            (0.1, "0.1"),
            (-2.5, "-2.5"),
            (1e16, "1e+16"),
            (1.5e-5, "1.5e-05"),
            (0.0001, "0.0001"),
            (123456789012345.6, "123456789012345.6"),
            (1e22, "1e+22"),
            (1.7976931348623157e308, "1.7976931348623157e+308"),
            (5e-324, "5e-324"),
            (1234.5, "1234.5"),
            (100.0, "100.0"),
        ] {
            assert_eq!(py_float(x).unwrap(), s, "{x}");
        }
    }

    #[test]
    fn strings_and_keys_as_jsonify() {
        let v = obj([
            ("b", J::from("é \u{1F33F} \"q\" \\ \n\t\u{1} \u{7f}")),
            ("a", J::Arr(vec![J::Null, J::Bool(true), J::Int(-3)])),
        ]);
        assert_eq!(
            String::from_utf8(dumps(&v).unwrap()).unwrap(),
            "{\"a\":[null,true,-3],\"b\":\"\\u00e9 \\ud83c\\udf3f \\\"q\\\" \\\\ \\n\\t\\u0001 \\u007f\"}\n"
        );
    }
}

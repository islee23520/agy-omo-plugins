//! Quote-aware shell command tokenizer and segment splitter.

pub fn strip_quotes(tok: &str) -> &str {
    let b = tok.as_bytes();
    if b.len() >= 2
        && ((b[0] == b'"' && b[b.len() - 1] == b'"') || (b[0] == b'\'' && b[b.len() - 1] == b'\''))
    {
        &tok[1..b.len() - 1]
    } else {
        tok
    }
}

pub fn split_segments(cmd: &str) -> Vec<Vec<String>> {
    let mut segs = Vec::new();
    let mut cur_seg = Vec::new();
    let mut cur_tok = String::new();
    let mut quote: Option<char> = None;
    let mut escaped = false;
    let mut chars = cmd.chars().peekable();
    while let Some(ch) = chars.next() {
        if escaped {
            cur_tok.push(ch);
            escaped = false;
            continue;
        }
        if let Some(q) = quote {
            cur_tok.push(ch);
            if ch == '\\' && q == '"' {
                escaped = true;
            } else if ch == q {
                quote = None;
            }
            continue;
        }
        match ch {
            '\\' => {
                cur_tok.push(ch);
                escaped = true;
            }
            '"' | '\'' => {
                quote = Some(ch);
                cur_tok.push(ch);
            }
            ';' | '\n' => flush_segment(&mut segs, &mut cur_seg, &mut cur_tok),
            '&' | '|' => {
                if chars.peek() == Some(&ch) {
                    let _ = chars.next();
                }
                flush_segment(&mut segs, &mut cur_seg, &mut cur_tok);
            }
            c if c.is_whitespace() => {
                if !cur_tok.is_empty() {
                    cur_seg.push(std::mem::take(&mut cur_tok));
                }
            }
            _ => cur_tok.push(ch),
        }
    }
    flush_segment(&mut segs, &mut cur_seg, &mut cur_tok);
    segs
}

fn flush_segment(segs: &mut Vec<Vec<String>>, cur_seg: &mut Vec<String>, cur_tok: &mut String) {
    if !cur_tok.is_empty() {
        cur_seg.push(std::mem::take(cur_tok));
    }
    if !cur_seg.is_empty() {
        segs.push(std::mem::take(cur_seg));
    }
}

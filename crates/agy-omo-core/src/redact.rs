//! UTF-8-safe secret and personal-path redactor.

use std::borrow::Cow;

const TOKEN_PREFIXES: &[&[u8]] = &[
    b"ghp_",
    b"gho_",
    b"ghu_",
    b"ghs_",
    b"ghr_",
    b"github_pat_",
    b"sk-ant-",
    b"sk-proj-",
    b"sk-",
    b"AIza",
    b"AKIA",
    b"ASIA",
    b"xoxb-",
    b"xoxp-",
    b"xoxa-",
    b"xoxs-",
    b"glpat-",
    b"npm_",
    b"pypi-",
    b"eyJhbGciOi",
];

fn is_token_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'.' | b'+' | b'/' | b'=' | b'~')
}

fn redact_prefixed_tokens(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let bytes = input.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        let matched = TOKEN_PREFIXES.iter().find(|&&p| bytes[i..].starts_with(p));
        if let Some(&prefix) = matched {
            let mut end = i + prefix.len();
            while end < bytes.len() && is_token_char(bytes[end]) {
                end += 1;
            }
            if end - i >= prefix.len() + 8 {
                out.push_str("[REDACTED]");
                i = end;
                continue;
            }
        }
        if let Some(ch) = input[i..].chars().next() {
            out.push(ch);
            i += ch.len_utf8();
        } else {
            break;
        }
    }
    out
}

fn is_bearer_header_at(bytes: &[u8], i: usize) -> bool {
    bytes.len() >= i + 7
        && bytes[i..i + 6].eq_ignore_ascii_case(b"bearer")
        && matches!(bytes[i + 6], b' ' | b'\t')
}

fn redact_bearer_and_url_creds(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let bytes = input.as_bytes();
    let mut i = 0;
    while i < bytes.len() {
        if is_bearer_header_at(bytes, i) {
            let mut tok_start = i + 6;
            while tok_start < bytes.len() && matches!(bytes[tok_start], b' ' | b'\t') {
                tok_start += 1;
            }
            let mut end = tok_start;
            while end < bytes.len() && is_token_char(bytes[end]) {
                end += 1;
            }
            if end > tok_start {
                out.push_str("Bearer [REDACTED]");
                i = end;
                continue;
            }
        }
        if bytes[i..].starts_with(b"://") {
            out.push_str("://");
            i += 3;
            let after = &input[i..];
            if let Some(at_pos) = after.find('@') {
                let creds = &after[..at_pos];
                if !creds.is_empty()
                    && creds.contains(':')
                    && !creds.contains('/')
                    && !creds.contains(' ')
                {
                    out.push_str("[REDACTED]@");
                    i += at_pos + 1;
                }
            }
            continue;
        }
        if let Some(ch) = input[i..].chars().next() {
            out.push(ch);
            i += ch.len_utf8();
        } else {
            break;
        }
    }
    out
}

fn redact_pem_blocks(input: &str) -> Cow<'_, str> {
    if !input.contains("-----BEGIN ") {
        return Cow::Borrowed(input);
    }
    let mut out = String::with_capacity(input.len());
    let mut rest = input;
    while let Some(start) = rest.find("-----BEGIN ") {
        out.push_str(&rest[..start]);
        let after = &rest[start..];
        if let Some(end_marker) = after.find("-----END ")
            && let Some(line_end) = after[end_marker..].find("-----")
        {
            let tail_start = end_marker + line_end + 5;
            let final_end = after[tail_start..]
                .find("-----")
                .map_or(after.len(), |p| tail_start + p + 5);
            out.push_str("[REDACTED_PEM]");
            rest = &after[final_end..];
        } else {
            out.push_str("[REDACTED_PEM]");
            rest = "";
        }
    }
    out.push_str(rest);
    Cow::Owned(out)
}

fn redact_home_paths(input: &str) -> String {
    let mut text = input.to_owned();
    for env_key in ["HOME", "USERPROFILE"] {
        if let Ok(val) = std::env::var(env_key) {
            let trimmed = val.trim();
            if trimmed.len() >= 4 {
                text = text.replace(trimmed, "~");
                let fwd = trimmed.replace('\\', "/");
                if fwd != trimmed {
                    text = text.replace(&fwd, "~");
                }
            }
        }
    }
    text
}

/// Redact PEM private keys, vendor API/OAuth tokens, Bearer headers, URL credentials, and home paths.
pub fn redact_text(input: &str) -> String {
    let step1 = redact_pem_blocks(input);
    let step2 = redact_bearer_and_url_creds(&step1);
    let step3 = redact_prefixed_tokens(&step2);
    redact_home_paths(&step3)
}

#[cfg(test)]
mod tests {
    use super::redact_text;

    #[test]
    fn redacts_tokens_bearer_urls_pem_and_multibyte_utf8() {
        let sample = "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.aaa.bbb https://alice:s3cr3t@example.com ghp_1234567890abcdef1234";
        let clean = redact_text(sample);
        assert!(!clean.contains("eyJhbGciOi"));
        assert!(!clean.contains("s3cr3t"));
        assert!(!clean.contains("ghp_123456"));
        assert!(clean.contains("Bearer [REDACTED]"));
        assert!(clean.contains("https://[REDACTED]@example.com"));

        let pem = "pre -----BEGIN PRIVATE KEY-----\nMIIE...\n-----END PRIVATE KEY----- post";
        assert_eq!(redact_text(pem), "pre [REDACTED_PEM] post");

        let ko = "안녕하세요 🚀 Bearer   my_double~space_secret_999 및 Bearer\t\ttab_secret~12345 토큰 ghp_1234567890abcdef1234";
        let ko_clean = redact_text(ko);
        assert!(ko_clean.contains("안녕하세요 🚀 Bearer [REDACTED]"));
        assert!(!ko_clean.contains("my_double"));
        assert!(!ko_clean.contains("space_secret_999"));
        assert!(!ko_clean.contains("tab_secret"));
        assert!(!ko_clean.contains("12345"));
        assert!(!ko_clean.contains("ghp_123456"));
    }
}

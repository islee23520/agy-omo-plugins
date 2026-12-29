//! Formatting, width measurement, prefs/cache path resolution, and detached probe spawning.

use serde_json::Value;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
#[cfg(not(windows))]
use std::process::{Command, Stdio};

pub const RESET: &str = "\x1b[0m";
pub const DIM: &str = "\x1b[2m";
pub const GREEN: &str = "\x1b[32m";
pub const YELLOW: &str = "\x1b[33m";
pub const RED: &str = "\x1b[31m";
pub const CYAN: &str = "\x1b[36m";
pub const MAGENTA: &str = "\x1b[35m";
pub const PIPE_SEP: &str = " \x1b[2m│\x1b[0m ";
pub const DOT_SEP: &str = " \x1b[2m·\x1b[0m ";

pub fn home_dir() -> PathBuf {
    for key in ["HOME", "USERPROFILE"] {
        if let Ok(v) = std::env::var(key) {
            let trimmed = v.trim();
            if !trimmed.is_empty() {
                return PathBuf::from(trimmed);
            }
        }
    }
    PathBuf::from(".")
}

pub fn prefs_path() -> PathBuf {
    if let Ok(v) = std::env::var("OMO_STATUSLINE_PREFS_PATH") {
        let t = v.trim();
        if !t.is_empty() {
            return PathBuf::from(t);
        }
    }
    home_dir()
        .join(".gemini")
        .join("antigravity-cli")
        .join("statusline-prefs.json")
}

pub fn cli_dir() -> PathBuf {
    prefs_path().parent().map_or_else(
        || home_dir().join(".gemini").join("antigravity-cli"),
        Path::to_path_buf,
    )
}

pub fn snapshot_path() -> PathBuf {
    if let Ok(v) = std::env::var("OMO_STATUSLINE_SNAPSHOT_PATH") {
        let t = v.trim();
        if !t.is_empty() {
            return PathBuf::from(t);
        }
    }
    cli_dir().join("statusline-last.json")
}

pub fn settings_path() -> PathBuf {
    if let Ok(v) = std::env::var("OMO_AGY_SETTINGS_PATH") {
        let t = v.trim();
        if !t.is_empty() {
            return PathBuf::from(t);
        }
    }
    cli_dir().join("settings.json")
}

pub fn cache_path(env_key: &str, filename: &str) -> PathBuf {
    if let Ok(v) = std::env::var(env_key) {
        let t = v.trim();
        if !t.is_empty() {
            return PathBuf::from(t);
        }
    }
    cli_dir().join("cache").join(filename)
}

pub fn no_color() -> bool {
    if let Ok(v) = std::env::var("NO_COLOR")
        && !v.trim().is_empty()
    {
        return true;
    }
    std::env::var("TERM").is_ok_and(|t| t == "dumb")
}

pub fn read_json_file(path: &Path) -> Option<Value> {
    let raw = fs::read_to_string(path).ok()?;
    let trimmed = raw.strip_prefix('\u{feff}').unwrap_or(&raw);
    if trimmed.trim().is_empty() {
        return None;
    }
    serde_json::from_str(trimmed).ok()
}

pub fn strip_jsonc_comments(text: &str) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    let mut in_str = false;
    let mut esc = false;
    while i < bytes.len() {
        let b = bytes[i];
        if in_str {
            out.push(char::from(b));
            if esc {
                esc = false;
            } else if b == b'\\' {
                esc = true;
            } else if b == b'"' {
                in_str = false;
            }
            i += 1;
            continue;
        }
        if b == b'"' {
            in_str = true;
            out.push('"');
            i += 1;
        } else if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'/' {
            i += 2;
            while i < bytes.len() && bytes[i] != b'\n' {
                i += 1;
            }
        } else if b == b'/' && i + 1 < bytes.len() && bytes[i + 1] == b'*' {
            i += 2;
            while i + 1 < bytes.len() && !(bytes[i] == b'*' && bytes[i + 1] == b'/') {
                i += 1;
            }
            i = (i + 2).min(bytes.len());
        } else {
            out.push(char::from(b));
            i += 1;
        }
    }
    out
}

pub fn disabled_harnesses() -> HashSet<String> {
    let mut out = HashSet::new();
    let cfg_path = std::env::var("OMO_AGY_CONFIG_PATH")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map_or_else(
            || home_dir().join(".omo").join("agy-omo.jsonc"),
            PathBuf::from,
        );
    let Ok(raw) = fs::read_to_string(cfg_path) else {
        return out;
    };
    let clean = strip_jsonc_comments(raw.strip_prefix('\u{feff}').unwrap_or(&raw));
    let Ok(val) = serde_json::from_str::<Value>(&clean) else {
        return out;
    };
    let arr = val
        .get("cross_harness")
        .and_then(|c| c.get("disabled_harnesses"))
        .and_then(Value::as_array);
    if let Some(items) = arr {
        for item in items {
            if let Some(s) = item.as_str() {
                let low = s.trim().to_ascii_lowercase();
                if !low.is_empty() {
                    out.insert(low);
                }
            }
        }
    }
    out
}

pub fn strip_ansi(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\x1b' && chars.peek() == Some(&'[') {
            let _ = chars.next();
            for c in chars.by_ref() {
                if c == 'm' || c.is_ascii_alphabetic() {
                    break;
                }
            }
            continue;
        }
        out.push(ch);
    }
    out
}

fn char_width(ch: char) -> usize {
    let cp = u32::from(ch);
    if cp < 0x20 || cp == 0x7f {
        return 0;
    }
    if cp < 0x7f {
        return 1;
    }
    if matches!(
        cp,
        0x1100..=0x115F
            | 0x2E80..=0x303E
            | 0x3041..=0x33FF
            | 0x3400..=0x4DBF
            | 0x4E00..=0xA4CF
            | 0xAC00..=0xD7A3
            | 0xF900..=0xFAFF
            | 0xFE10..=0xFE6F
            | 0xFF00..=0xFF60
            | 0xFFE0..=0xFFE6
            | 0x1F300..=0x1FAFF
    ) {
        2
    } else {
        1
    }
}

pub fn vis_width(text: &str) -> usize {
    strip_ansi(text).chars().map(char_width).sum()
}

pub fn vis_trunc(text: &str, max_cols: usize) -> String {
    let limit = max_cols.max(1);
    if vis_width(text) <= limit {
        return text.to_owned();
    }
    let mut out = String::new();
    let mut vis = 0usize;
    let mut has_ansi = false;
    let mut chars = text.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\x1b' && chars.peek() == Some(&'[') {
            has_ansi = true;
            out.push(ch);
            if let Some(br) = chars.next() {
                out.push(br);
            }
            for c in chars.by_ref() {
                out.push(c);
                if c == 'm' || c.is_ascii_alphabetic() {
                    break;
                }
            }
            continue;
        }
        let cw = char_width(ch);
        if vis + cw > limit.saturating_sub(1) {
            break;
        }
        out.push(ch);
        vis += cw;
    }
    out.push('…');
    if has_ansi {
        out.push_str(RESET);
    }
    out
}

pub fn jround(val: f64) -> i64 {
    if !val.is_finite() {
        return 0;
    }
    let rounded = if val >= 0.0 {
        (val + 0.5).floor()
    } else {
        -((-val) + 0.5).floor()
    };
    #[allow(clippy::cast_possible_truncation)]
    let out = rounded as i64;
    out
}

pub fn fmt_tok(val: f64) -> String {
    if val >= 1_000_000.0 {
        let tenths = jround(val / 100_000.0);
        if tenths % 10 == 0 {
            format!("{}M", tenths / 10)
        } else {
            format!("{}.{}M", tenths / 10, (tenths % 10).abs())
        }
    } else if val >= 1_000.0 {
        format!("{}k", jround(val / 1_000.0))
    } else {
        format!("{}", jround(val))
    }
}

pub fn fmt_usd(val: f64) -> String {
    let cents = jround(val * 100.0).max(0);
    format!("{}.{:02}", cents / 100, cents % 100)
}

pub fn fmt_dur(sec: f64) -> String {
    let s = if sec.is_finite() && sec > 0.0 {
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        {
            sec.floor() as u64
        }
    } else {
        0
    };
    if s >= 86_400 {
        format!("{}d{}h", s / 86_400, (s % 86_400) / 3_600)
    } else if s >= 3_600 {
        format!("{}h{}m", s / 3_600, (s % 3_600) / 60)
    } else {
        let mins = if sec.is_finite() && sec > 0.0 {
            #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
            {
                (sec / 60.0).ceil().max(1.0) as u64
            }
        } else {
            1
        };
        format!("{mins}m")
    }
}

pub fn pct_rem_color(p: i64) -> &'static str {
    if p < 20 {
        RED
    } else if p < 50 {
        YELLOW
    } else {
        GREEN
    }
}

pub fn pct_used_color(p: f64) -> &'static str {
    if p >= 85.0 {
        RED
    } else if p >= 60.0 {
        YELLOW
    } else {
        GREEN
    }
}

pub fn bar_width_for(mode: &str, avail: usize, override_w: usize) -> usize {
    if mode == "off" || mode == "compact" {
        return 0;
    }
    if override_w > 0 {
        return override_w.min(12);
    }
    if mode == "detail" {
        if avail >= 100 {
            8
        } else if avail >= 65 {
            5
        } else {
            3
        }
    } else if avail >= 115 {
        5
    } else if avail >= 85 {
        4
    } else if avail >= 65 {
        3
    } else {
        0
    }
}

pub fn render_bar(pct: i64, width: usize) -> String {
    if width == 0 {
        return String::new();
    }
    let clamped = pct.clamp(0, 100);
    #[allow(
        clippy::cast_precision_loss,
        clippy::cast_possible_truncation,
        clippy::cast_sign_loss
    )]
    let filled = ((clamped as f64) * (width as f64) / 100.0).round() as usize;
    let f = filled.min(width);
    let e = width.saturating_sub(f);
    format!(
        "{}{}{}{}{}",
        pct_rem_color(clamped),
        "█".repeat(f),
        DIM,
        "░".repeat(e),
        RESET
    )
}

pub fn render_fine_bar(pct: f64, width: usize) -> String {
    if width == 0 {
        return String::new();
    }
    let clamped = pct.clamp(0.0, 100.0);
    #[allow(
        clippy::cast_precision_loss,
        clippy::cast_possible_truncation,
        clippy::cast_sign_loss
    )]
    let filled = (clamped * (width as f64) / 100.0).round() as usize;
    let f = filled.min(width);
    let e = width.saturating_sub(f);
    format!(
        "{}{}{}{}{}",
        pct_used_color(clamped),
        "█".repeat(f),
        DIM,
        "░".repeat(e),
        RESET
    )
}

pub fn pack_sections(sections: &[(Vec<String>, &str)], avail: usize) -> Vec<String> {
    let lim = avail.max(24);
    let mut lines: Vec<String> = Vec::new();
    let mut cur = String::new();
    let mut cur_w = 0usize;
    for (items, sep) in sections {
        let sep_w = vis_width(sep);
        let pipe_w = vis_width(PIPE_SEP);
        let mut first_in_sec = true;
        for item in items {
            if item.is_empty() {
                continue;
            }
            let iw = vis_width(item);
            if cur.is_empty() {
                cur = if iw > lim {
                    vis_trunc(item, lim)
                } else {
                    item.clone()
                };
                cur_w = vis_width(&cur);
            } else {
                let joiner = if first_in_sec { PIPE_SEP } else { sep };
                let jw = if first_in_sec { pipe_w } else { sep_w };
                if cur_w + jw + iw <= lim {
                    cur.push_str(joiner);
                    cur.push_str(item);
                    cur_w += jw + iw;
                } else {
                    lines.push(cur);
                    cur = if iw > lim {
                        vis_trunc(item, lim)
                    } else {
                        item.clone()
                    };
                    cur_w = vis_width(&cur);
                }
            }
            first_in_sec = false;
        }
    }
    if !cur.is_empty() {
        lines.push(cur);
    }
    lines
}

#[cfg(windows)]
pub fn spawn_probe_detached(_flag: &str, _lock_name: &str, _cooldown_secs: f64, _now: f64) -> bool {
    false
}

#[cfg(not(windows))]
pub fn spawn_probe_detached(flag: &str, lock_name: &str, cooldown_secs: f64, now: f64) -> bool {
    if std::env::var("PYTEST_CURRENT_TEST").is_ok_and(|v| !v.trim().is_empty()) {
        return false;
    }
    let lock = cli_dir().join("cache").join(lock_name);
    if let Ok(meta) = fs::metadata(&lock)
        && let Ok(mt) = meta.modified()
        && let Ok(dur) = mt.duration_since(std::time::UNIX_EPOCH)
        && (now - dur.as_secs_f64()) < cooldown_secs
    {
        return false;
    }
    let probe = cli_dir().join("statusline_quota_probes.py");
    if !probe.is_file() {
        return false;
    }
    if let Some(parent) = lock.parent() {
        let _ok = fs::create_dir_all(parent).is_ok();
    }
    let _ok = fs::write(&lock, format!("{now:.0}\n")).is_ok();
    let mut cmd = Command::new("python3");
    cmd.args(["-X", "utf8", "-I"])
        .arg(&probe)
        .arg(flag)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    cmd.spawn().is_ok()
}

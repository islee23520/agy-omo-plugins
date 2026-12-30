//! Lock-free hook state store binary-compatible with Python `hook_state.py`.

use crate::sha256::sha256_prefix;
use crate::types::{ConvId, CoreError};
use serde_json::Value;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn surface_base() -> PathBuf {
    if let Ok(val) = std::env::var("OMO_SURFACE_BASE") {
        let trimmed = val.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    if let Ok(val) = std::env::var("TMPDIR") {
        let trimmed = val.trim();
        if !trimmed.is_empty() && Path::new(trimmed).is_dir() {
            return PathBuf::from(trimmed).join("omo-native-surface");
        }
    }
    std::env::temp_dir().join("omo-native-surface")
}

pub fn conv_dir_readonly(conv_id: &ConvId) -> PathBuf {
    surface_base().join(sha256_prefix(conv_id.as_str(), 24))
}

pub fn conv_dir(conv_id: &ConvId) -> Result<PathBuf, CoreError> {
    let root = conv_dir_readonly(conv_id);
    for sub in ["", "advisories", "receipts", "reads", "wm"] {
        let dir = if sub.is_empty() {
            root.clone()
        } else {
            root.join(sub)
        };
        fs::create_dir_all(&dir)?;
    }
    Ok(root)
}

fn normcase_realpath(path: &Path) -> String {
    let resolved = fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let text = resolved.to_string_lossy();
    #[cfg(windows)]
    {
        let stripped = if let Some(unc) = text.strip_prefix(r"\\?\UNC\") {
            format!(r"\\{unc}")
        } else {
            text.strip_prefix(r"\\?\").unwrap_or(&text).to_owned()
        };
        stripped.replace('/', "\\").to_lowercase()
    }
    #[cfg(not(windows))]
    {
        text.into_owned()
    }
}

pub fn path_hash16(path: &Path) -> String {
    sha256_prefix(&normcase_realpath(path), 16)
}

pub fn has_read_flag(conv_id: &ConvId, path: &Path) -> bool {
    conv_dir_readonly(conv_id)
        .join("reads")
        .join(format!("{}.flag", path_hash16(path)))
        .is_file()
}

pub fn has_memory_persona_marker(conv_id: &ConvId) -> bool {
    let root = surface_base().join(sha256_prefix(conv_id.as_str(), 24));
    root.join("memory_persona.json").is_file()
}

pub fn mark_read_flag(conv_id: &ConvId, path: &Path) -> Result<(), CoreError> {
    let flag = conv_dir(conv_id)?
        .join("reads")
        .join(format!("{}.flag", path_hash16(path)));
    if !flag.is_file() {
        atomic_write_bytes(&flag, b"")?;
    }
    Ok(())
}

pub fn now_unix_nanos() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos())
}

pub fn now_unix_secs_f64() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

fn rename_atomic(tmp: &Path, target: &Path) -> Result<(), std::io::Error> {
    #[cfg(windows)]
    {
        for attempt in 0..5u8 {
            match fs::rename(tmp, target) {
                Ok(()) => return Ok(()),
                Err(_) if attempt < 4 => {
                    std::thread::sleep(std::time::Duration::from_millis(
                        10 * u64::from(attempt + 1),
                    ));
                }
                Err(err) => return Err(err),
            }
        }
        Ok(())
    }
    #[cfg(not(windows))]
    {
        fs::rename(tmp, target)
    }
}

pub fn atomic_write_bytes(target: &Path, bytes: &[u8]) -> Result<(), CoreError> {
    let Some(parent) = target.parent() else {
        return Err(CoreError::InvalidArg(format!(
            "target has no parent: {}",
            target.display()
        )));
    };
    fs::create_dir_all(parent)?;
    let stem = target
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("state");
    let tmp = parent.join(format!(
        ".{stem}.{}.{}.tmp",
        std::process::id(),
        now_unix_nanos()
    ));
    let mut file = OpenOptions::new().write(true).create_new(true).open(&tmp)?;
    file.write_all(bytes)?;
    drop(file);
    if let Err(err) = rename_atomic(&tmp, target) {
        if let Err(rm_err) = fs::remove_file(&tmp) {
            eprintln!("agy-omo-core cleanup warning: {rm_err}");
        }
        return Err(CoreError::Io(err));
    }
    Ok(())
}

pub fn bump_tool_watermark(conv_id: &ConvId, step_idx: i64) -> Result<(), CoreError> {
    let tag = if step_idx >= 0 {
        format!("{step_idx:08}")
    } else {
        "neg".to_owned()
    };
    let wm_file = conv_dir(conv_id)?.join("wm").join(format!(
        "{tag}_{}_{}.wm",
        now_unix_nanos(),
        std::process::id()
    ));
    let _file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(wm_file)?;
    Ok(())
}

fn sanitize_tag(tag: &str) -> String {
    let clean: String = tag
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-')
        .take(48)
        .collect();
    if clean.is_empty() {
        "evt".to_owned()
    } else {
        clean
    }
}

pub fn record_receipt(conv_id: &ConvId, kind: &str, mut detail: Value) -> Result<(), CoreError> {
    if let Some(obj) = detail.as_object_mut() {
        obj.insert("kind".to_owned(), Value::String(kind.to_owned()));
        obj.insert("ts".to_owned(), Value::from(now_unix_secs_f64()));
    }
    let name = format!(
        "{:020}_{}_{}.json",
        now_unix_nanos(),
        std::process::id(),
        sanitize_tag(kind)
    );
    let target = conv_dir(conv_id)?.join("receipts").join(name);
    let body = serde_json::to_vec(&detail)?;
    atomic_write_bytes(&target, &body)
}

pub fn read_turn_state(conv_id: &ConvId, name: &str) -> Option<Value> {
    let path = conv_dir_readonly(conv_id).join(format!("{name}.json"));
    let text = fs::read_to_string(path).ok()?;
    serde_json::from_str(&text).ok()
}

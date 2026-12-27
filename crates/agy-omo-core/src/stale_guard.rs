//! TLA-verified stale server-restart and aborted print-mode zombie guard.

use crate::pre_tool::{expand_home, home_dir};
use crate::sha256::sha256_prefix;
use crate::state::{now_unix_secs_f64, read_turn_state};
use crate::types::ConvId;
use serde_json::{Value, value::RawValue};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

const ABORTED_TTL_SEC: f64 = 7.0 * 86_400.0;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum GuardStatus {
    Clear,
    Active { reason: String },
}

fn aborted_registry_path() -> Option<PathBuf> {
    if let Ok(val) = std::env::var("OMO_ABORTED_AGY_CONVS_PATH") {
        let t = val.trim();
        if !t.is_empty() {
            return Some(expand_home(t));
        }
    }
    let omo_home = std::env::var("OMO_HOME")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map(|v| expand_home(v.trim()))
        .or_else(|| home_dir().map(|h| h.join(".omo")))?;
    Some(omo_home.join("cache").join("aborted-agy-convs.json"))
}

fn sidecar_entry_path(reg_path: &Path, conv_id: &ConvId) -> Option<PathBuf> {
    let dir = reg_path.parent()?;
    Some(
        dir.join("aborted-agy-convs")
            .join(format!("{}.json", sha256_prefix(conv_id.as_str(), 24))),
    )
}

fn entry_ts_is_fresh(entry: &serde_json::Map<String, Value>, now: f64) -> bool {
    entry
        .get("ts")
        .and_then(Value::as_f64)
        .is_some_and(|ts| ts.is_finite() && (now - ts) <= ABORTED_TTL_SEC)
}

pub fn is_aborted_in_file(path: &Path, conv_id: &ConvId, now: f64) -> bool {
    if let Some(sidecar) = sidecar_entry_path(path, conv_id)
        && let Ok(text) = fs::read_to_string(&sidecar)
        && let Ok(Value::Object(entry)) = serde_json::from_str::<Value>(&text)
        && entry_ts_is_fresh(&entry, now)
    {
        return true;
    }
    let Ok(text) = fs::read_to_string(path) else {
        return false;
    };
    let Ok(raw_map) = serde_json::from_str::<BTreeMap<String, Box<RawValue>>>(&text) else {
        return false;
    };
    let Some(raw_entry) = raw_map.get(conv_id.as_str()) else {
        return false;
    };
    let Ok(Value::Object(entry)) = serde_json::from_str::<Value>(raw_entry.get()) else {
        return false;
    };
    entry_ts_is_fresh(&entry, now)
}

/// Fast-check whether `conv_id` currently has an active stale-restart or aborted-print guard.
pub fn check_guard_state(conv_id: &ConvId) -> GuardStatus {
    if let Some(Value::Object(rec)) = read_turn_state(conv_id, "stale_restart_guard")
        && rec.get("active").and_then(Value::as_bool) == Some(true)
    {
        let reason = rec
            .get("reason")
            .and_then(Value::as_str)
            .unwrap_or("stale-server-restart")
            .to_owned();
        return GuardStatus::Active { reason };
    }
    if let Some(path) = aborted_registry_path()
        && is_aborted_in_file(&path, conv_id, now_unix_secs_f64())
    {
        return GuardStatus::Active {
            reason: "aborted-print-restart".to_owned(),
        };
    }
    GuardStatus::Clear
}

#[cfg(test)]
mod tests {
    use super::{is_aborted_in_file, sidecar_entry_path};
    use crate::state::now_unix_secs_f64;
    use crate::types::ConvId;

    #[test]
    fn recognizes_sidecar_and_map_aborted_entries_and_expires_old_entry() {
        let dir = std::env::temp_dir().join(format!("agy-srg-test-{}", std::process::id()));
        if dir.exists() {
            assert!(std::fs::remove_dir_all(&dir).is_ok());
        }
        assert!(std::fs::create_dir_all(&dir).is_ok());
        let ab = dir.join("aborted.json");
        let now = now_unix_secs_f64();
        let body = format!(
            "{{\"conv-fresh\":{{\"ts\":{},\"reason\":\"timeout\"}},\"conv-expired\":{{\"ts\":{},\"reason\":\"timeout\"}},\"conv-huge\":{{\"ts\":1e999,\"reason\":\"timeout\"}}}}",
            now - 10.0,
            now - 900_000.0
        );
        assert!(std::fs::write(&ab, body).is_ok());
        assert!(is_aborted_in_file(&ab, &ConvId::new("conv-fresh"), now));
        assert!(!is_aborted_in_file(&ab, &ConvId::new("conv-huge"), now));
        assert!(!is_aborted_in_file(&ab, &ConvId::new("conv-expired"), now));
        assert!(!is_aborted_in_file(&ab, &ConvId::new("conv-unknown"), now));

        let exp = crate::pre_tool::expand_home("~//foo/bar");
        assert!(exp.ends_with(std::path::Path::new("foo").join("bar")));
        assert_ne!(exp, std::path::Path::new("/foo/bar"));
        let exp_win = crate::pre_tool::expand_home("~/C:/foo");
        assert_ne!(exp_win, std::path::Path::new("C:/foo"));

        let side_cid = ConvId::new("conv-sidecar-only");
        if let Some(sp) = sidecar_entry_path(&ab, &side_cid) {
            if let Some(parent) = sp.parent() {
                assert!(std::fs::create_dir_all(parent).is_ok());
            }
            let sbody = serde_json::json!({"cid": "conv-sidecar-only", "ts": now - 5.0, "reason": "timeout"}).to_string();
            assert!(std::fs::write(&sp, sbody).is_ok());
            assert!(is_aborted_in_file(&ab, &side_cid, now));
        }
        assert!(std::fs::remove_dir_all(&dir).is_ok());
    }
}

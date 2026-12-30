//! Native fast-path `PostToolUse` handler with outcome-aware `agent-lsp` disk-writer
//! classification and positive confirmed terminal verification receipts.

use crate::pre_tool::{
    expand_home, first_nonempty, home_dir, is_exempt_write_path, resolve_tool_path,
};
use crate::sha256::sha256_prefix;
use crate::state::{
    atomic_write_bytes, bump_tool_watermark, conv_dir, mark_read_flag, read_turn_state,
    record_receipt,
};
use crate::types::{ConvId, CoreError, HookInput};
use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Component, Path, PathBuf};

const STEP_SCAN_TAIL_BYTES: u64 = 524_288;

const LOOKUP_TOOLS: &[&str] = &[
    "grep_search",
    "find_by_name",
    "list_dir",
    "mcp_omo-bundle_ast-grep_search",
    "mcp_omo-native_lsp_symbols",
    "mcp_omo-native_lsp_find_references",
    "mcp_omo-native_lsp_goto_definition",
    "mcp_omo-native_lsp_prepare_rename",
    "mcp_omo-native_relay_relay_read_file",
    "mcp_omo-native_relay_relay_grep",
];

pub const AGENT_LSP_WRITER_TOOLS: &[&str] = &[
    "apply_edit",
    "safe_apply_edit",
    "safe_edit",
    "rename_symbol",
    "commit_session",
    "refactor",
    "replace_symbol_body",
    "insert_after_symbol",
    "insert_before_symbol",
    "safe_delete_symbol",
    "rename",
    "format",
];

const VERIFY_CATEGORIES: &[&str] = &["test", "lint", "build", "typecheck"];
const CODE_IRRELEVANT_EXTS: &[&str] = &[".md", ".txt", ".log", ".jsonl", ".csv"];
const NON_MUTATING_STATUSES: &[&str] = &[
    "no_op",
    "noop",
    "no_changes",
    "unchanged",
    "error",
    "failed",
    "failure",
    "refused",
    "rejected",
    "cancelled",
    "canceled",
    "skipped",
    "preview",
    "dry_run",
    "patch_only",
    "timeout",
    "timed_out",
    "pending",
    "running",
    "in_progress",
    "queued",
    "aborted",
];
const PENDING_STATUSES: &[&str] = &["pending", "running", "background", "in_progress", "queued"];
const FAIL_STATUSES: &[&str] = &[
    "error",
    "failed",
    "failure",
    "cancelled",
    "canceled",
    "timed_out",
    "timeout",
    "aborted",
];
const OK_STATUSES: &[&str] = &["completed", "success", "passed", "ok"];
const ENVELOPE_KEYS: &[&str] = &[
    "result",
    "toolResult",
    "toolResponse",
    "toolOutput",
    "response",
    "data",
    "structuredContent",
];
const EXIT_CODE_KEYS: &[&str] = &["exitCode", "exit_code", "returncode", "returnCode"];

const FALLBACK_TOOLS: &[&str] = &[
    "run_command",
    "shell_exec",
    "write_file",
    "write_to_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "ask_question",
    "run_workflow",
    "update_steps",
    "swarm",
    "post_message",
    "invoke_subagent",
    "call_mcp_tool",
    "mcp_omo-native_agents_run",
    "mcp_omo-native_agents_hc_launch",
    "mcp_omo-native_agents_hc_wait",
    "mcp_omo-native_agents_hc_send",
    "mcp_omo-native_lsp_diagnostics",
    "mcp_omo-bundle_ast-grep_rewrite",
    "mcp_omo-bundle_ast-grep_scan",
    "mcp_omo-native_lsp_rename",
    "mcp_omo-native_lsp_format",
    "mcp_omo-native_lsp_apply_edit",
    "mcp_omo-native_lsp_safe_apply_edit",
    "mcp_omo-native_lsp_safe_edit",
    "mcp_omo-native_lsp_rename_symbol",
    "mcp_omo-native_lsp_commit_session",
    "mcp_omo-native_lsp_refactor",
    "mcp_omo-native_lsp_replace_symbol_body",
    "mcp_omo-native_lsp_insert_after_symbol",
    "mcp_omo-native_lsp_insert_before_symbol",
    "mcp_omo-native_lsp_safe_delete_symbol",
    "mcp_omo-native_relay_relay_write_file",
    "mcp_omo-native_relay_relay_edit_file",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PostOutcome {
    Handled,
    FallbackPython,
}

fn is_truthy(val: Option<&str>) -> bool {
    val.is_some_and(|s| matches!(s.trim().to_ascii_lowercase().as_str(), "true" | "1" | "yes"))
}

fn is_code_relevant_path(target: &Path, artifact_dir: &str) -> bool {
    if is_exempt_write_path(target, artifact_dir) {
        return false;
    }
    let low = target.to_string_lossy().to_ascii_lowercase();
    !CODE_IRRELEVANT_EXTS.iter().any(|ext| low.ends_with(ext))
}

fn is_memfs_path(target: &Path) -> bool {
    let mem_root = std::env::var("OMO_MEMORY_HOME")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map(|v| expand_home(v.trim()))
        .or_else(|| {
            std::env::var("OMO_HOME")
                .ok()
                .filter(|s| !s.trim().is_empty())
                .map(|h| expand_home(h.trim()).join("memory"))
        })
        .or_else(|| home_dir().map(|h| h.join(".omo").join("memory")));
    let Some(root) = mem_root else {
        return false;
    };
    let canon_t = std::fs::canonicalize(target).unwrap_or_else(|_| target.to_path_buf());
    let canon_r = std::fs::canonicalize(&root).unwrap_or(root);
    canon_t.starts_with(canon_r)
}

fn extract_lsp_call(inp: &HookInput) -> Option<(String, bool)> {
    if let Some(short) = inp.tool_name.strip_prefix("mcp_omo-native_lsp_") {
        return Some((short.to_owned(), false));
    }
    if inp.tool_name == "call_mcp_tool"
        && inp.args.get("ServerName").map(|s| s.trim()) == Some("omo-native_lsp")
    {
        return inp
            .args
            .get("ToolName")
            .map(|t| (t.trim().to_owned(), true));
    }
    None
}

fn json_scalar_string(v: &Value) -> Option<String> {
    match v {
        Value::Null => None,
        Value::String(s) => Some(s.clone()),
        Value::Bool(b) => Some(if *b { "true" } else { "false" }.to_owned()),
        Value::Number(n) => Some(n.to_string()),
        Value::Array(_) | Value::Object(_) => serde_json::to_string(v).ok(),
    }
}

fn arg_value(inp: &HookInput, is_lazy: bool, key: &str) -> Option<String> {
    if !is_lazy {
        return inp.args.get(key).cloned();
    }
    if let Some(v) = inp.args.get(&format!("mcp_{key}")) {
        return Some(v.clone());
    }
    let raw_nested = inp.args.get("Arguments")?;
    let val: Value = serde_json::from_str(raw_nested).ok()?;
    val.as_object()?.get(key).and_then(json_scalar_string)
}

fn arg_paths(inp: &HookInput, is_lazy: bool) -> Vec<String> {
    let raw = if is_lazy {
        arg_value(inp, true, "paths")
    } else {
        inp.args.get("paths").cloned()
    };
    let Some(text) = raw else {
        return Vec::new();
    };
    if let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&text) {
        return items
            .into_iter()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .filter(|s| !s.trim().is_empty())
            .collect();
    }
    Vec::new()
}

fn read_transcript_step(transcript_path: &str, step_idx: i64) -> Option<Value> {
    if transcript_path.is_empty() || step_idx <= 0 {
        return None;
    }
    let mut file = File::open(transcript_path).ok()?;
    let size = file.metadata().ok()?.len();
    let start = size.saturating_sub(STEP_SCAN_TAIL_BYTES);
    file.seek(SeekFrom::Start(start)).ok()?;
    let mut buf = Vec::new();
    file.read_to_end(&mut buf).ok()?;
    let slice = if start > 0 {
        buf.iter()
            .position(|&b| b == b'\n')
            .map_or(&buf[..], |idx| &buf[idx + 1..])
    } else {
        &buf[..]
    };
    let text = String::from_utf8_lossy(slice);
    for line in text.lines().rev() {
        let trimmed = line.trim();
        if !trimmed.starts_with('{') {
            continue;
        }
        let Ok(obj) = serde_json::from_str::<Value>(trimmed) else {
            continue;
        };
        if obj.get("step_index").and_then(Value::as_i64) == Some(step_idx) {
            return Some(obj);
        }
    }
    None
}

fn has_json_bool_kv(low: &str, key: &str, expected: bool) -> bool {
    let pat = format!("\"{key}\"");
    let want = if expected { "true" } else { "false" };
    let mut rest = low;
    while let Some(pos) = rest.find(&pat) {
        let after_key = &rest[pos + pat.len()..];
        let trimmed = after_key.trim_start();
        if let Some(after_colon) = trimmed.strip_prefix(':')
            && let Some(tail) = after_colon.trim_start().strip_prefix(want)
            && !tail
                .chars()
                .next()
                .is_some_and(|c| c.is_ascii_alphanumeric() || c == '_')
        {
            return true;
        }
        rest = after_key;
    }
    false
}

fn contains_word_phrase(low: &str, phrase: &str) -> bool {
    let bytes = low.as_bytes();
    let mut offset = 0;
    while let Some(rel) = low[offset..].find(phrase) {
        let start = offset + rel;
        let end = start + phrase.len();
        let left_ok =
            start == 0 || !bytes[start - 1].is_ascii_alphanumeric() && bytes[start - 1] != b'_';
        let right_ok =
            end == bytes.len() || !bytes[end].is_ascii_alphanumeric() && bytes[end] != b'_';
        if left_ok && right_ok {
            return true;
        }
        offset = end;
    }
    false
}

fn text_has_non_mutating_marker(text: &str) -> bool {
    let low = text.to_ascii_lowercase();
    has_json_bool_kv(&low, "applied", false)
        || has_json_bool_kv(&low, "ok", false)
        || has_json_bool_kv(&low, "success", false)
        || has_json_bool_kv(&low, "passed", false)
        || has_json_bool_kv(&low, "dry_run", true)
        || has_json_bool_kv(&low, "dryrun", true)
        || has_json_bool_kv(&low, "patch_only", true)
        || has_json_bool_kv(&low, "patchonly", true)
        || has_json_bool_kv(&low, "iserror", true)
        || has_json_bool_kv(&low, "is_error", true)
        || [
            "refused",
            "no changes",
            "no_changes",
            "no-changes",
            "patch_only",
            "patch-only",
            "no edits applied",
            "not applied",
        ]
        .iter()
        .any(|phrase| contains_word_phrase(&low, phrase))
}

fn text_confirms_applied_true(text: &str) -> bool {
    has_json_bool_kv(&text.to_ascii_lowercase(), "applied", true)
}

fn value_is_truthy_error(val: &Value) -> bool {
    match val {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n
            .as_i64()
            .map_or_else(|| n.as_f64().is_some_and(|f| f != 0.0), |i| i != 0),
        Value::String(s) => !s.trim().is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(m) => !m.is_empty(),
    }
}

fn parse_exit_code_value(val: &Value) -> Option<i64> {
    match val {
        Value::Number(n) => n.as_i64(),
        Value::String(s) => s.trim().parse::<i64>().ok(),
        _ => None,
    }
}

fn collect_result_views(
    val: &Value,
    objects: &mut Vec<Value>,
    output_texts: &mut Vec<String>,
    raw_texts: &mut Vec<String>,
    depth: u8,
) {
    if depth > 6 {
        return;
    }
    match val {
        Value::Object(map) => {
            objects.push(val.clone());
            if let Ok(serialized) = serde_json::to_string(val) {
                raw_texts.push(serialized);
            }
            for ek in ENVELOPE_KEYS {
                if let Some(sub) = map.get(*ek) {
                    collect_result_views(sub, objects, output_texts, raw_texts, depth + 1);
                }
            }
            let is_tool_call = map
                .get("type")
                .and_then(Value::as_str)
                .is_some_and(|t| t.eq_ignore_ascii_case("TOOL_CALL"));
            if is_tool_call {
                return;
            }
            for ok_key in ["stdout", "output", "content"] {
                let Some(ov) = map.get(ok_key) else {
                    continue;
                };
                match ov {
                    Value::String(_) | Value::Object(_) => {
                        collect_result_views(ov, objects, output_texts, raw_texts, depth + 1);
                    }
                    Value::Array(items) => {
                        for item in items {
                            if let Some(txt) = item.get("text").and_then(Value::as_str) {
                                collect_result_views(
                                    &Value::String(txt.to_owned()),
                                    objects,
                                    output_texts,
                                    raw_texts,
                                    depth + 1,
                                );
                            }
                        }
                    }
                    _ => {}
                }
            }
        }
        Value::String(s) => {
            let trimmed = s.trim();
            if trimmed.is_empty() {
                return;
            }
            raw_texts.push(trimmed.to_owned());
            if trimmed.starts_with('{')
                && let Ok(sub) = serde_json::from_str::<Value>(trimmed)
                && sub.is_object()
            {
                collect_result_views(&sub, objects, output_texts, raw_texts, depth + 1);
                return;
            }
            output_texts.push(trimmed.to_owned());
        }
        _ => {}
    }
}

fn object_has_zero_changes(obj: &serde_json::Map<String, Value>) -> bool {
    for k in ["changes", "edits_applied", "editsApplied"] {
        if let Some(v) = obj.get(k) {
            match v {
                Value::Number(n) if n.as_i64() == Some(0) => return true,
                Value::Array(a) if a.is_empty() => return true,
                Value::Object(m) if m.is_empty() => return true,
                _ => {}
            }
        }
    }
    for k in ["files_modified", "filesModified", "modified"] {
        if let Some(v) = obj.get(k) {
            match v {
                Value::Array(a) if a.is_empty() => return true,
                Value::Number(n) if n.as_i64() == Some(0) => return true,
                _ => {}
            }
        }
    }
    false
}

fn object_rejects_mutation(obj: &serde_json::Map<String, Value>) -> bool {
    let bool_reject_keys = [
        "isError",
        "is_error",
        "errored",
        "dry_run",
        "dryRun",
        "refused",
        "patch_only",
        "patchOnly",
    ];
    if bool_reject_keys
        .iter()
        .any(|k| obj.get(*k).and_then(Value::as_bool) == Some(true))
    {
        return true;
    }
    if ["applied", "ok", "success", "passed", "modified"]
        .iter()
        .any(|k| obj.get(*k).and_then(Value::as_bool) == Some(false))
    {
        return true;
    }
    if obj.get("error").is_some_and(value_is_truthy_error) {
        return true;
    }
    if obj
        .get("status")
        .and_then(Value::as_str)
        .is_some_and(|st| NON_MUTATING_STATUSES.contains(&st.trim().to_ascii_lowercase().as_str()))
    {
        return true;
    }
    object_has_zero_changes(obj)
}

fn resolve_lsp_target_path(inp: &HookInput, is_lazy: bool, short: &str) -> String {
    let base_dir = arg_value(inp, is_lazy, "workdir")
        .filter(|s| !s.trim().is_empty())
        .map_or_else(|| inp.cwd.clone(), std::path::PathBuf::from);
    let paths = arg_paths(inp, is_lazy);
    if !paths.is_empty() {
        let mut first_resolved: Option<String> = None;
        for raw in &paths {
            let cleaned = raw.strip_prefix("file://").unwrap_or(raw);
            if let Some(p) = resolve_tool_path(cleaned, &base_dir) {
                let s = p.to_string_lossy().into_owned();
                if is_code_relevant_path(&p, &inp.artifact_dir) {
                    return s;
                }
                if first_resolved.is_none() {
                    first_resolved = Some(s);
                }
            }
        }
        return first_resolved.unwrap_or_else(|| format!("mcp:omo-native_lsp:{short}"));
    }
    for key in ["filePath", "path", "file_path", "file", "uri"] {
        if let Some(raw) = arg_value(inp, is_lazy, key)
            && !raw.trim().is_empty()
        {
            let cleaned = raw.strip_prefix("file://").unwrap_or(&raw);
            if let Some(p) = resolve_tool_path(cleaned, &base_dir) {
                return p.to_string_lossy().into_owned();
            }
        }
    }
    format!("mcp:omo-native_lsp:{short}")
}

fn collect_all_result_views(
    inp: &HookInput,
    tool_result: Option<&Value>,
) -> (Vec<Value>, Vec<String>, Vec<String>) {
    let mut objects = Vec::new();
    let mut output_texts = Vec::new();
    let mut raw_texts = Vec::new();
    if let Some(meta) = inp.top_meta.as_ref() {
        collect_result_views(meta, &mut objects, &mut output_texts, &mut raw_texts, 0);
    }
    if let Some(res) = inp.tool_result.as_ref() {
        collect_result_views(res, &mut objects, &mut output_texts, &mut raw_texts, 0);
    }
    if let Some(res) = tool_result {
        collect_result_views(res, &mut objects, &mut output_texts, &mut raw_texts, 0);
    }
    if let Some(step) = read_transcript_step(&inp.transcript_path, inp.step_idx) {
        collect_result_views(&step, &mut objects, &mut output_texts, &mut raw_texts, 0);
    }
    (objects, output_texts, raw_texts)
}

/// Classify whether an `omo-native_lsp` tool call actually mutated disk, honoring
/// `dry_run`, `commit_session` patch-only defaults, and tool result / transcript outcomes.
pub fn classify_lsp_disk_mutation(inp: &HookInput, tool_result: Option<&Value>) -> Option<String> {
    let (short, is_lazy) = extract_lsp_call(inp)?;
    if !AGENT_LSP_WRITER_TOOLS.contains(&short.as_str()) || !inp.error.is_empty() {
        return None;
    }
    if is_truthy(arg_value(inp, is_lazy, "dry_run").as_deref())
        || is_truthy(arg_value(inp, is_lazy, "dryRun").as_deref())
    {
        return None;
    }

    let (objects, _output_texts, raw_texts) = collect_all_result_views(inp, tool_result);

    let mut confirmed_applied = false;
    for obj in &objects {
        if let Some(map) = obj.as_object() {
            if object_rejects_mutation(map) {
                return None;
            }
            if map.get("applied").and_then(Value::as_bool) == Some(true) {
                confirmed_applied = true;
            }
        }
    }
    for txt in &raw_texts {
        if text_has_non_mutating_marker(txt) {
            return None;
        }
        if text_confirms_applied_true(txt) {
            confirmed_applied = true;
        }
    }

    if short == "commit_session"
        && !is_truthy(arg_value(inp, is_lazy, "apply").as_deref())
        && !is_truthy(arg_value(inp, is_lazy, "write").as_deref())
        && !confirmed_applied
    {
        return None;
    }
    Some(resolve_lsp_target_path(inp, is_lazy, &short))
}

fn parse_exit_code_in_text(text: &str) -> Option<i64> {
    let low = text.to_ascii_lowercase();
    let needle = "command exited with code ";
    let idx = low.find(needle)?;
    let tail = &low[idx + needle.len()..];
    let digits: String = tail.chars().take_while(char::is_ascii_digit).collect();
    if digits.is_empty() {
        None
    } else {
        digits.parse::<i64>().ok()
    }
}

fn text_indicates_pending(text: &str) -> bool {
    let low = text.to_ascii_lowercase();
    low.contains("tool is running as a background task")
        || low.contains("still running in the background")
        || low.contains("command timed out")
}

/// Return `true` ONLY when `tool_name` is a verification shell command (`test`/`lint`/`build`/`typecheck`)
/// with positively confirmed terminal success (`exit_code == 0` or explicit non-errored terminal output).
pub fn is_verified_terminal_success(
    tool_name: &str,
    categories: &[&str],
    inp: &HookInput,
    tool_result: Option<&Value>,
) -> bool {
    if !matches!(tool_name, "run_command" | "shell_exec")
        || !categories.iter().any(|c| VERIFY_CATEGORIES.contains(c))
        || !inp.error.is_empty()
    {
        return false;
    }

    let (objects, output_texts, _raw_texts) = collect_all_result_views(inp, tool_result);

    let mut errored = false;
    let mut pending = false;
    let mut saw_zero_ec = false;
    let mut explicit_pass = false;
    let mut ok_status = false;

    for obj in &objects {
        let Some(map) = obj.as_object() else {
            continue;
        };
        let is_tool_call = map
            .get("type")
            .and_then(Value::as_str)
            .is_some_and(|t| t.eq_ignore_ascii_case("TOOL_CALL"));
        if ["isError", "is_error", "errored"]
            .iter()
            .any(|k| map.get(*k).and_then(Value::as_bool) == Some(true))
            || map.get("error").is_some_and(value_is_truthy_error)
        {
            errored = true;
        }
        if !is_tool_call
            && ["ok", "passed", "success"]
                .iter()
                .any(|k| map.get(*k).and_then(Value::as_bool) == Some(false))
        {
            errored = true;
        }
        if map.get("background").and_then(Value::as_bool) == Some(true)
            || map.get("pending").and_then(Value::as_bool) == Some(true)
            || map
                .get("bgTaskId")
                .or_else(|| map.get("taskId"))
                .and_then(Value::as_str)
                .is_some_and(|s| !s.trim().is_empty())
        {
            pending = true;
        }
        if let Some(st) = map.get("status").and_then(Value::as_str) {
            let low = st.trim().to_ascii_lowercase();
            if PENDING_STATUSES.contains(&low.as_str()) {
                pending = true;
            } else if FAIL_STATUSES.contains(&low.as_str()) {
                errored = true;
            } else if OK_STATUSES.contains(&low.as_str()) && !is_tool_call {
                ok_status = true;
            }
        }
        if !is_tool_call
            && ["ok", "passed", "success"]
                .iter()
                .any(|k| map.get(*k).and_then(Value::as_bool) == Some(true))
        {
            explicit_pass = true;
        }
        for ek in EXIT_CODE_KEYS {
            if let Some(ec) = map.get(*ek).and_then(parse_exit_code_value) {
                if ec != 0 {
                    errored = true;
                } else {
                    saw_zero_ec = true;
                }
            }
        }
    }

    for txt in &output_texts {
        if text_indicates_pending(txt) {
            pending = true;
        }
        if let Some(ec) = parse_exit_code_in_text(txt) {
            if ec != 0 {
                errored = true;
            } else {
                saw_zero_ec = true;
            }
        }
    }

    if errored || pending {
        return false;
    }
    saw_zero_ec || explicit_pass || (ok_status && !output_texts.is_empty())
}

/// Update `conv_dir(conv_id)/edit_verify_state.json` atomically (binary-compatible with Python).
pub fn update_edit_verify_state(
    conv_id: &ConvId,
    step_idx: i64,
    edited_path: Option<&str>,
    code_relevant: bool,
    verified_success: bool,
) -> Result<(), CoreError> {
    let has_code_edit = code_relevant && edited_path.is_some_and(|p| !p.trim().is_empty());
    if !has_code_edit && !verified_success {
        return Ok(());
    }
    let prev = read_turn_state(conv_id, "edit_verify_state");
    let mut last_edit = prev
        .as_ref()
        .and_then(|v| v.get("last_edit_step"))
        .and_then(Value::as_i64)
        .unwrap_or(0);
    let mut code_edit = prev
        .as_ref()
        .and_then(|v| v.get("code_edit_step"))
        .and_then(Value::as_i64)
        .unwrap_or(0);
    let mut last_ver = prev
        .as_ref()
        .and_then(|v| v.get("last_verified_step"))
        .and_then(Value::as_i64)
        .unwrap_or(0);
    let mut paths: Vec<String> = prev
        .as_ref()
        .and_then(|v| v.get("edited_paths"))
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(|item| item.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();

    if has_code_edit && let Some(path) = edited_path {
        last_edit = last_edit.max(step_idx);
        code_edit = code_edit.max(step_idx);
        paths.retain(|p| p != path);
        paths.push(path.to_owned());
        if paths.len() > 20 {
            let drain_n = paths.len() - 20;
            paths.drain(..drain_n);
        }
    }
    if verified_success {
        last_ver = last_ver.max(step_idx);
    }

    let payload = json!({
        "last_edit_step": last_edit,
        "code_edit_step": code_edit,
        "last_verified_step": last_ver,
        "edited_paths": paths,
    });
    let target = conv_dir(conv_id)?.join("edit_verify_state.json");
    let body = serde_json::to_vec(&payload)?;
    atomic_write_bytes(&target, &body)
}

/// Record a `PostToolUse` receipt, computing `verified_success` and updating `edit_verify_state.json`.
pub fn record_post_tool_receipt(
    inp: &HookInput,
    kind: &str,
    mut detail: Value,
    tool_result: Option<&Value>,
) -> Result<Value, CoreError> {
    if kind == "check" {
        let cats: Vec<String> = detail
            .get("categories")
            .and_then(Value::as_array)
            .map(|arr| {
                arr.iter()
                    .filter_map(|v| v.as_str().map(str::to_owned))
                    .collect()
            })
            .unwrap_or_default();
        let cat_refs: Vec<&str> = cats.iter().map(String::as_str).collect();
        let errored = detail
            .get("errored")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let has_bg = detail
            .get("bgTaskId")
            .and_then(Value::as_str)
            .is_some_and(|s| !s.trim().is_empty());
        let verified = !errored
            && !has_bg
            && is_verified_terminal_success(&inp.tool_name, &cat_refs, inp, tool_result);
        if let Some(obj) = detail.as_object_mut() {
            obj.insert("verified_success".to_owned(), Value::Bool(verified));
        }
        record_receipt(&inp.conv_id, "check", detail.clone())?;
        if verified {
            update_edit_verify_state(&inp.conv_id, inp.step_idx, None, false, true)?;
        }
        return Ok(detail);
    }
    if kind == "edit" {
        record_receipt(&inp.conv_id, "edit", detail.clone())?;
        let relevant = detail
            .get("relevant")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        if relevant {
            let path = detail.get("path").and_then(Value::as_str);
            update_edit_verify_state(&inp.conv_id, inp.step_idx, path, true, false)?;
        }
        return Ok(detail);
    }
    record_receipt(&inp.conv_id, kind, detail.clone())?;
    Ok(detail)
}

fn canonical_path_string(path: &Path) -> String {
    let text = path.to_string_lossy();
    #[cfg(windows)]
    {
        if let Some(unc) = text.strip_prefix(r"\\?\UNC\") {
            format!(r"\\{unc}")
        } else {
            text.strip_prefix(r"\\?\").unwrap_or(&text).to_owned()
        }
    }
    #[cfg(not(windows))]
    {
        text.into_owned()
    }
}

fn is_strictly_inside(child: &Path, root: &Path) -> bool {
    child != root && child.starts_with(root)
}

fn normalize_rel_posix(path: &Path, root: &Path) -> Option<String> {
    let rel = path.strip_prefix(root).ok()?;
    let mut parts = Vec::new();
    for comp in rel.components() {
        let Component::Normal(seg) = comp else {
            return None;
        };
        parts.push(seg.to_string_lossy().into_owned());
    }
    if parts.len() < 2 {
        return None;
    }
    Some(parts.join("/"))
}

fn nested_agents_key(canon_root_str: &str, rel_posix: &str) -> String {
    sha256_prefix(&format!("{canon_root_str}\0{rel_posix}"), 16)
}

fn load_injected_nested_keys(conv_id: &ConvId) -> HashSet<String> {
    let mut out = HashSet::new();
    let Some(Value::Object(map)) = read_turn_state(conv_id, "injected_nested_agents") else {
        return out;
    };
    for (k, v) in &map {
        if v.as_bool() == Some(true) {
            out.insert(k.clone());
        }
    }
    if let Some(Value::Array(items)) = map.get("keys") {
        for item in items {
            if let Some(s) = item.as_str() {
                let trimmed = s.trim();
                if !trimmed.is_empty() {
                    out.insert(trimmed.to_owned());
                }
            }
        }
    }
    out
}

fn canonical_dir(raw: &Path) -> Option<PathBuf> {
    if raw.as_os_str().is_empty() {
        return None;
    }
    let expanded = raw
        .to_str()
        .map_or_else(|| raw.to_path_buf(), |s| expand_home(s.trim()));
    std::fs::canonicalize(expanded).ok().filter(|p| p.is_dir())
}

/// Build canonical workspace roots preferring explicit `workspacePaths` with `cwd` fallback,
/// matching Python `nested_agents_md.extract_workspace_roots`.
pub fn extract_workspace_roots(workspace_paths: &[String], cwd: &Path) -> Vec<PathBuf> {
    let mut roots: Vec<PathBuf> = Vec::new();
    for raw in workspace_paths {
        let trimmed = raw.trim();
        if trimmed.is_empty() {
            continue;
        }
        if let Some(cdir) = canonical_dir(Path::new(trimmed))
            && !roots.contains(&cdir)
        {
            roots.push(cdir);
        }
    }
    if let Some(c_cwd) = canonical_dir(cwd) {
        let covered = roots
            .iter()
            .any(|r| c_cwd == *r || is_strictly_inside(&c_cwd, r));
        if roots.is_empty() || !covered {
            roots.push(c_cwd);
        }
    }
    roots
}

/// Discover and atomically queue undelivered nested `AGENTS.md` files strictly below
/// the owning workspace root using the same canonical key as Python `nested_agents_md.py`.
pub fn queue_nested_agents_md(
    conv_id: &ConvId,
    target: &Path,
    workspace_roots: &[PathBuf],
) -> Result<Vec<String>, CoreError> {
    let Ok(canon_target) = std::fs::canonicalize(target) else {
        return Ok(Vec::new());
    };
    let mut canon_roots = Vec::new();
    for raw_root in workspace_roots {
        if let Ok(cr) = std::fs::canonicalize(raw_root)
            && cr.is_dir()
            && !canon_roots.contains(&cr)
        {
            canon_roots.push(cr);
        }
    }
    let Some(owner_root) = canon_roots
        .iter()
        .find(|r| is_strictly_inside(&canon_target, r))
    else {
        return Ok(Vec::new());
    };

    let root_str = canonical_path_string(owner_root);
    let mut discovered: Vec<(String, String, String)> = Vec::new();
    let mut seen = HashSet::new();
    let mut cur = canon_target.parent();
    while let Some(dir) = cur {
        if !is_strictly_inside(dir, owner_root) {
            break;
        }
        let cand = dir.join("AGENTS.md");
        if cand.exists()
            && let Ok(real_agents) = std::fs::canonicalize(&cand)
            && std::fs::metadata(&real_agents).is_ok_and(|m| m.is_file())
            && is_strictly_inside(&real_agents, owner_root)
            && real_agents.parent() != Some(owner_root.as_path())
            && let Some(rel_posix) = normalize_rel_posix(&real_agents, owner_root)
        {
            let key = nested_agents_key(&root_str, &rel_posix);
            if seen.insert(key.clone()) {
                discovered.push((key, rel_posix, canonical_path_string(&real_agents)));
            }
        }
        cur = dir.parent();
    }
    if discovered.is_empty() {
        return Ok(Vec::new());
    }
    discovered.reverse();

    let delivered = load_injected_nested_keys(conv_id);
    let q_dir = conv_dir(conv_id)?.join("nested_q");
    let mut queued = Vec::new();
    for (key, rel_posix, agents_str) in discovered {
        if delivered.contains(&key) {
            continue;
        }
        let payload = json!({
            "key": key,
            "root": root_str,
            "rel_path": rel_posix,
            "path": agents_str,
        });
        let body = serde_json::to_vec(&payload)?;
        atomic_write_bytes(&q_dir.join(format!("{key}.json")), &body)?;
        queued.push(key);
    }
    Ok(queued)
}

const EXEMPT_DOOM_TOOLS: &[&str] = &["hc_wait", "manage_task", "manage_subagents"];

fn normalize_lexical(path: &Path) -> PathBuf {
    let mut out = PathBuf::new();
    for comp in path.components() {
        match comp {
            Component::CurDir => {}
            Component::ParentDir => {
                if !out.pop() {
                    out.push(comp.as_os_str());
                }
            }
            _ => out.push(comp.as_os_str()),
        }
    }
    out
}

fn canonical_normcase_path(path: &Path) -> String {
    let resolved = std::fs::canonicalize(path).unwrap_or_else(|_| {
        let lex = normalize_lexical(path);
        let mut cur = lex.as_path();
        let mut tail = Vec::new();
        while let Some(parent) = cur.parent() {
            if let Some(name) = cur.file_name() {
                tail.push(name.to_os_string());
            }
            if let Ok(base) = std::fs::canonicalize(parent) {
                let mut rebuilt = base;
                for seg in tail.into_iter().rev() {
                    rebuilt.push(seg);
                }
                return rebuilt;
            }
            cur = parent;
        }
        lex
    });
    let text = canonical_path_string(&resolved);
    #[cfg(windows)]
    {
        text.replace('/', "\\").to_lowercase()
    }
    #[cfg(not(windows))]
    {
        text
    }
}

/// Return canonical 10-hex `editerr_<sha256(realpath)[:10]>` tag matching Python `doom_loop_guard.editerr_tag`.
pub fn editerr_tag(target: &Path) -> String {
    format!(
        "editerr_{}",
        sha256_prefix(&canonical_normcase_path(target), 10)
    )
}

/// Remove pending `editerr_<hash10>` advisories for `target` without touching unrelated advisories.
pub fn clear_editerr_advisory(conv_id: &ConvId, target: &Path) -> Result<usize, CoreError> {
    let adv_dir = conv_dir(conv_id)?.join("advisories");
    let suffix = format!("_{}.json", editerr_tag(target));
    let Ok(entries) = std::fs::read_dir(&adv_dir) else {
        return Ok(0);
    };
    let mut removed = 0usize;
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if name_str.ends_with(&suffix) {
            match std::fs::remove_file(entry.path()) {
                Ok(()) => removed += 1,
                Err(err) if err.kind() == std::io::ErrorKind::NotFound => {}
                Err(err) => return Err(CoreError::Io(err)),
            }
        }
    }
    Ok(removed)
}

fn object_is_tool_error(obj: &serde_json::Map<String, Value>) -> bool {
    if ["isError", "is_error", "errored"]
        .iter()
        .any(|k| obj.get(*k).and_then(Value::as_bool) == Some(true))
    {
        return true;
    }
    if ["ok", "success", "passed", "applied"]
        .iter()
        .any(|k| obj.get(*k).and_then(Value::as_bool) == Some(false))
    {
        return true;
    }
    if obj.get("error").is_some_and(value_is_truthy_error) {
        return true;
    }
    obj.get("status")
        .and_then(Value::as_str)
        .is_some_and(|st| FAIL_STATUSES.contains(&st.trim().to_ascii_lowercase().as_str()))
}

fn value_has_nested_error(val: &Value, depth: u8) -> bool {
    if depth > 4 {
        return false;
    }
    match val {
        Value::String(s) => {
            let trimmed = s.trim();
            if (trimmed.starts_with('{') || trimmed.starts_with('['))
                && let Ok(parsed) = serde_json::from_str::<Value>(trimmed)
            {
                return value_has_nested_error(&parsed, depth + 1);
            }
            false
        }
        Value::Array(items) => items
            .iter()
            .any(|item| value_has_nested_error(item, depth + 1)),
        Value::Object(map) => {
            if object_is_tool_error(map) {
                return true;
            }
            for ek in ENVELOPE_KEYS {
                if let Some(sub) = map.get(*ek)
                    && value_has_nested_error(sub, depth + 1)
                {
                    return true;
                }
            }
            map.get("output")
                .is_some_and(|sub| value_has_nested_error(sub, depth + 1))
        }
        _ => false,
    }
}

fn has_nested_tool_error(inp: &HookInput) -> bool {
    inp.top_meta
        .as_ref()
        .is_some_and(|v| value_has_nested_error(v, 0))
        || inp
            .tool_result
            .as_ref()
            .is_some_and(|v| value_has_nested_error(v, 0))
}

/// Handle hot read/lookup and transcript-backed `agent-lsp` `PostToolUse` events natively;
/// delegate shell/edit/complex tools to Python.
pub fn handle(inp: &HookInput) -> Result<PostOutcome, CoreError> {
    if let Some((short, is_lazy)) = extract_lsp_call(inp) {
        if matches!(short.as_str(), "format_document" | "format_range") {
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            return Ok(PostOutcome::Handled);
        }
        if AGENT_LSP_WRITER_TOOLS.contains(&short.as_str()) {
            if !inp.error.is_empty()
                || is_truthy(arg_value(inp, is_lazy, "dry_run").as_deref())
                || is_truthy(arg_value(inp, is_lazy, "dryRun").as_deref())
            {
                bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
                return Ok(PostOutcome::Handled);
            }
            let step_val = read_transcript_step(&inp.transcript_path, inp.step_idx);
            if inp.tool_result.is_some() || inp.top_meta.is_some() || step_val.is_some() {
                if let Some(target) = classify_lsp_disk_mutation(inp, step_val.as_ref()) {
                    if !target.starts_with("mcp:") {
                        let _ = clear_editerr_advisory(&inp.conv_id, Path::new(&target))?;
                    }
                    let relevant = target.starts_with("mcp:")
                        || is_code_relevant_path(Path::new(&target), &inp.artifact_dir);
                    let _ = record_post_tool_receipt(
                        inp,
                        "edit",
                        json!({"path": target, "relevant": relevant, "stepIdx": inp.step_idx}),
                        step_val.as_ref(),
                    )?;
                }
                bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
                return Ok(PostOutcome::Handled);
            }
            return Ok(PostOutcome::FallbackPython);
        }
    }
    if FALLBACK_TOOLS.contains(&inp.tool_name.as_str()) {
        return Ok(PostOutcome::FallbackPython);
    }
    match inp.tool_name.as_str() {
        "read_file" | "view_file" => {
            if !inp.error.is_empty() || has_nested_tool_error(inp) {
                bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
                return Ok(PostOutcome::Handled);
            }
            let raw = first_nonempty(&inp.args, &["Path", "AbsolutePath", "TargetFile", "path"]);
            let Some(target) = resolve_tool_path(raw, &inp.cwd) else {
                bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
                return Ok(PostOutcome::Handled);
            };
            let low = target.to_string_lossy().to_ascii_lowercase();
            if is_memfs_path(&target) || (low.ends_with("skill.md") && low.contains("git")) {
                return Ok(PostOutcome::FallbackPython);
            }
            let roots = extract_workspace_roots(&inp.workspace_paths, &inp.cwd);
            if !roots.is_empty() {
                let _queued = queue_nested_agents_md(&inp.conv_id, &target, &roots)?;
            }
            let _ = clear_editerr_advisory(&inp.conv_id, &target)?;
            mark_read_flag(&inp.conv_id, &target)?;
            let _ = record_post_tool_receipt(
                inp,
                "check",
                json!({"command": inp.tool_name, "categories": ["lookup"], "errored": false, "stepIdx": inp.step_idx}),
                None,
            )?;
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
        t if LOOKUP_TOOLS.contains(&t) => {
            if inp.error.is_empty() && !has_nested_tool_error(inp) {
                let _ = record_post_tool_receipt(
                    inp,
                    "check",
                    json!({"command": inp.tool_name, "categories": ["lookup"], "errored": false, "stepIdx": inp.step_idx}),
                    None,
                )?;
            }
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
        t if t.starts_with("mcp_")
            && !t.starts_with("mcp_omo-native_")
            && !t.starts_with("mcp_omo-bundle_") =>
        {
            Ok(PostOutcome::FallbackPython)
        }
        t => {
            let has_ring =
                conv_dir(&inp.conv_id).is_ok_and(|dir| dir.join("tool_fail_ring.json").is_file());
            if !EXEMPT_DOOM_TOOLS.contains(&t)
                && (!inp.error.is_empty() || has_nested_tool_error(inp) || has_ring)
            {
                return Ok(PostOutcome::FallbackPython);
            }
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeMap;
    use std::path::PathBuf;

    fn mk_input(
        conv_id: &str,
        tool_name: &str,
        args: BTreeMap<String, String>,
        cwd: PathBuf,
        step_idx: i64,
    ) -> HookInput {
        HookInput {
            conv_id: ConvId::new(conv_id),
            tool_name: tool_name.to_owned(),
            args,
            cwd,
            workspace_paths: Vec::new(),
            transcript_path: String::new(),
            artifact_dir: String::new(),
            error: String::new(),
            step_idx,
            agent_name: String::new(),
            tool_result: None,
            top_meta: None,
        }
    }

    #[test]
    fn lsp_all_ten_writers_direct_and_call_mcp_tool() {
        let cwd = PathBuf::from("/workspace/demo");
        let writers = [
            "apply_edit",
            "safe_apply_edit",
            "safe_edit",
            "rename_symbol",
            "commit_session",
            "refactor",
            "replace_symbol_body",
            "insert_after_symbol",
            "insert_before_symbol",
            "safe_delete_symbol",
        ];
        for tool in writers {
            let mut direct_args = BTreeMap::new();
            direct_args.insert("filePath".to_owned(), "src/app.rs".to_owned());
            if tool == "commit_session" {
                direct_args.insert("apply".to_owned(), "true".to_owned());
            }
            let direct_inp = mk_input(
                "t-dir",
                &format!("mcp_omo-native_lsp_{tool}"),
                direct_args,
                cwd.clone(),
                5,
            );
            assert!(
                classify_lsp_disk_mutation(&direct_inp, None).is_some(),
                "direct {tool} must be classified as mutating"
            );

            let mut lazy_args = BTreeMap::new();
            lazy_args.insert("ServerName".to_owned(), "omo-native_lsp".to_owned());
            lazy_args.insert("ToolName".to_owned(), tool.to_owned());
            let nested = if tool == "commit_session" {
                json!({"filePath": "src/app.rs", "apply": true})
            } else {
                json!({"filePath": "src/app.rs"})
            };
            lazy_args.insert("Arguments".to_owned(), nested.to_string());
            let lazy_inp = mk_input("t-lazy", "call_mcp_tool", lazy_args, cwd.clone(), 6);
            assert!(
                classify_lsp_disk_mutation(&lazy_inp, None).is_some(),
                "call_mcp_tool {tool} must be classified as mutating"
            );
        }
    }

    #[test]
    fn lsp_non_mutating_readonly_dry_run_patch_only_and_refused() {
        let cwd = PathBuf::from("/workspace/demo");

        for ro in ["format_document", "format_range"] {
            let mut a = BTreeMap::new();
            a.insert("filePath".to_owned(), "src/app.rs".to_owned());
            let inp = mk_input(
                "t-ro",
                &format!("mcp_omo-native_lsp_{ro}"),
                a,
                cwd.clone(),
                1,
            );
            assert!(classify_lsp_disk_mutation(&inp, None).is_none());
        }

        let mut dry_args = BTreeMap::new();
        dry_args.insert("ServerName".to_owned(), "omo-native_lsp".to_owned());
        dry_args.insert("ToolName".to_owned(), "rename_symbol".to_owned());
        dry_args.insert(
            "Arguments".to_owned(),
            json!({"filePath": "src/app.rs", "dry_run": true}).to_string(),
        );
        let dry_inp = mk_input("t-dry", "call_mcp_tool", dry_args, cwd.clone(), 2);
        assert!(classify_lsp_disk_mutation(&dry_inp, None).is_none());

        let mut commit_args = BTreeMap::new();
        commit_args.insert("filePath".to_owned(), "src/app.rs".to_owned());
        let commit_default = mk_input(
            "t-commit",
            "mcp_omo-native_lsp_commit_session",
            commit_args,
            cwd.clone(),
            3,
        );
        assert!(classify_lsp_disk_mutation(&commit_default, None).is_none());
        let applied_true = json!({"applied": true});
        assert!(classify_lsp_disk_mutation(&commit_default, Some(&applied_true)).is_some());

        let mut safe_args = BTreeMap::new();
        safe_args.insert("filePath".to_owned(), "src/app.rs".to_owned());
        let safe_inp = mk_input("t-safe", "mcp_omo-native_lsp_safe_edit", safe_args, cwd, 4);
        let applied_false = json!({"applied": false, "reason": "hash mismatch"});
        assert!(classify_lsp_disk_mutation(&safe_inp, Some(&applied_false)).is_none());
        let refused = json!({"content": [{"type": "text", "text": "Edit refused: stale file"}]});
        assert!(classify_lsp_disk_mutation(&safe_inp, Some(&refused)).is_none());
        for neg in [
            json!({"error": "version mismatch"}),
            json!({"status": "no_op"}),
            json!({"status": "unchanged"}),
            json!({"status": "failure"}),
            json!({"status": "skipped"}),
            json!({"status": "preview"}),
            json!({"status": "timeout"}),
            json!({"status": "timed_out"}),
            json!({"status": "pending"}),
            json!({"status": "running"}),
            json!({"status": "in_progress"}),
            json!({"status": "queued"}),
            json!({"status": "aborted"}),
            json!({"ok": false}),
            json!({"success": false}),
            json!({"changes": 0}),
            json!({"edits_applied": 0}),
            json!({"files_modified": []}),
            json!({"modified": []}),
        ] {
            assert!(
                classify_lsp_disk_mutation(&safe_inp, Some(&neg)).is_none(),
                "expected rejection for {neg}"
            );
        }
        assert!(classify_lsp_disk_mutation(&safe_inp, Some(&json!({"applied": true}))).is_some());
    }

    #[test]
    fn verification_evidence_requires_confirmed_terminal_success() {
        let cwd = PathBuf::from("/workspace/demo");
        let inp = mk_input("t-ver", "run_command", BTreeMap::new(), cwd, 10);

        assert!(!is_verified_terminal_success(
            "run_command",
            &["test"],
            &inp,
            None
        ));
        for bad in [
            json!({"exitCode": 1, "output": "1 failed"}),
            json!({"status": "running", "bgTaskId": "bg-1"}),
            json!({"status": "completed", "passed": false}),
            json!({"status": "completed", "exit_code": "1"}),
            json!({"status": "completed"}),
            json!({"status": "completed", "exitCode": 1}),
            json!({"status": "completed", "ok": false, "exitCode": 0}),
            json!({"status": "completed", "returncode": "2"}),
        ] {
            assert!(
                !is_verified_terminal_success("run_command", &["test"], &inp, Some(&bad)),
                "expected rejection for {bad}"
            );
        }
        let ok = json!({"exitCode": 0, "output": "10 passed"});
        assert!(!is_verified_terminal_success(
            "run_command",
            &["lookup"],
            &inp,
            Some(&ok)
        ));
        assert!(is_verified_terminal_success(
            "run_command",
            &["test"],
            &inp,
            Some(&ok)
        ));
        let ok_completed = json!({"status": "completed", "exitCode": 0, "stdout": "ok"});
        assert!(is_verified_terminal_success(
            "run_command",
            &["test"],
            &inp,
            Some(&ok_completed)
        ));
        let text_zero = json!("Command exited with code 0.\n\nCommand output:\nok");
        assert!(is_verified_terminal_success(
            "run_command",
            &["lint"],
            &inp,
            Some(&text_zero)
        ));
    }

    #[test]
    fn record_post_tool_receipt_updates_edit_verify_state_json() -> Result<(), CoreError> {
        let tmp = std::env::temp_dir().join(format!(
            "agy-post-tool-state-{}",
            crate::state::now_unix_nanos()
        ));
        let conv = ConvId::new(&format!("rust-ev-{}", crate::state::now_unix_nanos()));
        let edit_inp = mk_input(
            conv.as_str(),
            "mcp_omo-native_lsp_apply_edit",
            BTreeMap::new(),
            tmp.clone(),
            7,
        );
        let _ = record_post_tool_receipt(
            &edit_inp,
            "edit",
            json!({"path": "/workspace/demo/src/a.rs", "relevant": true, "stepIdx": 7}),
            None,
        )?;
        let st1 = read_turn_state(&conv, "edit_verify_state");
        assert_eq!(
            st1.as_ref()
                .and_then(|v| v.get("last_edit_step"))
                .and_then(Value::as_i64),
            Some(7)
        );
        assert_eq!(
            st1.as_ref()
                .and_then(|v| v.get("last_verified_step"))
                .and_then(Value::as_i64),
            Some(0)
        );

        let unconfirmed_cmd = mk_input(
            conv.as_str(),
            "run_command",
            BTreeMap::new(),
            tmp.clone(),
            8,
        );
        let rec_unconf = record_post_tool_receipt(
            &unconfirmed_cmd,
            "check",
            json!({"command": "pytest -q", "categories": ["test"], "errored": false, "stepIdx": 8}),
            None,
        )?;
        assert_eq!(
            rec_unconf.get("verified_success").and_then(Value::as_bool),
            Some(false)
        );
        let st2 = read_turn_state(&conv, "edit_verify_state");
        assert_eq!(
            st2.as_ref()
                .and_then(|v| v.get("last_verified_step"))
                .and_then(Value::as_i64),
            Some(0)
        );

        let confirmed_cmd = mk_input(conv.as_str(), "run_command", BTreeMap::new(), tmp, 9);
        let ok_res = json!({"exitCode": 0, "output": "5 passed"});
        let rec_conf = record_post_tool_receipt(
            &confirmed_cmd,
            "check",
            json!({"command": "pytest -q", "categories": ["test"], "errored": false, "stepIdx": 9}),
            Some(&ok_res),
        )?;
        assert_eq!(
            rec_conf.get("verified_success").and_then(Value::as_bool),
            Some(true)
        );
        let st3 = read_turn_state(&conv, "edit_verify_state");
        assert_eq!(
            st3.as_ref()
                .and_then(|v| v.get("last_verified_step"))
                .and_then(Value::as_i64),
            Some(9)
        );
        let dir = conv_dir(&conv)?;
        std::fs::remove_dir_all(dir)?;
        Ok(())
    }

    #[test]
    fn nested_agents_md_queues_hierarchy_skips_root_and_delivered() -> Result<(), CoreError> {
        let base = std::env::temp_dir().join(format!(
            "agy-nested-agents-{}",
            crate::state::now_unix_nanos()
        ));
        let ws = base.join("ws");
        let deep_dir = ws.join("a").join("b");
        std::fs::create_dir_all(&deep_dir)?;
        std::fs::write(ws.join("AGENTS.md"), "# root agents\n")?;
        std::fs::write(ws.join("top.rs"), "fn top() {}\n")?;
        std::fs::write(ws.join("a").join("AGENTS.md"), "# a agents\n")?;
        std::fs::write(deep_dir.join("AGENTS.md"), "# b agents\n")?;
        let target = deep_dir.join("mod.rs");
        std::fs::write(&target, "fn b() {}\n")?;

        let conv = ConvId::new(&format!("rust-nested-{}", crate::state::now_unix_nanos()));
        let top_keys =
            queue_nested_agents_md(&conv, &ws.join("top.rs"), std::slice::from_ref(&ws))?;
        assert!(top_keys.is_empty(), "root AGENTS.md must never be queued");

        let keys = queue_nested_agents_md(&conv, &target, std::slice::from_ref(&ws))?;
        assert_eq!(keys.len(), 2);
        let q_dir = conv_dir(&conv)?.join("nested_q");
        let first: Value = serde_json::from_str(&std::fs::read_to_string(
            q_dir.join(format!("{}.json", keys[0])),
        )?)?;
        let second: Value = serde_json::from_str(&std::fs::read_to_string(
            q_dir.join(format!("{}.json", keys[1])),
        )?)?;
        assert_eq!(
            first.get("rel_path").and_then(Value::as_str),
            Some("a/AGENTS.md")
        );
        assert_eq!(
            second.get("rel_path").and_then(Value::as_str),
            Some("a/b/AGENTS.md")
        );

        let delivered_path = conv_dir(&conv)?.join("injected_nested_agents.json");
        atomic_write_bytes(
            &delivered_path,
            &serde_json::to_vec(&json!({ keys[0].as_str(): true }))?,
        )?;
        let retry_keys = queue_nested_agents_md(&conv, &target, std::slice::from_ref(&ws))?;
        assert_eq!(retry_keys, vec![keys[1].clone()]);

        std::fs::remove_dir_all(conv_dir(&conv)?)?;
        std::fs::remove_dir_all(&base)?;
        Ok(())
    }

    #[test]
    fn nested_agents_md_multi_root_distinct_keys_and_symlink_escape() -> Result<(), CoreError> {
        let base = std::env::temp_dir().join(format!(
            "agy-nested-multi-{}",
            crate::state::now_unix_nanos()
        ));
        let root_a = base.join("root_a");
        let root_b = base.join("root_b");
        let outside = base.join("outside");
        std::fs::create_dir_all(root_a.join("pkg"))?;
        std::fs::create_dir_all(root_b.join("pkg"))?;
        std::fs::create_dir_all(&outside)?;
        std::fs::write(root_a.join("AGENTS.md"), "# root a\n")?;
        std::fs::write(root_a.join("pkg").join("AGENTS.md"), "# pkg a\n")?;
        std::fs::write(root_b.join("pkg").join("AGENTS.md"), "# pkg b\n")?;
        let file_a = root_a.join("pkg").join("mod.rs");
        let file_b = root_b.join("pkg").join("mod.rs");
        let ext_file = outside.join("secret.rs");
        std::fs::write(&file_a, "fn a() {}\n")?;
        std::fs::write(&file_b, "fn b() {}\n")?;
        std::fs::write(outside.join("AGENTS.md"), "# outside\n")?;
        std::fs::write(&ext_file, "fn s() {}\n")?;

        let conv = ConvId::new(&format!("rust-multi-{}", crate::state::now_unix_nanos()));
        let roots = vec![root_a.clone(), root_b.clone()];
        let ka = queue_nested_agents_md(&conv, &file_a, &roots)?;
        let kb = queue_nested_agents_md(&conv, &file_b, &roots)?;
        assert_eq!(ka.len(), 1);
        assert_eq!(kb.len(), 1);
        assert_ne!(
            ka[0], kb[0],
            "distinct roots with same rel_path must not collide"
        );

        let ext_keys = queue_nested_agents_md(&conv, &ext_file, &roots)?;
        assert!(ext_keys.is_empty());

        #[cfg(unix)]
        {
            let esc_link = root_a.join("pkg").join("escape.rs");
            std::os::unix::fs::symlink(&ext_file, &esc_link)?;
            assert!(queue_nested_agents_md(&conv, &esc_link, &roots)?.is_empty());

            let evil_dir = root_a.join("evil");
            std::fs::create_dir_all(&evil_dir)?;
            std::os::unix::fs::symlink(outside.join("AGENTS.md"), evil_dir.join("AGENTS.md"))?;
            let evil_file = evil_dir.join("code.rs");
            std::fs::write(&evil_file, "fn e() {}\n")?;
            assert!(queue_nested_agents_md(&conv, &evil_file, &roots)?.is_empty());

            let root_link_dir = root_a.join("rootlink");
            std::fs::create_dir_all(&root_link_dir)?;
            std::os::unix::fs::symlink(root_a.join("AGENTS.md"), root_link_dir.join("AGENTS.md"))?;
            let rl_file = root_link_dir.join("code.rs");
            std::fs::write(&rl_file, "fn r() {}\n")?;
            assert!(queue_nested_agents_md(&conv, &rl_file, &roots)?.is_empty());
        }

        std::fs::remove_dir_all(conv_dir(&conv)?)?;
        std::fs::remove_dir_all(&base)?;
        Ok(())
    }

    #[test]
    fn read_file_and_lsp_writer_clear_matching_editerr_advisory_and_respect_nested_errors()
    -> Result<(), CoreError> {
        let base = std::env::temp_dir().join(format!(
            "agy-editerr-clear-{}",
            crate::state::now_unix_nanos()
        ));
        let ws = base.join("ws");
        std::fs::create_dir_all(&ws)?;
        let target = ws.join("app.py");
        std::fs::write(&target, "x = 1\n")?;

        let conv = ConvId::new(&format!("rust-editerr-{}", crate::state::now_unix_nanos()));
        let adv_dir = conv_dir(&conv)?.join("advisories");
        let tag = editerr_tag(&target);
        assert_eq!(tag.len(), "editerr_".len() + 10);
        let match_file = adv_dir.join(format!("00000000000000000001_1_{tag}.json"));
        let syntax_file = adv_dir.join(format!(
            "00000000000000000002_1_syntax_{}.json",
            &tag["editerr_".len()..]
        ));
        let other_file = adv_dir.join("00000000000000000003_1_editerr_deadbeef00.json");
        std::fs::write(&match_file, r#"{"tag":"editerr","text":"err","ts":1.0}"#)?;
        std::fs::write(&syntax_file, r#"{"tag":"syntax","text":"syn","ts":1.0}"#)?;
        std::fs::write(&other_file, r#"{"tag":"editerr","text":"other","ts":1.0}"#)?;

        let mut args = BTreeMap::new();
        args.insert("Path".to_owned(), target.to_string_lossy().into_owned());
        let mut failed_read = mk_input(conv.as_str(), "read_file", args.clone(), ws.clone(), 1);
        failed_read.tool_result = Some(json!({"isError": true, "error": "ENOENT"}));
        assert_eq!(handle(&failed_read)?, PostOutcome::Handled);
        assert!(match_file.is_file(), "failed read must not clear editerr");

        let ok_read = mk_input(conv.as_str(), "read_file", args, ws.clone(), 2);
        assert_eq!(handle(&ok_read)?, PostOutcome::Handled);
        assert!(!match_file.exists(), "clean read must clear editerr");
        assert!(syntax_file.is_file(), "clean read must preserve syntax");
        assert!(other_file.is_file(), "clean read must preserve other path");

        std::fs::write(&match_file, r#"{"tag":"editerr","text":"err","ts":2.0}"#)?;
        let mut lsp_args = BTreeMap::new();
        lsp_args.insert("filePath".to_owned(), target.to_string_lossy().into_owned());
        let mut lsp_fail = mk_input(
            conv.as_str(),
            "mcp_omo-native_lsp_safe_edit",
            lsp_args.clone(),
            ws.clone(),
            3,
        );
        lsp_fail.tool_result = Some(json!({"applied": false}));
        assert_eq!(handle(&lsp_fail)?, PostOutcome::Handled);
        assert!(match_file.is_file(), "rejected lsp edit must keep editerr");

        let mut lsp_ok = mk_input(
            conv.as_str(),
            "mcp_omo-native_lsp_safe_edit",
            lsp_args,
            ws,
            4,
        );
        lsp_ok.tool_result = Some(json!({"applied": true}));
        assert_eq!(handle(&lsp_ok)?, PostOutcome::Handled);
        assert!(!match_file.exists(), "clean lsp edit must clear editerr");

        std::fs::remove_dir_all(conv_dir(&conv)?)?;
        std::fs::remove_dir_all(&base)?;
        Ok(())
    }

    #[test]
    fn read_file_json_string_error_envelopes_preserve_editerr_and_skip_read_and_receipt()
    -> Result<(), CoreError> {
        let base = std::env::temp_dir().join(format!(
            "agy-json-str-err-{}",
            crate::state::now_unix_nanos()
        ));
        let ws = base.join("ws");
        std::fs::create_dir_all(&ws)?;
        let target = ws.join("app.py");
        std::fs::write(&target, "x = 1\n")?;
        let target_str = target.to_string_lossy().into_owned();

        let cases: [(&str, Value); 6] = [
            (
                "toolResult-json-str",
                json!({"toolResult": "{\"isError\": true, \"error\": \"boom\"}"}),
            ),
            ("output-json-str", json!({"output": "{\"isError\": true}"})),
            (
                "nested-output-json-str",
                json!({"toolResult": {"output": "{\"isError\": true}"}}),
            ),
            (
                "nested-passed-false-str",
                json!({"toolResult": {"result": "{\"passed\": false}"}}),
            ),
            (
                "applied-false-str",
                json!({"toolResult": "{\"applied\": false}"}),
            ),
            (
                "array-status-failed-str",
                json!({"toolResult": "[{\"status\": \"failed\"}]"}),
            ),
        ];

        for (idx, (label, mut payload)) in cases.into_iter().enumerate() {
            let conv = ConvId::new(&format!(
                "rust-jstr-{label}-{}",
                crate::state::now_unix_nanos()
            ));
            if let Some(obj) = payload.as_object_mut() {
                obj.insert(
                    "conversationId".to_owned(),
                    Value::String(conv.as_str().to_owned()),
                );
                obj.insert(
                    "cwd".to_owned(),
                    Value::String(ws.to_string_lossy().into_owned()),
                );
                obj.insert("stepIdx".to_owned(), Value::from(idx + 1));
                obj.insert(
                    "toolCall".to_owned(),
                    json!({"name": "read_file", "args": {"Path": target_str}}),
                );
            }
            let adv_dir = conv_dir(&conv)?.join("advisories");
            let tag = editerr_tag(&target);
            let match_file = adv_dir.join(format!("00000000000000000001_1_{tag}.json"));
            std::fs::write(&match_file, r#"{"tag":"editerr","text":"err","ts":1.0}"#)?;

            let raw = serde_json::to_string(&payload)?;
            let parsed = crate::types::parse_hook_input(&raw)?
                .ok_or_else(|| CoreError::InvalidArg(format!("failed to parse case {label}")))?;
            assert_eq!(handle(&parsed)?, PostOutcome::Handled);
            assert!(match_file.is_file(), "{label}: cleared editerr");
            assert!(
                !crate::state::has_read_flag(&conv, &target),
                "{label}: marked read"
            );
            assert_eq!(
                std::fs::read_dir(conv_dir(&conv)?.join("receipts"))?.count(),
                0
            );
            std::fs::remove_dir_all(conv_dir(&conv)?)?;
        }

        let deep = json!({"result": {"result": {"result": {"result": {"result": {"result": {"isError": true}}}}}}});
        assert!(!value_has_nested_error(&deep, 0));
        assert!(!value_has_nested_error(
            &Value::String("{not valid json".to_owned()),
            0
        ));

        std::fs::remove_dir_all(&base)?;
        Ok(())
    }

    #[test]
    fn direct_external_mcp_falls_back_to_python() -> Result<(), CoreError> {
        let inp = mk_input(
            "t-ext-mcp",
            "mcp_local-skills_load_skill",
            BTreeMap::new(),
            PathBuf::from("/workspace/demo"),
            4,
        );
        assert_eq!(handle(&inp)?, PostOutcome::FallbackPython);
        Ok(())
    }
}

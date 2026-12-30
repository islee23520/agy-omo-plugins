//! Provably fail-closed Stop hook fast-path matching `hook_stop.py`.

use crate::pre_tool::expand_home;
use crate::stale_guard::{GuardStatus, check_guard_state};
use crate::state::{conv_dir_readonly, surface_base};
use crate::types::{ConvId, CoreError, EvalOutcome};
use serde_json::Value;
use std::fs;
use std::path::{Component, Path, PathBuf};

const INTERRUPT_STOP_REASONS: &[&str] = &[
    "USER_CANCELED",
    "ERROR",
    "MAX_INVOCATIONS",
    "MAX_FORCED_INVOCATIONS",
    "MAX_TOKEN_BUDGET_EXCEEDED",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ConvIdField {
    Empty,
    Str(String),
    Unsupported,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExecutionNum {
    Absent,
    Valid(i64),
    Invalid,
}

#[derive(Debug, Clone)]
pub struct StopInput {
    pub conv_id: ConvIdField,
    pub termination_reason: Option<String>,
    pub aborted: bool,
    pub fully_idle: Option<bool>,
    pub will_retry: bool,
    pub has_pending_question: bool,
    pub execution_num: ExecutionNum,
    pub transcript_path: String,
    pub final_model_output: String,
    pub roots: Vec<String>,
}

pub fn parse_stop_input(raw: &str) -> Result<Option<StopInput>, CoreError> {
    if raw.trim().is_empty() {
        return Ok(None);
    }
    let val: Value = serde_json::from_str(raw)?;
    let Some(obj) = val.as_object() else {
        return Ok(None);
    };
    let conv_id = match obj.get("conversationId") {
        None | Some(Value::Null | Value::Bool(false)) => ConvIdField::Empty,
        Some(Value::String(s)) => {
            let trimmed = s.trim();
            if trimmed.is_empty() {
                ConvIdField::Empty
            } else {
                ConvIdField::Str(trimmed.to_owned())
            }
        }
        Some(_) => ConvIdField::Unsupported,
    };
    let termination_reason = obj
        .get("terminationReason")
        .and_then(Value::as_str)
        .map(str::to_owned);
    let aborted = obj.get("aborted").and_then(Value::as_bool) == Some(true);
    let fully_idle = obj.get("fullyIdle").and_then(Value::as_bool);
    let will_retry = obj.get("willRetry").and_then(Value::as_bool) == Some(true);
    let has_pending_question = obj.get("hasPendingQuestion").and_then(Value::as_bool) == Some(true);
    let execution_num = match obj.get("executionNum") {
        None | Some(Value::Null) => ExecutionNum::Absent,
        Some(Value::Number(n)) => n
            .as_i64()
            .map_or(ExecutionNum::Invalid, ExecutionNum::Valid),
        Some(Value::String(s)) => s
            .trim()
            .parse::<i64>()
            .map_or(ExecutionNum::Invalid, ExecutionNum::Valid),
        Some(_) => ExecutionNum::Invalid,
    };
    let transcript_path = obj
        .get("transcriptPath")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_owned();
    let final_model_output = obj
        .get("finalModelOutput")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_owned();
    let mut roots = Vec::new();
    if let Some(cwd) = obj
        .get("cwd")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        roots.push(cwd.to_owned());
    }
    if let Some(arr) = obj.get("workspacePaths").and_then(Value::as_array) {
        for item in arr {
            if let Some(wp) = item.as_str().map(str::trim).filter(|s| !s.is_empty()) {
                roots.push(wp.to_owned());
            }
        }
    }
    Ok(Some(StopInput {
        conv_id,
        termination_reason,
        aborted,
        fully_idle,
        will_retry,
        has_pending_question,
        execution_num,
        transcript_path,
        final_model_output,
        roots,
    }))
}

fn dir_has_json_files(dir: &Path) -> bool {
    let Ok(entries) = fs::read_dir(dir) else {
        return false;
    };
    for ent in entries.flatten() {
        if ent
            .path()
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("json"))
        {
            return true;
        }
    }
    false
}

fn path_ancestors_have_omo_or_worktree(start: &Path) -> bool {
    let mut cur: Option<&Path> = Some(start);
    while let Some(dir) = cur {
        if dir.join(".omo").is_dir() || dir.join(".git").is_file() {
            return true;
        }
        cur = dir.parent();
    }
    false
}

fn resolve_abs_root(raw: &str) -> Option<PathBuf> {
    let expanded = if raw.starts_with('~') {
        expand_home(raw)
    } else {
        PathBuf::from(raw)
    };
    let abs = if expanded.is_absolute() {
        expanded
    } else {
        std::env::current_dir().ok()?.join(expanded)
    };
    abs.is_absolute().then_some(abs)
}

fn any_root_has_omo_or_worktree(roots: &[String]) -> bool {
    for raw in roots {
        if Path::new(raw)
            .components()
            .any(|c| matches!(c, Component::ParentDir | Component::CurDir))
        {
            return true;
        }
        let Some(abs) = resolve_abs_root(raw) else {
            return true;
        };
        if path_ancestors_have_omo_or_worktree(&abs) {
            return true;
        }
        let Ok(canon) = fs::canonicalize(&abs) else {
            return true;
        };
        if canon != abs && path_ancestors_have_omo_or_worktree(&canon) {
            return true;
        }
    }
    false
}

/// Return `AllowFastPath` ONLY when `hook_stop.py` is provably guaranteed to emit `{}` with zero side effects.
pub fn evaluate(inp: &StopInput) -> EvalOutcome {
    let raw_conv_id = match &inp.conv_id {
        ConvIdField::Empty => return EvalOutcome::AllowFastPath,
        ConvIdField::Unsupported => return EvalOutcome::FallbackPython,
        ConvIdField::Str(s) => s.as_str(),
    };
    let term = inp.termination_reason.as_deref().unwrap_or("");
    if inp.aborted || INTERRUPT_STOP_REASONS.contains(&term) {
        return EvalOutcome::FallbackPython;
    }
    if inp.has_pending_question {
        return EvalOutcome::FallbackPython;
    }
    if (!term.is_empty() && term != "NO_TOOL_CALL")
        || inp.fully_idle == Some(false)
        || inp.will_retry
    {
        return EvalOutcome::AllowFastPath;
    }
    let cid = ConvId::new(raw_conv_id);
    if check_guard_state(&cid) != GuardStatus::Clear {
        return EvalOutcome::FallbackPython;
    }
    match inp.execution_num {
        ExecutionNum::Invalid => return EvalOutcome::FallbackPython,
        ExecutionNum::Valid(n) if n >= 15 && inp.transcript_path.is_empty() => {
            return EvalOutcome::AllowFastPath;
        }
        ExecutionNum::Absent | ExecutionNum::Valid(_) => {}
    }
    if !inp.final_model_output.trim().is_empty() || !inp.transcript_path.is_empty() {
        return EvalOutcome::FallbackPython;
    }
    if surface_base().join("_hc_lanes.json").is_file() {
        return EvalOutcome::FallbackPython;
    }
    let cdir = conv_dir_readonly(&cid);
    if cdir.join("active_todos.json").is_file()
        || cdir.join("ultrawork_armed.json").is_file()
        || cdir.join("edit_verify_state.json").is_file()
        || dir_has_json_files(&cdir.join("receipts"))
    {
        return EvalOutcome::FallbackPython;
    }
    if any_root_has_omo_or_worktree(&inp.roots) {
        return EvalOutcome::FallbackPython;
    }
    EvalOutcome::AllowFastPath
}

#[cfg(test)]
mod tests {
    use super::{evaluate, parse_stop_input};
    use crate::types::EvalOutcome;

    fn eval_json(s: &str) -> EvalOutcome {
        let parsed = parse_stop_input(s);
        assert!(parsed.is_ok());
        match parsed.ok().flatten() {
            Some(inp) => evaluate(&inp),
            None => EvalOutcome::AllowFastPath,
        }
    }

    #[test]
    fn preserves_interrupt_side_effects_before_will_retry() {
        let err_retry = r#"{"conversationId":"c1","terminationReason":"ERROR","willRetry":true}"#;
        assert_eq!(eval_json(err_retry), EvalOutcome::FallbackPython);

        let aborted = r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","aborted":true,"fullyIdle":false}"#;
        assert_eq!(eval_json(aborted), EvalOutcome::FallbackPython);

        let pending_q = r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","hasPendingQuestion":true,"willRetry":true}"#;
        assert_eq!(eval_json(pending_q), EvalOutcome::FallbackPython);

        let numeric_cid = r#"{"conversationId":7,"terminationReason":"ERROR"}"#;
        assert_eq!(eval_json(numeric_cid), EvalOutcome::FallbackPython);
    }

    #[test]
    fn fast_exits_only_provably_side_effect_free_payloads() {
        assert_eq!(
            eval_json(r#"{"conversationId":""}"#),
            EvalOutcome::AllowFastPath
        );
        assert_eq!(
            eval_json(
                r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","fullyIdle":false}"#
            ),
            EvalOutcome::AllowFastPath
        );
        assert_eq!(
            eval_json(
                r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","willRetry":true}"#
            ),
            EvalOutcome::AllowFastPath
        );
        assert_eq!(
            eval_json(r#"{"conversationId":"c1","terminationReason":"TOOL_CALL"}"#),
            EvalOutcome::AllowFastPath
        );
        assert_eq!(
            eval_json(
                r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","executionNum":15}"#
            ),
            EvalOutcome::AllowFastPath
        );
    }

    #[test]
    fn delegates_when_prose_or_transcript_present() {
        assert_eq!(
            eval_json(
                r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","finalModelOutput":"All tests passed."}"#
            ),
            EvalOutcome::FallbackPython
        );
        assert_eq!(
            eval_json(
                r#"{"conversationId":"c1","terminationReason":"NO_TOOL_CALL","transcriptPath":"/tmp/t.jsonl"}"#
            ),
            EvalOutcome::FallbackPython
        );
    }
}

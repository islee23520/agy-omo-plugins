//! Typed boundary values, branded IDs, and error types for `agy-omo-core`.

use serde_json::Value;
use std::collections::BTreeMap;
use std::path::PathBuf;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum CoreError {
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),
    #[error("JSON parse error: {0}")]
    Json(#[from] serde_json::Error),
    #[error("invalid argument: {0}")]
    InvalidArg(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConvId(String);

impl ConvId {
    pub fn new(raw: &str) -> Self {
        let trimmed = raw.trim();
        Self(if trimmed.is_empty() {
            "default".to_owned()
        } else {
            trimmed.to_owned()
        })
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct HookInput {
    pub conv_id: ConvId,
    pub tool_name: String,
    pub args: BTreeMap<String, String>,
    pub cwd: PathBuf,
    pub workspace_paths: Vec<String>,
    pub transcript_path: String,
    pub artifact_dir: String,
    pub error: String,
    pub step_idx: i64,
    pub agent_name: String,
    pub tool_result: Option<Value>,
    pub top_meta: Option<Value>,
}

const TOP_RESULT_KEYS: &[&str] = &[
    "toolResult",
    "result",
    "toolResponse",
    "toolOutput",
    "output",
    "response",
];

const TOP_META_KEYS: &[&str] = &[
    "isError",
    "is_error",
    "errored",
    "status",
    "ok",
    "success",
    "passed",
    "applied",
    "dry_run",
    "dryRun",
    "refused",
    "patch_only",
    "patchOnly",
    "exitCode",
    "exit_code",
    "returncode",
    "returnCode",
    "background",
    "pending",
    "bgTaskId",
    "taskId",
    "changes",
    "edits_applied",
    "editsApplied",
    "files_modified",
    "filesModified",
    "modified",
    "stdout",
];

fn extract_error_string(val: Option<&Value>) -> String {
    match val {
        None | Some(Value::Null | Value::Bool(false)) => String::new(),
        Some(Value::String(s)) => s.trim().to_owned(),
        Some(Value::Bool(true)) => "true".to_owned(),
        Some(Value::Number(n)) if n.as_i64() == Some(0) || n.as_f64() == Some(0.0) => String::new(),
        Some(Value::Array(a)) if a.is_empty() => String::new(),
        Some(Value::Object(m)) if m.is_empty() => String::new(),
        Some(other) => serde_json::to_string(other).unwrap_or_default(),
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EvalOutcome {
    AllowFastPath,
    FallbackPython,
}

fn value_to_string(v: &Value) -> Option<String> {
    match v {
        Value::Null => None,
        Value::String(s) => Some(s.clone()),
        Value::Bool(b) => Some(if *b { "True" } else { "False" }.to_owned()),
        Value::Number(n) => Some(n.to_string()),
        Value::Array(_) | Value::Object(_) => serde_json::to_string(v).ok(),
    }
}

fn extract_tool_args(
    tool_name: &str,
    tc: Option<&serde_json::Map<String, Value>>,
) -> BTreeMap<String, String> {
    let mut args = BTreeMap::new();
    let Some(raw_args) = tc.and_then(|t| t.get("args")).and_then(Value::as_object) else {
        return args;
    };
    for (k, v) in raw_args {
        if let Some(s) = value_to_string(v) {
            args.insert(k.clone(), s);
        }
    }
    if tool_name == "call_mcp_tool"
        && let Some(nested) = raw_args.get("Arguments").and_then(Value::as_object)
    {
        for key in [
            "category",
            "role",
            "template",
            "command",
            "filePath",
            "path",
            "file_path",
            "file",
            "uri",
            "workdir",
            "apply",
            "write",
            "dry_run",
            "dryRun",
            "machine",
        ] {
            if let Some(s) = nested.get(key).and_then(value_to_string) {
                args.insert(format!("mcp_{key}"), s);
            }
        }
    }
    args
}

fn extract_top_meta(obj: &serde_json::Map<String, Value>) -> Option<Value> {
    let mut top_map = serde_json::Map::new();
    for k in TOP_META_KEYS {
        if let Some(v) = obj.get(*k).filter(|v| !v.is_null()) {
            top_map.insert((*k).to_owned(), v.clone());
        }
    }
    if top_map.is_empty() {
        None
    } else {
        Some(Value::Object(top_map))
    }
}

/// Parse Antigravity hook stdin JSON into a normalized `HookInput`.
pub fn parse_hook_input(raw: &str) -> Result<Option<HookInput>, CoreError> {
    if raw.trim().is_empty() {
        return Ok(None);
    }
    let val: Value = serde_json::from_str(raw)?;
    let Some(obj) = val.as_object() else {
        return Ok(None);
    };
    let tc = obj.get("toolCall").and_then(Value::as_object);
    let tool_name = tc
        .and_then(|t| t.get("name"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_owned();
    let args = extract_tool_args(&tool_name, tc);
    let workspace_paths: Vec<String> = obj
        .get("workspacePaths")
        .and_then(Value::as_array)
        .map(|arr| {
            arr.iter()
                .filter_map(Value::as_str)
                .map(str::trim)
                .filter(|s| !s.is_empty())
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default();
    let ws_first = workspace_paths.first().map_or("", String::as_str);
    let cwd_raw = obj
        .get("cwd")
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .unwrap_or(ws_first);
    let cwd = if cwd_raw.is_empty() {
        std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
    } else {
        PathBuf::from(cwd_raw)
    };
    let tool_result = TOP_RESULT_KEYS
        .iter()
        .find_map(|k| obj.get(*k).filter(|v| !v.is_null()).cloned());
    let conv_id = ConvId::new(
        obj.get("conversationId")
            .and_then(Value::as_str)
            .unwrap_or("default"),
    );
    let is_mem_persona = |s: &str| {
        matches!(
            s.trim().to_ascii_lowercase().as_str(),
            "dream" | "reflection" | "facts" | "kibitzer"
        )
    };
    let agent_name = [
        "agentName",
        "agentType",
        "subagentName",
        "subagentType",
        "persona",
    ]
    .iter()
    .find_map(|k| {
        obj.get(*k)
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| is_mem_persona(s))
    })
    .map(str::to_owned)
    .or_else(|| {
        ["AGY_AGENT_NAME", "OMO_AGENT_NAME"].iter().find_map(|ek| {
            std::env::var(ek)
                .ok()
                .map(|v| v.trim().to_owned())
                .filter(|s| is_mem_persona(s))
        })
    })
    .unwrap_or_default();
    Ok(Some(HookInput {
        conv_id,
        tool_name,
        args,
        cwd,
        workspace_paths,
        transcript_path: obj
            .get("transcriptPath")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        artifact_dir: obj
            .get("artifactDirectoryPath")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        error: extract_error_string(obj.get("error")),
        step_idx: obj.get("stepIdx").and_then(Value::as_i64).unwrap_or(0),
        agent_name,
        tool_result,
        top_meta: extract_top_meta(obj),
    }))
}

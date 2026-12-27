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

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct HookInput {
    pub conv_id: ConvId,
    pub tool_name: String,
    pub args: BTreeMap<String, String>,
    pub cwd: PathBuf,
    pub transcript_path: String,
    pub artifact_dir: String,
    pub error: String,
    pub step_idx: i64,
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
    let mut args = BTreeMap::new();
    if let Some(raw_args) = tc.and_then(|t| t.get("args")).and_then(Value::as_object) {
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
                "uri",
                "workdir",
                "apply",
                "machine",
            ] {
                if let Some(s) = nested.get(key).and_then(value_to_string) {
                    args.insert(format!("mcp_{key}"), s);
                }
            }
        }
    }
    let ws_first = obj
        .get("workspacePaths")
        .and_then(Value::as_array)
        .and_then(|a| a.first())
        .and_then(Value::as_str)
        .unwrap_or("");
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
    let conv_id = ConvId::new(
        obj.get("conversationId")
            .and_then(Value::as_str)
            .unwrap_or("default"),
    );
    Ok(Some(HookInput {
        conv_id,
        tool_name,
        args,
        cwd,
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
        error: obj
            .get("error")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned(),
        step_idx: obj.get("stepIdx").and_then(Value::as_i64).unwrap_or(0),
    }))
}

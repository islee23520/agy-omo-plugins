//! Native fast-path `PostToolUse` handler for read/lookup flags; delegates shell & edits to Python.

use crate::pre_tool::{expand_home, first_nonempty, home_dir, resolve_tool_path};
use crate::state::{bump_tool_watermark, mark_read_flag, record_receipt};
use crate::types::{CoreError, HookInput};
use serde_json::json;
use std::path::Path;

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
    "mcp_omo-native_relay_relay_write_file",
    "mcp_omo-native_relay_relay_edit_file",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PostOutcome {
    Handled,
    FallbackPython,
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

/// Handle hot read/lookup `PostToolUse` events natively; delegate shell/edit/complex tools to Python.
pub fn handle(inp: &HookInput) -> Result<PostOutcome, CoreError> {
    if FALLBACK_TOOLS.contains(&inp.tool_name.as_str()) {
        return Ok(PostOutcome::FallbackPython);
    }
    match inp.tool_name.as_str() {
        "read_file" | "view_file" => {
            if !inp.error.is_empty() {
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
            mark_read_flag(&inp.conv_id, &target)?;
            record_receipt(
                &inp.conv_id,
                "check",
                json!({"command": inp.tool_name, "categories": ["lookup"], "errored": false, "stepIdx": inp.step_idx}),
            )?;
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
        t if LOOKUP_TOOLS.contains(&t) => {
            if inp.error.is_empty() {
                record_receipt(
                    &inp.conv_id,
                    "check",
                    json!({"command": inp.tool_name, "categories": ["lookup"], "errored": false, "stepIdx": inp.step_idx}),
                )?;
            }
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
        _ => {
            bump_tool_watermark(&inp.conv_id, inp.step_idx)?;
            Ok(PostOutcome::Handled)
        }
    }
}

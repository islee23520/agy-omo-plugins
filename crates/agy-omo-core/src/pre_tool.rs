//! Native fast-path `PreToolUse` evaluator with 100%-parity Python delegation for complex rules.

use crate::shell_parse::{split_segments, strip_quotes};
use crate::state::{has_memory_persona_marker, has_read_flag};
use crate::types::{EvalOutcome, HookInput};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};

const GUARDED_PRE_TOOLS: &[&str] = &[
    "run_command",
    "shell_exec",
    "mcp_omo-native_relay_relay_shell",
    "mcp_omo-native_relay_relay_fanout",
    "call_mcp_tool",
    "write_file",
    "write_to_file",
    "run_workflow",
    "invoke_subagent",
    "swarm",
];

const SAFE_READONLY_BINS: &[&str] = &[
    "ls", "ll", "pwd", "which", "where", "whoami", "uname", "id", "cat", "head", "tail", "wc",
    "file", "stat", "readlink", "realpath", "grep", "egrep", "fgrep", "du", "df", "echo", "printf",
    "true", "false", "printenv",
];

const SAFE_GIT_READONLY_SUBS: &[&str] = &[
    "status",
    "diff",
    "log",
    "show",
    "rev-parse",
    "ls-files",
    "describe",
    "version",
];

const SHELL_META_CHARS: &[char] = &[
    '|', '&', ';', '>', '<', '`', '$', '\n', '\r', '(', ')', '{', '}', '\'', '"', '\\',
];

const SENSITIVE_KEYWORDS: &[&str] = &[
    "cookie",
    "captcha",
    "turnstile",
    "cloak",
    "bypass",
    "webdriver",
    "undetected",
    "co-authored-by",
];

pub fn first_nonempty<'a>(args: &'a BTreeMap<String, String>, keys: &[&str]) -> &'a str {
    for &k in keys {
        if let Some(val) = args.get(k)
            && !val.trim().is_empty()
        {
            return val.as_str();
        }
    }
    ""
}

pub(crate) fn expand_home(raw: &str) -> PathBuf {
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\"))
        && let Some(home) = home_dir()
    {
        let trimmed = rest.trim_start_matches(['/', '\\']);
        if trimmed.is_empty() {
            return home;
        }
        let mut buf = home.into_os_string();
        if !buf.to_string_lossy().ends_with(['/', '\\']) {
            buf.push(std::path::MAIN_SEPARATOR_STR);
        }
        buf.push(trimmed);
        return PathBuf::from(buf);
    }
    if raw == "~"
        && let Some(home) = home_dir()
    {
        return home;
    }
    PathBuf::from(raw)
}

pub fn home_dir() -> Option<PathBuf> {
    #[cfg(windows)]
    {
        std::env::var_os("USERPROFILE")
            .or_else(|| std::env::var_os("HOME"))
            .map(PathBuf::from)
    }
    #[cfg(not(windows))]
    {
        std::env::var_os("HOME")
            .or_else(|| std::env::var_os("USERPROFILE"))
            .map(PathBuf::from)
    }
}

pub fn resolve_tool_path(raw: &str, cwd: &Path) -> Option<PathBuf> {
    let mut cleaned = raw.trim();
    while cleaned.len() >= 2 {
        let stripped = strip_quotes(cleaned).trim();
        if stripped.len() == cleaned.len() {
            break;
        }
        cleaned = stripped;
    }
    if cleaned.is_empty() {
        return None;
    }
    let expanded = expand_home(cleaned);
    if expanded.is_absolute() {
        Some(expanded)
    } else {
        Some(cwd.join(expanded))
    }
}

pub fn is_exempt_write_path(target: &Path, artifact_dir: &str) -> bool {
    let canon = fs::canonicalize(target).unwrap_or_else(|_| target.to_path_buf());
    let tmp = fs::canonicalize(std::env::temp_dir()).unwrap_or_else(|_| std::env::temp_dir());
    if canon.starts_with(&tmp) || canon.starts_with("/tmp") {
        return true;
    }
    let norm = canon.to_string_lossy().replace('\\', "/");
    if norm.contains("/.omo/") || norm.contains("/brain/") {
        return true;
    }
    if !artifact_dir.is_empty() {
        let art = fs::canonicalize(Path::new(artifact_dir))
            .unwrap_or_else(|_| PathBuf::from(artifact_dir));
        if canon == art || canon.starts_with(&art) {
            return true;
        }
    }
    false
}

fn is_provably_safe_readonly_shell(cmd: &str) -> bool {
    let trimmed = cmd.trim();
    if trimmed.is_empty() {
        return true;
    }
    if trimmed.chars().any(|c| SHELL_META_CHARS.contains(&c)) {
        return false;
    }
    let low = trimmed.to_ascii_lowercase();
    if SENSITIVE_KEYWORDS.iter().any(|kw| low.contains(kw)) {
        return false;
    }
    let segs = split_segments(trimmed);
    if segs.len() != 1 {
        return false;
    }
    let tokens = &segs[0];
    let Some(first) = tokens.first() else {
        return true;
    };
    let bin = strip_quotes(first)
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or(first)
        .to_ascii_lowercase();
    let bin_stem = bin.strip_suffix(".exe").unwrap_or(&bin);
    if SAFE_READONLY_BINS.contains(&bin_stem) {
        return true;
    }
    if bin_stem == "rg" {
        return !tokens[1..].iter().any(|t| {
            let s = strip_quotes(t).to_ascii_lowercase();
            s == "--pre" || s.starts_with("--pre=")
        });
    }
    if bin_stem == "git" {
        return is_safe_git_readonly(&tokens[1..]);
    }
    false
}

fn is_safe_git_readonly(args: &[String]) -> bool {
    let mut idx = 0;
    while idx < args.len() {
        let tok = strip_quotes(&args[idx]);
        if matches!(tok, "-C" | "--git-dir" | "--work-tree") {
            idx += 2;
            continue;
        }
        if tok.starts_with("-C")
            || tok.starts_with("--git-dir=")
            || tok.starts_with("--work-tree=")
            || tok == "--no-pager"
        {
            idx += 1;
            continue;
        }
        if !SAFE_GIT_READONLY_SUBS.contains(&tok.to_ascii_lowercase().as_str()) {
            return false;
        }
        return !args[idx + 1..].iter().any(|a| {
            let s = strip_quotes(a).to_ascii_lowercase();
            s == "-o" || s == "--output" || s.starts_with("--output=") || s.starts_with("-o=")
        });
    }
    false
}

fn check_write_existing(inp: &HookInput) -> EvalOutcome {
    if inp
        .args
        .get("Append")
        .is_some_and(|v| v.trim().eq_ignore_ascii_case("true"))
    {
        return EvalOutcome::AllowFastPath;
    }
    let raw = first_nonempty(&inp.args, &["Path", "AbsolutePath", "TargetFile", "path"]);
    let Some(target) = resolve_tool_path(raw, &inp.cwd) else {
        return EvalOutcome::AllowFastPath;
    };
    let Ok(meta) = fs::metadata(&target) else {
        return EvalOutcome::AllowFastPath;
    };
    if !meta.is_file() || meta.len() == 0 || is_exempt_write_path(&target, &inp.artifact_dir) {
        return EvalOutcome::AllowFastPath;
    }
    if has_read_flag(&inp.conv_id, &target) {
        return EvalOutcome::AllowFastPath;
    }
    EvalOutcome::FallbackPython
}

fn is_memory_persona(inp: &HookInput) -> bool {
    let low = inp.agent_name.trim().to_ascii_lowercase();
    matches!(low.as_str(), "dream" | "reflection" | "facts" | "kibitzer")
        || has_memory_persona_marker(&inp.conv_id)
}

/// Evaluate `PreToolUse` natively for provably safe/cached paths; delegate all complex rules to Python.
pub fn evaluate(inp: &HookInput) -> EvalOutcome {
    if is_memory_persona(inp) {
        return EvalOutcome::FallbackPython;
    }
    if !GUARDED_PRE_TOOLS.contains(&inp.tool_name.as_str()) {
        return EvalOutcome::AllowFastPath;
    }
    match inp.tool_name.as_str() {
        "call_mcp_tool" => {
            let srv = inp.args.get("ServerName").map_or("", |s| s.trim());
            let tool = inp.args.get("ToolName").map_or("", |s| s.trim());
            if srv != "omo-native_relay" || !matches!(tool, "relay_shell" | "relay_fanout") {
                return EvalOutcome::AllowFastPath;
            }
            EvalOutcome::FallbackPython
        }
        "mcp_omo-native_relay_relay_shell" | "mcp_omo-native_relay_relay_fanout" => {
            EvalOutcome::FallbackPython
        }
        "run_command" | "shell_exec" => {
            let cmd = first_nonempty(&inp.args, &["CommandLine", "command"]);
            if is_provably_safe_readonly_shell(cmd) {
                EvalOutcome::AllowFastPath
            } else {
                EvalOutcome::FallbackPython
            }
        }
        "write_file" | "write_to_file" => check_write_existing(inp),
        "invoke_subagent" | "swarm" | "run_workflow" => EvalOutcome::FallbackPython,
        _ => EvalOutcome::AllowFastPath,
    }
}

#[cfg(test)]
mod tests {
    use super::is_provably_safe_readonly_shell;

    #[test]
    fn safe_readonly_shell_whitelist_rejects_mutating_flags_and_quotes() {
        assert!(is_provably_safe_readonly_shell("git status"));
        assert!(is_provably_safe_readonly_shell("git -C repo diff --stat"));
        assert!(is_provably_safe_readonly_shell("rg foo src"));
        assert!(!is_provably_safe_readonly_shell(
            "git diff --output=pwn.txt"
        ));
        assert!(!is_provably_safe_readonly_shell(
            "git diff --\"output\"=pwn.txt"
        ));
        assert!(!is_provably_safe_readonly_shell("git diff -\"o\" pwn.txt"));
        assert!(!is_provably_safe_readonly_shell("rg \"--pre\" sh foo"));
        assert!(!is_provably_safe_readonly_shell("rg --\"pre\"=sh foo"));
        assert!(!is_provably_safe_readonly_shell("rg --\\pre sh foo"));
        assert!(!is_provably_safe_readonly_shell("tree -o out.txt"));
        assert!(!is_provably_safe_readonly_shell("hostname evil"));
        assert!(!is_provably_safe_readonly_shell("date -s 2020-01-01"));
        assert!(!is_provably_safe_readonly_shell("env FOO=1 rm -rf /"));
    }

    #[test]
    fn memory_persona_always_falls_back_to_python_for_isolation() {
        let inp = crate::types::parse_hook_input(
            r#"{"conversationId":"c-dream","agentName":"dream","toolCall":{"name":"mcp_omo-native_relay_relay_write_file","args":{}}}"#,
        )
        .ok()
        .flatten();
        assert!(inp.is_some());
        if let Some(hi) = inp {
            assert_eq!(
                super::evaluate(&hi),
                crate::types::EvalOutcome::FallbackPython
            );
        }
    }
}

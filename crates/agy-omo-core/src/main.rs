//! Multicall native Rust hot-path entrypoint for `agy-omo-plugins`.

mod post_tool;
mod pre_tool;
mod redact;
mod sha256;
mod shell_parse;
mod stale_guard;
mod state;
mod statusline;
mod statusline_fmt;
mod statusline_omo;
mod stop;
mod types;

use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::process::{Command, ExitCode, ExitStatus, Stdio};

use post_tool::PostOutcome;
use stale_guard::GuardStatus;
use types::{ConvId, EvalOutcome, parse_hook_input};

const VERSION: &str = env!("CARGO_PKG_VERSION");

fn read_stdin_all() -> String {
    let mut buf = String::new();
    if let Err(err) = io::stdin().read_to_string(&mut buf) {
        eprintln!("agy-omo-core stdin warning: {err}");
    }
    buf
}

fn write_bytes(stream: &mut impl Write, data: &[u8], label: &str) {
    if let Err(err) = stream.write_all(data).and_then(|()| stream.flush()) {
        eprintln!("agy-omo-core {label} warning: {err}");
    }
}

fn write_stdout(text: &str) {
    let mut out = io::stdout();
    write_bytes(&mut out, text.as_bytes(), "stdout");
}

fn write_stdout_checked(text: &str) -> ExitCode {
    let mut out = io::stdout();
    if let Err(err) = out.write_all(text.as_bytes()).and_then(|()| out.flush()) {
        eprintln!("agy-omo-core stdout error: {err}");
        return ExitCode::from(1);
    }
    ExitCode::SUCCESS
}

fn exit_code_from_status(status: ExitStatus) -> ExitCode {
    let code = status
        .code()
        .and_then(|c| u8::try_from(c).ok())
        .filter(|&c| c != 0)
        .unwrap_or(1);
    ExitCode::from(code)
}

fn python_bin() -> &'static str {
    if cfg!(windows) { "python" } else { "python3" }
}

fn script_sibling(script_name: &str) -> Option<PathBuf> {
    if let Ok(dir) = std::env::var("OMO_NATIVE_SCRIPTS_DIR") {
        let trimmed = dir.trim();
        if !trimmed.is_empty() {
            let cand = PathBuf::from(trimmed).join(script_name);
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    let exe = std::env::current_exe().ok()?;
    let bin_dir = exe.parent()?;
    let plugin_root = bin_dir.parent()?;
    let cand = plugin_root.join("scripts").join(script_name);
    if cand.is_file() {
        return Some(cand);
    }
    let direct = bin_dir.join(script_name);
    if direct.is_file() { Some(direct) } else { None }
}

fn delegate_python(script_name: &str, stdin_text: &str, fallback_out: &str) -> ExitCode {
    let Some(script) = script_sibling(script_name) else {
        eprintln!(
            "agy-omo-core delegate error: sibling script '{}' not found",
            redact::redact_text(script_name)
        );
        write_stdout(fallback_out);
        return ExitCode::from(1);
    };
    let mut cmd = Command::new(python_bin());
    cmd.args(["-X", "utf8", "-I"])
        .arg(&script)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(err) => {
            eprintln!(
                "agy-omo-core delegate spawn error: {}",
                redact::redact_text(&err.to_string())
            );
            write_stdout(fallback_out);
            return ExitCode::from(1);
        }
    };
    if let Some(mut child_in) = child.stdin.take()
        && let Err(err) = child_in.write_all(stdin_text.as_bytes())
    {
        eprintln!("agy-omo-core delegate stdin warning: {err}");
    }
    match child.wait_with_output() {
        Ok(out) => {
            if !out.stderr.is_empty() {
                let clean_err = redact::redact_text(&String::from_utf8_lossy(&out.stderr));
                let mut err_out = io::stderr();
                write_bytes(&mut err_out, clean_err.as_bytes(), "stderr");
            }
            if !out.stdout.is_empty() {
                let mut std_out = io::stdout();
                write_bytes(&mut std_out, &out.stdout, "stdout");
                return if out.status.success() {
                    ExitCode::SUCCESS
                } else {
                    exit_code_from_status(out.status)
                };
            }
            if out.status.success() {
                write_stdout(fallback_out);
                return ExitCode::SUCCESS;
            }
            eprintln!(
                "agy-omo-core delegate failed with status {} and empty stdout",
                out.status
            );
            write_stdout(fallback_out);
            exit_code_from_status(out.status)
        }
        Err(err) => {
            eprintln!(
                "agy-omo-core delegate wait error: {}",
                redact::redact_text(&err.to_string())
            );
            write_stdout(fallback_out);
            ExitCode::from(1)
        }
    }
}

fn cmd_pre_tool() -> ExitCode {
    let raw = read_stdin_all();
    let Ok(Some(inp)) = parse_hook_input(&raw) else {
        write_stdout("{\"decision\":\"allow\"}");
        return ExitCode::SUCCESS;
    };
    match pre_tool::evaluate(&inp) {
        EvalOutcome::AllowFastPath => {
            write_stdout("{\"decision\":\"allow\"}");
            ExitCode::SUCCESS
        }
        EvalOutcome::FallbackPython => {
            delegate_python("hook_pre_tool.py", &raw, "{\"decision\":\"allow\"}")
        }
    }
}

fn cmd_post_tool() -> ExitCode {
    let raw = read_stdin_all();
    let Ok(Some(inp)) = parse_hook_input(&raw) else {
        write_stdout("{}");
        return ExitCode::SUCCESS;
    };
    match post_tool::handle(&inp) {
        Ok(PostOutcome::Handled) => {
            write_stdout("{}");
            ExitCode::SUCCESS
        }
        Ok(PostOutcome::FallbackPython) | Err(_) => {
            delegate_python("hook_post_tool.py", &raw, "{}")
        }
    }
}

fn delegate_python_inherit(script_name: &str, stdin_text: &str, fallback_out: &str) -> ExitCode {
    let Some(script) = script_sibling(script_name) else {
        eprintln!(
            "agy-omo-core delegate error: sibling script '{}' not found",
            redact::redact_text(script_name)
        );
        write_stdout(fallback_out);
        return ExitCode::from(1);
    };
    let mut cmd = Command::new(python_bin());
    cmd.args(["-X", "utf8", "-I"])
        .arg(&script)
        .stdin(Stdio::piped())
        .stdout(Stdio::inherit())
        .stderr(Stdio::piped());
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(err) => {
            eprintln!(
                "agy-omo-core delegate spawn error: {}",
                redact::redact_text(&err.to_string())
            );
            write_stdout(fallback_out);
            return ExitCode::from(1);
        }
    };
    let mut stdin_err = false;
    if let Some(mut child_in) = child.stdin.take()
        && let Err(err) = child_in.write_all(stdin_text.as_bytes())
    {
        stdin_err = true;
        eprintln!("agy-omo-core delegate stdin warning: {err}");
    }
    match child.wait_with_output() {
        Ok(out) => {
            if !out.stderr.is_empty() {
                let clean_err = redact::redact_text(&String::from_utf8_lossy(&out.stderr));
                let mut err_out = io::stderr();
                write_bytes(&mut err_out, clean_err.as_bytes(), "stderr");
            }
            if out.status.success() && !stdin_err {
                ExitCode::SUCCESS
            } else {
                exit_code_from_status(out.status)
            }
        }
        Err(err) => {
            eprintln!(
                "agy-omo-core delegate wait error: {}",
                redact::redact_text(&err.to_string())
            );
            write_stdout(fallback_out);
            ExitCode::from(1)
        }
    }
}

fn cmd_stop() -> ExitCode {
    let raw = read_stdin_all();
    match stop::parse_stop_input(&raw) {
        Ok(None) => write_stdout_checked("{}\n"),
        Ok(Some(inp)) => match stop::evaluate(&inp) {
            EvalOutcome::AllowFastPath => write_stdout_checked("{}\n"),
            EvalOutcome::FallbackPython => delegate_python_inherit("hook_stop.py", &raw, "{}\n"),
        },
        Err(_) => delegate_python_inherit("hook_stop.py", &raw, "{}\n"),
    }
}

fn cmd_stale_check(conv_arg: Option<&str>) -> ExitCode {
    let cid = ConvId::new(conv_arg.unwrap_or("default"));
    match stale_guard::check_guard_state(&cid) {
        GuardStatus::Clear => write_stdout("{\"active\":false}\n"),
        GuardStatus::Active { reason } => {
            let body = serde_json::json!({"active": true, "reason": reason}).to_string();
            write_stdout(&format!("{body}\n"));
        }
    }
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let a0 = args.first().map_or("", String::as_str);
    let a1 = args.get(1).map_or("", String::as_str);
    match (a0, a1) {
        ("--version" | "version", _) => {
            write_stdout(&format!("agy-omo-core {VERSION}\n"));
            ExitCode::SUCCESS
        }
        ("hook", "pre-tool") => cmd_pre_tool(),
        ("hook", "post-tool") => cmd_post_tool(),
        ("hook", "stop") => cmd_stop(),
        ("hook", "stale-check") => cmd_stale_check(args.get(2).map(String::as_str)),
        ("redact", _) => {
            let clean = redact::redact_text(&read_stdin_all());
            write_stdout(&clean);
            ExitCode::SUCCESS
        }
        ("statusline", _) => statusline::run(),
        _ => {
            eprintln!(
                "usage: agy-omo-core <version|hook pre-tool|hook post-tool|hook stop|hook stale-check [cid]|redact|statusline>"
            );
            ExitCode::from(2)
        }
    }
}

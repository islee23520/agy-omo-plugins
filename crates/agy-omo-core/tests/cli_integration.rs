#![expect(
    clippy::expect_used,
    reason = "integration tests assert binary invariants"
)]

use serde_json::{Value, json};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Output, Stdio};

fn cleanup_dir(path: &Path) {
    if path.exists() {
        std::fs::remove_dir_all(path).expect("cleanup temp dir");
    }
}

fn scripts_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("..")
        .join("plugins")
        .join("omo-native")
        .join("scripts")
}

fn run_bin_raw(
    args: &[&str],
    stdin_data: &str,
    surface_dir: &Path,
    tmp_override: Option<&Path>,
    scripts_override: Option<&Path>,
) -> Output {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_agy-omo-core"));
    cmd.args(args)
        .env("OMO_SURFACE_BASE", surface_dir)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(td) = tmp_override {
        cmd.env("TMPDIR", td).env("TEMP", td).env("TMP", td);
    }
    if let Some(sd) = scripts_override {
        cmd.env("OMO_NATIVE_SCRIPTS_DIR", sd);
    }
    let mut child = cmd.spawn().expect("spawn agy-omo-core");
    if let Some(mut sin) = child.stdin.take() {
        sin.write_all(stdin_data.as_bytes()).expect("write stdin");
    }
    child.wait_with_output().expect("wait output")
}

fn run_bin(
    args: &[&str],
    stdin_data: &str,
    surface_dir: &Path,
    tmp_override: Option<&Path>,
    scripts_override: Option<&Path>,
) -> String {
    let out = run_bin_raw(
        args,
        stdin_data,
        surface_dir,
        tmp_override,
        scripts_override,
    );
    assert!(
        out.status.success(),
        "stderr: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).expect("utf8 stdout")
}

#[test]
fn pre_tool_fast_path_and_python_delegation_enforce_all_guards() {
    let tmp = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join(format!("agy-core-it-{}", std::process::id()));
    cleanup_dir(&tmp);
    let surf = tmp.join("surface");
    std::fs::create_dir_all(&surf).expect("mkdir");
    let sd = scripts_dir();
    let sd_opt = sd.is_dir().then_some(sd.as_path());

    let safe_payload = json!({
        "conversationId": "it-conv-1",
        "cwd": tmp.to_string_lossy(),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "git status"}}
    })
    .to_string();
    let safe_v: Value = serde_json::from_str(&run_bin(
        &["hook", "pre-tool"],
        &safe_payload,
        &surf,
        None,
        sd_opt,
    ))
    .expect("valid json");
    assert_eq!(safe_v["decision"], "allow");

    if let Some(scripts) = sd_opt {
        let delegated_cases = [
            ("rm -rf /", "deny"),
            ("git push --force origin main", "deny"),
            ("git push --force origin feat-x", "force_ask"),
            ("git reset --hard HEAD~1", "force_ask"),
            ("python3 extract_cookies.py", "deny"),
            (
                "git commit -m 'msg\n\nCo-Authored-By: Bot <bot@example.com>'",
                "deny",
            ),
        ];
        for (cmd, expected) in delegated_cases {
            let payload = json!({
                "conversationId": "it-conv-1",
                "cwd": tmp.to_string_lossy(),
                "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}
            })
            .to_string();
            let raw = run_bin(&["hook", "pre-tool"], &payload, &surf, None, Some(scripts));
            let parsed: Value = serde_json::from_str(&raw).expect("valid json");
            assert_eq!(parsed["decision"], expected, "cmd={cmd} raw={raw}");
        }
    }
    cleanup_dir(&tmp);
}

#[test]
fn write_existing_file_denied_before_read_and_allowed_after_post_tool_read() {
    let tmp = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join(format!("agy-core-rw-{}", std::process::id()));
    cleanup_dir(&tmp);
    let surf = tmp.join("surface");
    let work = tmp.join("workspace");
    let isolated_tmp = tmp.join("isolated-tmp");
    std::fs::create_dir_all(&surf).expect("mkdir surf");
    std::fs::create_dir_all(&work).expect("mkdir work");
    std::fs::create_dir_all(&isolated_tmp).expect("mkdir tmp");
    let target = work.join("app.rs");
    std::fs::write(&target, "fn main() {}\n").expect("write target");

    let write_payload = json!({
        "conversationId": "it-rw-1",
        "cwd": work.to_string_lossy(),
        "toolCall": {"name": "write_file", "args": {"Path": target.to_string_lossy()}}
    })
    .to_string();
    let sd = scripts_dir();
    let sd_opt = sd.is_dir().then_some(sd.as_path());
    if let Some(scripts) = sd_opt {
        let v1: Value = serde_json::from_str(&run_bin(
            &["hook", "pre-tool"],
            &write_payload,
            &surf,
            Some(&isolated_tmp),
            Some(scripts),
        ))
        .expect("json");
        assert_eq!(v1["decision"], "deny");
    }

    let read_payload = json!({
        "conversationId": "it-rw-1",
        "cwd": work.to_string_lossy(),
        "stepIdx": 5,
        "toolCall": {"name": "read_file", "args": {"Path": target.to_string_lossy()}}
    })
    .to_string();
    let post_out = run_bin(
        &["hook", "post-tool"],
        &read_payload,
        &surf,
        Some(&isolated_tmp),
        sd_opt,
    );
    assert_eq!(post_out, "{}");

    let v2: Value = serde_json::from_str(&run_bin(
        &["hook", "pre-tool"],
        &write_payload,
        &surf,
        Some(&isolated_tmp),
        None,
    ))
    .expect("json");
    assert_eq!(v2["decision"], "allow");
    cleanup_dir(&tmp);
}

#[test]
fn redact_utf8_and_delegate_error_single_json_contract() {
    let tmp = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join(format!("agy-core-red-{}", std::process::id()));
    cleanup_dir(&tmp);
    let surf = tmp.join("surface");
    let bad_scripts = tmp.join("bad-scripts");
    std::fs::create_dir_all(&surf).expect("mkdir surf");
    std::fs::create_dir_all(&bad_scripts).expect("mkdir scripts");
    let ver = run_bin(&["--version"], "", &surf, None, None);
    assert_eq!(ver.trim(), "agy-omo-core 4.6.0");
    let red = run_bin(
        &["redact"],
        "안녕하세요 Bearer   secret_token_999 token=ghp_1234567890abcdef1234",
        &surf,
        None,
        None,
    );
    assert!(red.contains("안녕하세요 Bearer [REDACTED]"));
    assert!(!red.contains("secret_token_999"));
    assert!(!red.contains("ghp_123456"));

    std::fs::write(
        bad_scripts.join("hook_pre_tool.py"),
        "import sys; print('{\"decision\":\"deny\",\"reason\":\"boom\"}'); sys.exit(2)\n",
    )
    .expect("write mock script");
    let payload = json!({
        "conversationId": "it-err-1",
        "cwd": tmp.to_string_lossy(),
        "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "explore"}}
    })
    .to_string();
    let out = run_bin_raw(
        &["hook", "pre-tool"],
        &payload,
        &surf,
        None,
        Some(&bad_scripts),
    );
    assert_eq!(out.status.code(), Some(2));
    let stdout = String::from_utf8(out.stdout).expect("utf8");
    let parsed: Value = serde_json::from_str(stdout.trim()).expect("exactly one json object");
    assert_eq!(parsed["decision"], "deny");

    std::fs::write(
        bad_scripts.join("hook_pre_tool.py"),
        "import sys; sys.stderr.write('leak Bearer abc~secret_999\\n'); sys.exit(7)\n",
    )
    .expect("write mock empty-stdout script");
    let out2 = run_bin_raw(
        &["hook", "pre-tool"],
        &payload,
        &surf,
        None,
        Some(&bad_scripts),
    );
    assert_eq!(out2.status.code(), Some(7));
    let stderr2 = String::from_utf8(out2.stderr).expect("utf8");
    assert!(!stderr2.contains("abc~secret_999"));
    assert!(stderr2.contains("Bearer [REDACTED]"));
    cleanup_dir(&tmp);
}

#[test]
fn hook_stop_fast_path_and_delegation_parity() {
    let tmp = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join(format!("agy-core-stop-{}", std::process::id()));
    cleanup_dir(&tmp);
    let surf = tmp.join("surface");
    let mock_scripts = tmp.join("scripts");
    std::fs::create_dir_all(&surf).expect("mkdir surf");
    std::fs::create_dir_all(&mock_scripts).expect("mkdir scripts");
    std::fs::write(
        mock_scripts.join("hook_stop.py"),
        "import sys; sys.stdin.read(); print('{\"decision\":\"continue\",\"reason\":\"delegated\"}')\n",
    )
    .expect("write mock hook_stop.py");

    let clean_tmp =
        std::env::temp_dir().join(format!("agy-core-stop-clean-{}", std::process::id()));
    let omo_parent = std::env::temp_dir().join(format!("agy-core-stop-omo-{}", std::process::id()));
    let omo_child = omo_parent.join("nested").join("pkg");
    cleanup_dir(&clean_tmp);
    cleanup_dir(&omo_parent);
    std::fs::create_dir_all(&clean_tmp).expect("mkdir clean_tmp");
    std::fs::create_dir_all(omo_parent.join(".omo")).expect("mkdir explicit .omo");
    std::fs::create_dir_all(&omo_child).expect("mkdir omo_child");

    // 1. Provably side-effect-free payloads short-circuit in Rust without calling mock hook_stop.py
    for fast_payload in [
        json!({"conversationId": ""}),
        json!({"conversationId": "s1", "terminationReason": "NO_TOOL_CALL", "fullyIdle": false}),
        json!({"conversationId": "s1", "terminationReason": "NO_TOOL_CALL", "willRetry": true}),
        json!({"conversationId": "s1", "terminationReason": "NO_TOOL_CALL", "executionNum": 15}),
        json!({"conversationId": "s1", "terminationReason": "NO_TOOL_CALL", "cwd": clean_tmp.to_string_lossy()}),
    ] {
        let out = run_bin(
            &["hook", "stop"],
            &fast_payload.to_string(),
            &surf,
            None,
            Some(&mock_scripts),
        );
        assert_eq!(
            out.trim(),
            "{}",
            "expected Rust fast-path for {fast_payload}"
        );
    }

    // 2. Interrupt-with-retry, numeric conversationId, hasPendingQuestion, prose, explicit ancestor .omo/,
    //    and deeply nested JSON (>128 depth) MUST delegate to Python.
    let deep_payload = format!(
        "{{\"conversationId\":\"s2\",\"terminationReason\":\"NO_TOOL_CALL\",\"finalModelOutput\":\"All tests passed.\",\"extra\":{}0{}}}",
        "[".repeat(132),
        "]".repeat(132)
    );
    for deleg_raw in [
        json!({"conversationId": "s2", "terminationReason": "ERROR", "willRetry": true}).to_string(),
        json!({"conversationId": 7, "terminationReason": "ERROR"}).to_string(),
        json!({"conversationId": "s2", "terminationReason": "NO_TOOL_CALL", "aborted": true, "fullyIdle": false}).to_string(),
        json!({"conversationId": "s2", "terminationReason": "NO_TOOL_CALL", "hasPendingQuestion": true}).to_string(),
        json!({"conversationId": "s2", "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "All tests passed."}).to_string(),
        json!({"conversationId": "s2", "terminationReason": "NO_TOOL_CALL", "cwd": omo_child.to_string_lossy()}).to_string(),
        deep_payload,
    ] {
        let out = run_bin(
            &["hook", "stop"],
            &deleg_raw,
            &surf,
            None,
            Some(&mock_scripts),
        );
        let parsed: Value = serde_json::from_str(out.trim()).expect("delegated json");
        assert_eq!(
            parsed["decision"], "continue",
            "expected delegation for {deleg_raw}"
        );
    }

    // 3. Relative cwd "." inside a directory with an explicit ancestor .omo/ MUST delegate to Python.
    let mut rel_cmd = Command::new(env!("CARGO_BIN_EXE_agy-omo-core"));
    rel_cmd
        .args(["hook", "stop"])
        .current_dir(&omo_child)
        .env("OMO_SURFACE_BASE", &surf)
        .env("OMO_NATIVE_SCRIPTS_DIR", &mock_scripts)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut rel_child = rel_cmd.spawn().expect("spawn relative stop");
    if let Some(mut stdin) = rel_child.stdin.take() {
        stdin
            .write_all(br#"{"conversationId":"s3","terminationReason":"NO_TOOL_CALL","cwd":"."}"#)
            .expect("write rel payload");
    }
    let rel_out = rel_child.wait_with_output().expect("wait rel stop");
    assert!(rel_out.status.success());
    let rel_parsed: Value =
        serde_json::from_str(String::from_utf8_lossy(&rel_out.stdout).trim()).expect("rel json");
    assert_eq!(rel_parsed["decision"], "continue");

    cleanup_dir(&clean_tmp);
    cleanup_dir(&omo_parent);
    cleanup_dir(&tmp);
}

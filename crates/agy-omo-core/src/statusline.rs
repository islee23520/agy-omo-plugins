//! Zero-Python native Rust statusline renderer (`agy-omo-core statusline`).

use crate::state::{atomic_write_bytes, now_unix_secs_f64};
use crate::statusline_fmt::{
    CYAN, DIM, DOT_SEP, GREEN, MAGENTA, PIPE_SEP, RED, RESET, YELLOW, bar_width_for, cache_path,
    disabled_harnesses, fmt_dur, fmt_tok, fmt_usd, jround, no_color, pack_sections, pct_rem_color,
    pct_used_color, prefs_path, read_json_file, render_bar, render_fine_bar, settings_path,
    snapshot_path, spawn_probe_detached, strip_ansi, vis_trunc,
};
use crate::statusline_omo::{
    format_gui_bridge_chip, format_plugin_update_chip, load_omo_summary, read_git_branch,
    render_omo_extra,
};
use serde_json::{Map, Value};
use std::collections::HashSet;
use std::fs;
use std::io::{self, Read, Write};
use std::process::ExitCode;
use std::time::UNIX_EPOCH;

const SPINNERS: [&str; 4] = ["⠋", "⠸", "⠴", "⠇"];

#[allow(clippy::struct_excessive_bools)]
struct Prefs {
    quota_mode: String,
    quota_window: String,
    bar_width: usize,
    pipeline_style: String,
    anim_style: String,
    show_gemini: bool,
    show_3p: bool,
    show_codex: bool,
    show_claude: bool,
    show_other_agents: bool,
    show_agents: bool,
    show_copilot: bool,
    show_gemini_cli: bool,
    show_cursor: bool,
    show_opencode: bool,
    show_amp: bool,
    show_cost: bool,
    show_reset: bool,
    show_ctx: bool,
    show_tok: bool,
    show_omo: bool,
    show_mem: bool,
    show_account: bool,
    show_state: bool,
    show_vcs: bool,
    show_meta: bool,
    show_topology: bool,
    dedupe_native: bool,
    show_gui: bool,
}

impl Default for Prefs {
    fn default() -> Self {
        Self {
            quota_mode: "bars".to_owned(),
            quota_window: "weekly".to_owned(),
            bar_width: 0,
            pipeline_style: "flow".to_owned(),
            anim_style: "smooth".to_owned(),
            show_gemini: true,
            show_3p: true,
            show_codex: true,
            show_claude: true,
            show_other_agents: true,
            show_agents: true,
            show_copilot: true,
            show_gemini_cli: true,
            show_cursor: true,
            show_opencode: true,
            show_amp: true,
            show_cost: true,
            show_reset: true,
            show_ctx: false,
            show_tok: false,
            show_omo: true,
            show_mem: true,
            show_account: true,
            show_state: true,
            show_vcs: false,
            show_meta: false,
            show_topology: true,
            dedupe_native: true,
            show_gui: true,
        }
    }
}

fn load_prefs() -> Prefs {
    let mut p = Prefs::default();
    let Some(Value::Object(obj)) = read_json_file(&prefs_path()) else {
        return p;
    };
    let str_opt = |k: &str| {
        obj.get(k)
            .and_then(Value::as_str)
            .map(|s| s.trim().to_ascii_lowercase())
    };
    if let Some(m) = str_opt("quota_mode")
        && matches!(m.as_str(), "bars" | "compact" | "detail" | "off")
    {
        p.quota_mode = m;
    }
    if let Some(w) = str_opt("quota_window")
        && matches!(w.as_str(), "weekly" | "all" | "5h")
    {
        p.quota_window = w;
    }
    if let Some(ps) = str_opt("pipeline_style")
        && matches!(ps.as_str(), "flow" | "graph" | "compact" | "tree" | "off")
    {
        p.pipeline_style = ps;
    }
    if let Some(a) = str_opt("anim_style")
        && matches!(a.as_str(), "smooth" | "minimal" | "off")
    {
        p.anim_style = a;
    }
    if let Some(bw) = obj.get("bar_width").and_then(Value::as_u64) {
        #[allow(clippy::cast_possible_truncation)]
        {
            p.bar_width = (bw as usize).min(12);
        }
    }
    let bool_or = |k: &str, cur: bool| obj.get(k).and_then(Value::as_bool).unwrap_or(cur);
    p.show_gemini = bool_or("show_gemini", p.show_gemini);
    p.show_3p = bool_or("show_3p", p.show_3p);
    p.show_codex = bool_or("show_codex", p.show_codex);
    p.show_claude = bool_or("show_claude", p.show_claude);
    p.show_other_agents = bool_or("show_other_agents", p.show_other_agents);
    p.show_agents = bool_or("show_agents", p.show_agents);
    p.show_copilot = bool_or("show_copilot", p.show_copilot);
    p.show_gemini_cli = bool_or("show_gemini_cli", p.show_gemini_cli);
    p.show_cursor = bool_or("show_cursor", p.show_cursor);
    p.show_opencode = bool_or("show_opencode", p.show_opencode);
    p.show_amp = bool_or("show_amp", p.show_amp);
    p.show_cost = bool_or("show_cost", p.show_cost);
    p.show_reset = bool_or("show_reset", p.show_reset);
    p.show_ctx = bool_or("show_ctx", p.show_ctx);
    p.show_tok = bool_or("show_tok", p.show_tok);
    p.show_omo = bool_or("show_omo", p.show_omo);
    p.show_mem = bool_or("show_mem", p.show_mem);
    p.show_account = bool_or("show_account", p.show_account);
    p.show_state = bool_or("show_state", p.show_state);
    p.show_vcs = bool_or("show_vcs", p.show_vcs);
    p.show_meta = bool_or("show_meta", p.show_meta);
    p.show_topology = bool_or("show_topology", p.show_topology);
    p.dedupe_native = bool_or("dedupe_native", p.dedupe_native);
    p.show_gui = bool_or("show_gui", p.show_gui);
    p
}

#[allow(clippy::struct_excessive_bools)]
#[derive(Default)]
struct DedupePlan {
    active_family: &'static str,
    suppress_ctx: bool,
    suppress_gemini_quota: bool,
    suppress_3p_quota: bool,
    suppress_agy_active_reset: bool,
    suppress_native_meta: bool,
    suppress_native_tasks: bool,
}

fn classify_explicit_bucket(raw: &str) -> Option<&'static str> {
    let qb = raw.trim().to_ascii_lowercase();
    if qb.is_empty() {
        return None;
    }
    if qb.starts_with("3p")
        || ["claude", "anthropic", "third_party", "third-party"]
            .iter()
            .any(|t| qb.contains(t))
    {
        return Some("3p");
    }
    if ["gemini", "g7d", "g5h", "antigravity", "google"]
        .iter()
        .any(|p| qb.starts_with(p))
        || qb.contains("gemini")
        || qb.contains("antigravity")
    {
        return Some("gemini");
    }
    if ["codex", "openai", "gpt"].iter().any(|t| qb.contains(t)) {
        return Some("codex");
    }
    None
}

fn classify_model_text(raw: &str) -> Option<&'static str> {
    let txt = raw.trim().to_ascii_lowercase();
    if txt.is_empty() {
        return None;
    }
    if ["gemini", "orchestrator", "antigravity"]
        .iter()
        .any(|t| txt.contains(t))
    {
        return Some("gemini");
    }
    if [
        "claude",
        "opus",
        "sonnet",
        "haiku",
        "anthropic",
        "3p",
        "third_party",
        "third-party",
    ]
    .iter()
    .any(|t| txt.contains(t))
    {
        return Some("3p");
    }
    if ["codex", "openai", "gpt"].iter().any(|t| txt.contains(t)) {
        return Some("codex");
    }
    None
}

pub(crate) fn resolve_model_quota_bucket(model: Option<&Value>) -> &'static str {
    match model {
        Some(Value::Object(map)) => map
            .get("quota_bucket")
            .and_then(Value::as_str)
            .and_then(classify_explicit_bucket)
            .or_else(|| {
                map.get("id")
                    .and_then(Value::as_str)
                    .and_then(classify_model_text)
            })
            .or_else(|| {
                map.get("display_name")
                    .and_then(Value::as_str)
                    .and_then(classify_model_text)
            })
            .unwrap_or("gemini"),
        Some(Value::String(s)) => classify_model_text(s).unwrap_or("gemini"),
        _ => "gemini",
    }
}

fn compute_dedupe(data: &Value, prefs: &Prefs) -> DedupePlan {
    let fam = resolve_model_quota_bucket(data.get("model"));
    let mut plan = DedupePlan {
        active_family: fam,
        ..DedupePlan::default()
    };
    if !prefs.dedupe_native {
        return plan;
    }
    let Some(Value::Object(cfg)) = read_json_file(&settings_path()) else {
        return plan;
    };
    let stack = cfg
        .get("statusLine")
        .and_then(|s| s.get("stack_with_default"))
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let hide_active = cfg
        .get("hideActiveItems")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    let mut inds: HashSet<String> = HashSet::new();
    if let Some(arr) = cfg.get("usageIndicators").and_then(Value::as_array) {
        for v in arr {
            if let Some(s) = v.as_str() {
                inds.insert(s.trim().to_ascii_lowercase());
            }
        }
    }
    plan.suppress_ctx = inds.contains("context");
    plan.suppress_gemini_quota = stack && inds.contains("quota") && fam == "gemini";
    plan.suppress_3p_quota = stack && inds.contains("quota") && fam == "3p";
    plan.suppress_agy_active_reset =
        stack && inds.contains("reset") && matches!(fam, "gemini" | "3p");
    plan.suppress_native_meta = stack;
    plan.suppress_native_tasks = !hide_active;
    plan
}

fn maybe_save_snapshot(data: &Value, now: f64) {
    let target = snapshot_path();
    let interval = if cfg!(windows) { 30.0 } else { 15.0 };
    if let Ok(meta) = fs::metadata(&target)
        && let Ok(mt) = meta.modified()
        && let Ok(dur) = mt.duration_since(UNIX_EPOCH)
        && (now - dur.as_secs_f64()) < interval
    {
        return;
    }
    let Some(obj) = data.as_object() else {
        return;
    };
    let mut snap = obj.clone();
    snap.insert("ts".to_owned(), Value::from(now));
    if let Some(cid) = data
        .get("conversation_id")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        && let Some(summary) = load_omo_summary(cid, now)
    {
        snap.insert("omo_summary".to_owned(), summary);
    }
    if let Ok(bytes) = serde_json::to_vec_pretty(&Value::Object(snap)) {
        let _ok = atomic_write_bytes(&target, &bytes).is_ok();
    }
}

fn maybe_persist_agy_quota(qobj: &Map<String, Value>, now: f64) {
    if std::env::var("PYTEST_CURRENT_TEST").is_ok_and(|v| !v.trim().is_empty()) {
        return;
    }
    let target = cache_path("OMO_AGY_USAGE_CACHE_PATH", "agy-usage.json");
    if let Some(cur) = read_json_file(&target)
        && let Some(ts) = cur.get("ts").and_then(Value::as_f64)
        && (now - ts) < 60.0
    {
        return;
    }
    let body = serde_json::json!({
        "ts": now,
        "source": "agy-statusline-payload",
        "quota": Value::Object(qobj.clone()),
    });
    if let Ok(bytes) = serde_json::to_vec_pretty(&body) {
        let _ok = atomic_write_bytes(&target, &bytes).is_ok();
    }
}

fn render_state_chips(data: &Value, prefs: &Prefs, dedupe: &DedupePlan, now: f64) -> Vec<String> {
    let mut chips = Vec::new();
    if prefs.show_state {
        if let Some(st) = data.get("agent_state").and_then(Value::as_str) {
            let low = st.trim().to_ascii_lowercase();
            #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
            let idx = ((now * 4.0) as usize) % SPINNERS.len();
            let glyph = if prefs.anim_style == "off" {
                "▶"
            } else {
                SPINNERS[idx]
            };
            match low.as_str() {
                "idle" | "ready" => chips.push(format!("{GREEN}● READY{RESET}")),
                "reviewing" => chips.push(format!("{CYAN}◎ REVIEW{RESET}")),
                "error" => chips.push(format!("{RED}✗ ERROR{RESET}")),
                "working" | "running" | "thinking" => {
                    chips.push(format!("{CYAN}{glyph} WORKING{RESET}"));
                }
                "tool_use" => chips.push(format!("{MAGENTA}{glyph} TOOL{RESET}")),
                "initializing" => chips.push(format!("{YELLOW}{glyph} INIT{RESET}")),
                "authenticating" => chips.push(format!("{YELLOW}{glyph} AUTH{RESET}")),
                "waiting" | "waiting_for_input" => {
                    chips.push(format!("{CYAN}● WAITING{RESET}"));
                }
                _ if !low.is_empty() => {
                    chips.push(format!("{CYAN}{}{RESET}", low.to_ascii_uppercase()));
                }
                _ => {}
            }
        }
        if data
            .get("tool_confirmation_pending")
            .and_then(Value::as_bool)
            == Some(true)
        {
            chips.push(format!("{RED}⚠ CONFIRM{RESET}"));
        }
        if let Some(q) = data.get("pending_input_count").and_then(Value::as_u64)
            && q > 0
        {
            chips.push(format!("{YELLOW}queued:{q}{RESET}"));
        }
    }
    if prefs.show_meta && !dedupe.suppress_native_meta {
        if let Some(cm) = data.get("cycle_mode").and_then(Value::as_str)
            && !cm.trim().is_empty()
            && cm.trim() != "normal"
        {
            chips.push(format!("{CYAN}mode:{}{RESET}", cm.trim()));
        }
        if let Some(vm) = data
            .get("vim")
            .and_then(|v| v.get("mode"))
            .and_then(Value::as_str)
            && !vm.trim().is_empty()
        {
            chips.push(format!("{DIM}VIM:{}{RESET}", vm.trim()));
        }
        if data
            .get("sandbox")
            .and_then(|s| s.get("enabled"))
            .and_then(Value::as_bool)
            == Some(true)
        {
            chips.push(format!("{GREEN}sandbox:ON{RESET}"));
        }
        if data.get("exceeds_200k_tokens").and_then(Value::as_bool) == Some(true) {
            chips.push(format!("{YELLOW}>200k{RESET}"));
        }
        if let Some(ac) = data.get("artifact_count").and_then(Value::as_u64)
            && ac > 0
        {
            chips.push(format!("{DIM}art:{ac}{RESET}"));
        }
    }
    if prefs.show_vcs
        && let Some(vcs) = data.get("vcs").and_then(Value::as_object)
    {
        let cwd = data.get("cwd").and_then(Value::as_str).unwrap_or("");
        let br = read_git_branch(cwd)
            .or_else(|| vcs.get("branch").and_then(Value::as_str).map(str::to_owned));
        if let Some(b) = br
            && !b.is_empty()
        {
            let dirty = if vcs.get("dirty").and_then(Value::as_bool) == Some(true) {
                "*"
            } else {
                ""
            };
            chips.push(format!("{CYAN}⎇ {}{dirty}{RESET}", vis_trunc(&b, 24)));
        }
    }
    chips
}

fn render_account_chip(
    avail: usize,
    now: f64,
    show_account: bool,
    spawned: &mut bool,
) -> Option<String> {
    if !show_account {
        return None;
    }
    let p = cache_path("OMO_AGY_ACCOUNT_CACHE_PATH", "agy-account.json");
    let doc = read_json_file(&p);
    let ts = doc
        .as_ref()
        .and_then(|d| d.get("ts").and_then(Value::as_f64))
        .unwrap_or(0.0);
    if (doc.is_none() || (now - ts) > 300.0) && !*spawned {
        *spawned = spawn_probe_detached("--agy-account", "agy-account.lock", 120.0, now);
    }
    let doc = doc?;
    if doc.get("signed_in").and_then(Value::as_bool) != Some(true) {
        return None;
    }
    let acct = doc.get("account").and_then(Value::as_str)?.trim();
    if acct.is_empty() {
        return None;
    }
    let max_len = if avail < 75 { 18 } else { 32 };
    Some(format!(
        "{DIM}agy{RESET} {CYAN}{}{RESET}",
        vis_trunc(acct, max_len)
    ))
}

fn bucket_label(k: &str) -> &str {
    match k {
        "gemini-5h" => "G5h",
        "gemini-weekly" => "G7d",
        "3p-5h" => "3P5h",
        "3p-weekly" => "3P7d",
        _ => k,
    }
}

#[allow(clippy::too_many_lines)]
fn render_agy_quotas(
    data: &Value,
    prefs: &Prefs,
    dedupe: &DedupePlan,
    bw: usize,
    now: f64,
    spawned: &mut bool,
) -> Vec<String> {
    if prefs.quota_mode == "off" {
        return Vec::new();
    }
    let qmap: Map<String, Value> = if let Some(q) = data.get("quota").and_then(Value::as_object)
        && !q.is_empty()
    {
        maybe_persist_agy_quota(q, now);
        q.clone()
    } else {
        let p = cache_path("OMO_AGY_USAGE_CACHE_PATH", "agy-usage.json");
        let doc = read_json_file(&p);
        let ts = doc
            .as_ref()
            .and_then(|d| d.get("ts").and_then(Value::as_f64))
            .unwrap_or(0.0);
        if (doc.is_none() || (now - ts) > 300.0) && !*spawned {
            *spawned = spawn_probe_detached("--agy", "agy-usage.lock", 120.0, now);
        }
        doc.and_then(|d| d.get("quota").and_then(Value::as_object).cloned())
            .unwrap_or_default()
    };
    let has_gemini = qmap.keys().any(|k| k.starts_with("gemini-"));
    let q_pfx = if dedupe.suppress_gemini_quota {
        "gemini-"
    } else if dedupe.suppress_3p_quota {
        "3p-"
    } else {
        ""
    };
    let rst_pfx = if dedupe.suppress_agy_active_reset {
        match dedupe.active_family {
            "3p" => "3p-",
            "gemini" => "gemini-",
            _ => "",
        }
    } else {
        ""
    };
    let base_keys = if dedupe.active_family == "3p" {
        ["3p-5h", "3p-weekly", "gemini-5h", "gemini-weekly"]
    } else {
        ["gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"]
    };
    let mut keys: Vec<String> = base_keys.iter().map(|s| (*s).to_owned()).collect();
    let mut extra: Vec<String> = qmap.keys().filter(|k| !keys.contains(k)).cloned().collect();
    extra.sort();
    keys.extend(extra);

    let mut out = Vec::new();
    for k in keys {
        if (k.starts_with("gemini-") && !prefs.show_gemini)
            || (k.starts_with("3p-") && !prefs.show_3p)
        {
            continue;
        }
        if (prefs.quota_window == "weekly" && k.ends_with("-5h"))
            || (prefs.quota_window == "5h" && k.ends_with("-weekly"))
        {
            continue;
        }
        let Some(b) = qmap.get(&k).and_then(Value::as_object) else {
            continue;
        };
        if b.get("disabled").and_then(Value::as_bool) == Some(true) {
            continue;
        }
        if let Some(rem_frac) = b.get("remaining_fraction").and_then(Value::as_f64) {
            let reset_time = b.get("reset_time").and_then(Value::as_str).unwrap_or("");
            if k.starts_with("3p-")
                && has_gemini
                && rem_frac >= 0.999
                && (reset_time.is_empty() || reset_time.starts_with("1970"))
            {
                continue;
            }
            let ris = b.get("reset_in_seconds").and_then(Value::as_f64);
            let sup_q = !q_pfx.is_empty() && k.starts_with(q_pfx);
            let allow_rst = prefs.show_reset && (rst_pfx.is_empty() || !k.starts_with(rst_pfx));
            let has_rst =
                allow_rst && ris.is_some_and(|s| s > 0.0) && !reset_time.starts_with("1970");
            if sup_q {
                if has_rst && let Some(s) = ris {
                    out.push(format!("{} {DIM}↻{}{RESET}", bucket_label(&k), fmt_dur(s)));
                }
                continue;
            }
            let rem_pct = jround(rem_frac * 100.0);
            let bar = if bw > 0 {
                format!(" {}", render_bar(rem_pct, bw))
            } else {
                String::new()
            };
            let rst = if has_rst && let Some(s) = ris {
                format!(" {DIM}{}{RESET}", fmt_dur(s))
            } else {
                String::new()
            };
            out.push(format!(
                "{} {}{rem_pct}%{RESET}{bar}{rst}",
                bucket_label(&k),
                pct_rem_color(rem_pct)
            ));
        }
    }
    out
}

fn fmt_rate_win(
    label: &str,
    used: f64,
    resets_at: Option<f64>,
    now: f64,
    bw: usize,
    show_reset: bool,
) -> String {
    if let Some(rs) = resets_at
        && (!rs.is_finite() || rs <= now)
    {
        let bar = if bw > 0 {
            format!(" {}", render_bar(100, bw))
        } else {
            String::new()
        };
        return format!("{label} {GREEN}100%{RESET}{bar}");
    }
    let rem = if used.is_finite() {
        jround(100.0 - used).clamp(0, 100)
    } else {
        0
    };
    let bar = if bw > 0 {
        format!(" {}", render_bar(rem, bw))
    } else {
        String::new()
    };
    let rst = if show_reset
        && let Some(rs) = resets_at
        && rs > now
    {
        format!(" {DIM}{}{RESET}", fmt_dur(rs - now))
    } else {
        String::new()
    };
    format!("{label} {}{rem}%{RESET}{bar}{rst}", pct_rem_color(rem))
}

fn format_other_window_val(win_lbl: &str, tok: f64, sess: u64) -> Option<String> {
    if tok > 0.0 {
        Some(format!("{win_lbl} {GREEN}{}{RESET}", fmt_tok(tok)))
    } else if sess > 0 {
        Some(format!("{win_lbl} {GREEN}{sess}s{RESET}"))
    } else {
        None
    }
}

fn format_other_agent_chip(lbl: &str, agent: &Map<String, Value>, window: &str) -> Option<String> {
    if agent.get("installed").and_then(Value::as_bool) != Some(true) {
        return None;
    }
    if agent.get("configured").and_then(Value::as_bool) != Some(true) {
        return Some(format!("{CYAN}{lbl}{RESET} {DIM}setup{RESET}"));
    }
    let s5 = agent.get("s5").and_then(Value::as_u64).unwrap_or(0);
    let s7 = agent.get("s7").and_then(Value::as_u64).unwrap_or(0);
    let t5 = agent.get("t5").and_then(Value::as_f64).unwrap_or(0.0);
    let t7 = agent.get("t7").and_then(Value::as_f64).unwrap_or(0.0);
    let part = match window {
        "5h" => format_other_window_val("5h", t5, s5),
        "all" => {
            let parts: Vec<String> = [
                format_other_window_val("5h", t5, s5),
                format_other_window_val("7d", t7, s7),
            ]
            .into_iter()
            .flatten()
            .collect();
            if parts.is_empty() {
                None
            } else {
                Some(parts.join(" "))
            }
        }
        _ => format_other_window_val("7d", t7, s7),
    };
    Some(match part {
        Some(p_str) => format!("{CYAN}{lbl}{RESET} {p_str}"),
        None => format!("{CYAN}{lbl}{RESET} {GREEN}ready{RESET}"),
    })
}

#[allow(clippy::too_many_lines)]
fn render_agent_chips(
    prefs: &Prefs,
    active_bucket: &str,
    bw: usize,
    now: f64,
    spawned: &mut bool,
) -> Vec<String> {
    if !prefs.show_agents {
        return Vec::new();
    }
    let disabled = disabled_harnesses();
    let mut codex_chips = Vec::new();
    let mut claude_chips = Vec::new();
    let mut other_chips = Vec::new();

    if prefs.show_codex && !disabled.contains("codex") {
        let p = cache_path("OMO_CODEX_RATE_LIMITS_PATH", "codex-rate-limits.json");
        let doc = read_json_file(&p);
        let ts = doc
            .as_ref()
            .and_then(|d| d.get("ts").and_then(Value::as_f64))
            .unwrap_or(0.0);
        if (doc.is_none() || (now - ts) > 120.0) && !*spawned {
            *spawned = spawn_probe_detached("--codex", "codex-rate-limits.lock", 60.0, now);
        }
        if let Some(rl) = doc
            .as_ref()
            .and_then(|d| d.get("rate_limits").and_then(Value::as_object))
        {
            for wk in ["primary", "secondary"] {
                if let Some(w) = rl.get(wk).and_then(Value::as_object)
                    && let (Some(used), Some(wmin)) = (
                        w.get("used_percent").and_then(Value::as_f64),
                        w.get("window_minutes").and_then(Value::as_f64),
                    )
                {
                    let is_5h = wmin <= 360.0;
                    let is_wk = wmin >= 7200.0;
                    if (prefs.quota_window == "weekly" && !is_wk)
                        || (prefs.quota_window == "5h" && !is_5h)
                    {
                        continue;
                    }
                    let lbl = if is_5h { "codex 5h" } else { "codex 7d" };
                    let rs = w.get("resets_at").and_then(Value::as_f64);
                    codex_chips.push(fmt_rate_win(lbl, used, rs, now, bw, prefs.show_reset));
                }
            }
        }
    }

    if prefs.show_claude && !disabled.contains("claude") {
        let p = cache_path("OMO_CLAUDE_RATE_LIMITS_PATH", "claude-rate-limits.json");
        if let Some(doc) = read_json_file(&p) {
            let root = doc.get("rate_limits").unwrap_or(&doc);
            for (k, lbl, is_5h) in [
                ("five_hour", "claude 5h", true),
                ("seven_day", "claude 7d", false),
            ] {
                if (prefs.quota_window == "weekly" && is_5h)
                    || (prefs.quota_window == "5h" && !is_5h)
                {
                    continue;
                }
                if let Some(w) = root.get(k).and_then(Value::as_object)
                    && let Some(used) = w
                        .get("used_percentage")
                        .or_else(|| w.get("used_percent"))
                        .and_then(Value::as_f64)
                {
                    let rs = w.get("resets_at").and_then(Value::as_f64);
                    claude_chips.push(fmt_rate_win(lbl, used, rs, now, bw, prefs.show_reset));
                }
            }
        }
    }

    if prefs.show_other_agents {
        let p = cache_path("OMO_OTHER_AGENTS_CACHE_PATH", "other-agents.json");
        if let Some(agents) =
            read_json_file(&p).and_then(|d| d.get("agents").and_then(Value::as_object).cloned())
        {
            for (k, lbl, enabled) in [
                ("copilot", "copilot", prefs.show_copilot),
                ("gemini_cli", "gcli", prefs.show_gemini_cli),
                ("cursor", "cursor", prefs.show_cursor),
                ("opencode", "opencode", prefs.show_opencode),
                ("amp", "amp", prefs.show_amp),
            ] {
                if !enabled || disabled.contains(k) || disabled.contains(lbl) {
                    continue;
                }
                if let Some(a) = agents.get(k).and_then(Value::as_object)
                    && let Some(chip) = format_other_agent_chip(lbl, a, &prefs.quota_window)
                {
                    other_chips.push(chip);
                }
            }
        }
    }
    let mut chips = Vec::new();
    if active_bucket == "3p" {
        chips.extend(claude_chips);
        chips.extend(codex_chips);
    } else {
        chips.extend(codex_chips);
        chips.extend(claude_chips);
    }
    chips.extend(other_chips);
    chips
}

#[allow(clippy::too_many_lines)]
pub fn render_payload(data: &Value, now: f64, persist: bool) -> String {
    if !data.is_object() {
        return String::new();
    }
    let width = data
        .get("terminal_width")
        .and_then(Value::as_u64)
        .or_else(|| std::env::var("COLUMNS").ok().and_then(|s| s.parse().ok()))
        .unwrap_or(120);
    #[allow(clippy::cast_possible_truncation)]
    let eff_w = (width as usize).max(26);
    let avail = eff_w.saturating_sub(2).max(24);
    let prefs = load_prefs();
    if persist {
        maybe_save_snapshot(data, now);
    }
    let dedupe = compute_dedupe(data, &prefs);
    let mut spawned = false;

    let want_ctx = prefs.show_ctx && !dedupe.suppress_ctx;
    let mut ctx_part: Option<String> = None;
    let mut tok_part: Option<String> = None;
    if (want_ctx || prefs.show_tok)
        && let Some(cw) = data.get("context_window").and_then(Value::as_object)
    {
        let in_t = cw
            .get("total_input_tokens")
            .and_then(Value::as_f64)
            .unwrap_or(0.0);
        let out_t = cw
            .get("total_output_tokens")
            .and_then(Value::as_f64)
            .unwrap_or(0.0);
        let win = cw
            .get("context_window_size")
            .and_then(Value::as_f64)
            .unwrap_or(0.0);
        let pct = cw
            .get("used_percentage")
            .and_then(Value::as_f64)
            .or_else(|| {
                if win > 0.0 {
                    Some((in_t + out_t) * 100.0 / win)
                } else {
                    None
                }
            });
        if want_ctx {
            if let Some(p) = pct {
                let p10 = jround(p * 10.0);
                let ps = if p10 % 10 == 0 {
                    format!("{}", p10 / 10)
                } else {
                    format!("{}.{}", p10 / 10, (p10 % 10).abs())
                };
                let bar = if eff_w >= 72 {
                    format!(" {}", render_fine_bar(p, if eff_w < 100 { 6 } else { 8 }))
                } else {
                    String::new()
                };
                let cap = if win > 0.0 {
                    format!(
                        " {DIM}({}/{}){RESET}",
                        fmt_tok(win * p / 100.0),
                        fmt_tok(win)
                    )
                } else {
                    String::new()
                };
                ctx_part = Some(format!(
                    "{CYAN}Ctx{RESET} {}{ps}%{RESET}{bar}{cap}",
                    pct_used_color(p)
                ));
            } else {
                ctx_part = Some(format!("{CYAN}Ctx{RESET} {DIM}--{RESET}"));
            }
        }
        if prefs.show_tok && eff_w >= 95 && (in_t + out_t) > 0.0 {
            tok_part = Some(format!(
                "{CYAN}Tok{RESET} {}↑/{}↓",
                fmt_tok(in_t),
                fmt_tok(out_t)
            ));
        }
    }

    let cost_part = if prefs.show_cost
        && let Some(c) = data.get("cost").and_then(Value::as_object)
        && let Some(tot) = c.get("total_usd").and_then(Value::as_f64)
        && tot > 0.0
    {
        let sub = c.get("subagent_usd").and_then(Value::as_f64).unwrap_or(0.0);
        let sub_s = if sub > 0.0 {
            format!(" {DIM}(sub ${}){RESET}", fmt_usd(sub))
        } else {
            String::new()
        };
        Some(format!("${}{sub_s}", fmt_usd(tot)))
    } else {
        None
    };

    let state_chips = render_state_chips(data, &prefs, &dedupe, now);
    let bw = bar_width_for(&prefs.quota_mode, avail, prefs.bar_width);
    let acct_part = render_account_chip(avail, now, prefs.show_account, &mut spawned);
    let gui_part = format_gui_bridge_chip(prefs.show_gui, now);
    let upd_part = format_plugin_update_chip(now);
    let quota_chips = render_agy_quotas(data, &prefs, &dedupe, bw, now, &mut spawned);
    let agent_chips = render_agent_chips(&prefs, dedupe.active_family, bw, now, &mut spawned);

    let mut sections: Vec<(Vec<String>, &str)> = Vec::new();
    if !state_chips.is_empty() {
        sections.push((state_chips, DOT_SEP));
    }
    let meta: Vec<String> = [acct_part, gui_part, upd_part, ctx_part, tok_part]
        .into_iter()
        .flatten()
        .collect();
    if !meta.is_empty() {
        sections.push((meta, PIPE_SEP));
    }
    if dedupe.active_family == "codex" {
        if !agent_chips.is_empty() {
            sections.push((agent_chips, DOT_SEP));
        }
        if !quota_chips.is_empty() {
            sections.push((quota_chips, DOT_SEP));
        }
    } else {
        if !quota_chips.is_empty() {
            sections.push((quota_chips, DOT_SEP));
        }
        if !agent_chips.is_empty() {
            sections.push((agent_chips, DOT_SEP));
        }
    }
    if let Some(c) = cost_part {
        sections.push((vec![c], PIPE_SEP));
    }
    let mut all_lines = pack_sections(&sections, avail);
    if prefs.show_omo {
        all_lines.extend(render_omo_extra(
            data,
            avail,
            now,
            prefs.show_mem,
            &prefs.pipeline_style,
            prefs.show_topology,
            dedupe.suppress_native_tasks,
        ));
    }
    if no_color() {
        all_lines = all_lines.into_iter().map(|l| strip_ansi(&l)).collect();
    }
    all_lines.join("\n")
}

pub fn run() -> ExitCode {
    let mut raw = String::new();
    if io::stdin().read_to_string(&mut raw).is_err() || raw.trim().is_empty() {
        return ExitCode::SUCCESS;
    }
    let Ok(val) = serde_json::from_str::<Value>(&raw) else {
        return ExitCode::SUCCESS;
    };
    let out = render_payload(&val, now_unix_secs_f64(), true);
    if !out.is_empty() {
        let mut stdout = io::stdout();
        let _ok = stdout.write_all(out.as_bytes()).is_ok();
        let _ok = stdout.write_all(b"\n").is_ok();
        let _ok = stdout.flush().is_ok();
    }
    ExitCode::SUCCESS
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn renders_working_quota_and_respects_width() {
        let payload = serde_json::json!({
            "terminal_width": 96,
            "agent_state": "working",
            "tool_confirmation_pending": true,
            "pending_input_count": 2,
            "quota": {
                "gemini-weekly": {
                    "remaining_fraction": 0.84,
                    "reset_in_seconds": 550_000
                }
            }
        });
        let out = strip_ansi(&render_payload(&payload, 1_800_000_000.0, false));
        assert!(out.contains("WORKING"));
        assert!(out.contains("CONFIRM"));
        assert!(out.contains("queued:2"));
        assert!(out.contains("G7d 84%"));
        for ln in out.lines() {
            assert!(crate::statusline_fmt::vis_width(ln) <= 94, "overflow: {ln}");
        }
    }

    #[test]
    fn strip_jsonc_preserves_strings_and_strips_comments() {
        let src = "{\n  // comment\n  \"url\": \"https://a//b\", /* block */\n  \"x\": 1\n}";
        let clean = crate::statusline_fmt::strip_jsonc_comments(src);
        let parsed: Value = serde_json::from_str(&clean).unwrap_or(Value::Null);
        assert_eq!(parsed["url"], "https://a//b");
        assert_eq!(parsed["x"], 1);
    }

    #[test]
    fn resolves_quota_bucket_with_id_over_display_name_precedence() {
        let cases = [
            (
                serde_json::json!({"id": "gemini-4", "display_name": "Custom Model", "quota_bucket": "3p"}),
                "3p",
            ),
            (
                serde_json::json!({"id": "custom", "display_name": "Gemini", "quota_bucket": "claude"}),
                "3p",
            ),
            (
                serde_json::json!({"id": "custom", "display_name": "Gemini", "quota_bucket": "third-party"}),
                "3p",
            ),
            (
                serde_json::json!({"id": "claude-opus-5-5", "display_name": "Claude", "quota_bucket": "g7d"}),
                "gemini",
            ),
            (
                serde_json::json!({"id": "claude-opus-5-5", "display_name": "Claude", "quota_bucket": "gemini_pro"}),
                "gemini",
            ),
            (
                serde_json::json!({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "codex"}),
                "codex",
            ),
            (
                serde_json::json!({"id": "gemini-4", "display_name": "Claude Wrapper", "quota_bucket": ""}),
                "gemini",
            ),
            (
                serde_json::json!({"id": "claude-sonnet", "display_name": "Gemini Wrapper", "quota_bucket": "unknown"}),
                "3p",
            ),
            (
                serde_json::json!({"id": "opaque-id", "display_name": "Claude Opus 5.5"}),
                "3p",
            ),
            (
                serde_json::json!({"id": "gpt-6.3-astra", "display_name": "Gemini Alias"}),
                "codex",
            ),
        ];
        for (model, expected) in cases {
            assert_eq!(
                resolve_model_quota_bucket(Some(&model)),
                expected,
                "model={model}"
            );
        }
        assert_eq!(resolve_model_quota_bucket(None), "gemini");
    }

    #[test]
    fn formats_other_agent_chips_matching_python() {
        let uncfg = serde_json::json!({"installed": true, "configured": false, "s7": 0, "t7": 0});
        if let Some(m) = uncfg.as_object() {
            assert_eq!(
                format_other_agent_chip("amp", m, "weekly"),
                Some(format!("{CYAN}amp{RESET} {DIM}setup{RESET}"))
            );
        }
        let ready = serde_json::json!({"installed": true, "configured": true, "s7": 0, "t7": 0});
        if let Some(m) = ready.as_object() {
            assert_eq!(
                format_other_agent_chip("copilot", m, "weekly"),
                Some(format!("{CYAN}copilot{RESET} {GREEN}ready{RESET}"))
            );
        }
        let active = serde_json::json!({"installed": true, "configured": true, "s5": 1, "s7": 4, "t5": 0, "t7": 45000});
        if let Some(m) = active.as_object() {
            assert_eq!(
                format_other_agent_chip("gcli", m, "weekly"),
                Some(format!("{CYAN}gcli{RESET} 7d {GREEN}45k{RESET}"))
            );
            assert_eq!(
                format_other_agent_chip("gcli", m, "all"),
                Some(format!(
                    "{CYAN}gcli{RESET} 5h {GREEN}1s{RESET} 7d {GREEN}45k{RESET}"
                ))
            );
        }
    }
}

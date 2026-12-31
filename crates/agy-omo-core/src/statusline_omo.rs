//! Native Rust `OmO` surface, git branch, GUI bridge, memory, and active pipeline chips.

use crate::sha256::sha256_prefix;
use crate::state::surface_base;
use crate::statusline_fmt::{
    CYAN, DIM, DOT_SEP, GREEN, MAGENTA, PIPE_SEP, RED, RESET, YELLOW, cli_dir, fmt_dur, home_dir,
    pack_sections, read_json_file, vis_trunc,
};
use serde_json::Value;
use std::fmt::Write as _;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

const KEYWORD_TTL_SECS: f64 = 1800.0;
const TODO_TTL_SECS: f64 = 21_600.0;
const SPINNERS: [&str; 4] = ["⠋", "⠸", "⠴", "⠇"];

pub fn read_git_branch(cwd: &str) -> Option<String> {
    if cwd.trim().is_empty() {
        return None;
    }
    let mut cur = PathBuf::from(cwd);
    for _ in 0..8 {
        let dot_git = cur.join(".git");
        let head_path = if dot_git.is_dir() {
            dot_git.join("HEAD")
        } else if dot_git.is_file() {
            let txt = fs::read_to_string(&dot_git).ok()?;
            let first = txt.lines().next()?.trim();
            let rest = first.strip_prefix("gitdir:")?.trim();
            let gd = if Path::new(rest).is_absolute() {
                PathBuf::from(rest)
            } else {
                cur.join(rest)
            };
            gd.join("HEAD")
        } else {
            if !cur.pop() {
                break;
            }
            continue;
        };
        let head = fs::read_to_string(head_path).ok()?;
        let line = head.trim();
        if let Some(r) = line.strip_prefix("ref: refs/heads/") {
            return Some(r.to_owned());
        }
        if let Some(r) = line.strip_prefix("ref: ") {
            return Some(r.rsplit('/').next().unwrap_or(r).to_owned());
        }
        if line.len() >= 7 {
            return Some(line.chars().take(7).collect());
        }
        return None;
    }
    None
}

fn hub_pid_alive(pid: u64, port: u16) -> bool {
    if pid == 0 || pid > 2_147_483_647 {
        return false;
    }
    if pid == u64::from(std::process::id()) {
        return true;
    }
    #[cfg(target_os = "linux")]
    {
        let _ = port;
        Path::new(&format!("/proc/{pid}")).exists()
    }
    #[cfg(all(unix, not(target_os = "linux")))]
    {
        let _ = port;
        std::process::Command::new("kill")
            .args(["-0", &pid.to_string()])
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .status()
            .is_ok_and(|s| s.success())
    }
    #[cfg(not(unix))]
    {
        let _ = port;
        std::process::Command::new("tasklist")
            .args(["/FI", &format!("PID eq {pid}"), "/FO", "CSV", "/NH"])
            .stdin(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .output()
            .is_ok_and(|out| {
                out.status.success()
                    && String::from_utf8_lossy(&out.stdout).contains(&format!("\"{pid}\""))
            })
    }
}

fn format_gui_bridge_chip_from_paths(bpath: &Path, hpath: &Path, now: f64) -> Option<String> {
    let (mut rc_live, mut rc_skew, mut hub_port) = (false, false, 0u16);
    if let Some(bdoc) = read_json_file(bpath) {
        let ts = bdoc.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
        let fresh = ts.is_finite() && ts > 0.0 && (now - ts) < 86_400.0 && (now - ts) >= -300.0;
        let shared = bdoc
            .get("sharedServer")
            .and_then(Value::as_str)
            .unwrap_or("off");
        rc_live = fresh
            && bdoc.get("remoteControlRunning").and_then(Value::as_bool) == Some(true)
            && !shared.eq_ignore_ascii_case("off");
        rc_skew = fresh && bdoc.get("serverSkew").and_then(Value::as_bool) == Some(true);
    }
    if let Some(hdoc) = read_json_file(hpath) {
        let pid = hdoc.get("pid").and_then(Value::as_u64).unwrap_or(0);
        let port = hdoc
            .get("port")
            .and_then(Value::as_u64)
            .and_then(|p| u16::try_from(p).ok())
            .unwrap_or(0);
        if pid > 0 && port > 0 && hub_pid_alive(pid, port) {
            hub_port = port;
        }
    }
    let skew_tag = if rc_skew {
        format!(" {YELLOW}⚠skew{RESET}")
    } else {
        String::new()
    };
    if rc_live && hub_port > 0 {
        Some(format!(
            "{GREEN}⇄ gui{RESET}{DIM}+{RESET}{CYAN}hub:{hub_port}{RESET}{skew_tag}"
        ))
    } else if rc_live {
        Some(format!("{GREEN}⇄ gui{RESET}{skew_tag}"))
    } else if hub_port > 0 {
        Some(format!("{CYAN}◈ hub:{hub_port}{RESET}{skew_tag}"))
    } else if rc_skew {
        Some(format!("{YELLOW}⚠ gui-skew{RESET}"))
    } else {
        None
    }
}

pub fn format_gui_bridge_chip(show_gui: bool, now: f64) -> Option<String> {
    if !show_gui {
        return None;
    }
    let cache = cli_dir().join("cache");
    let bpath = std::env::var("OMO_GUI_BRIDGE_STATE_PATH")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .map_or_else(|| cache.join("gui-bridge-state.json"), PathBuf::from);
    let hpath = std::env::var("OMO_GUI_HUB_STATE_PATH")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .map_or_else(|| cache.join("agy-hub-state.json"), PathBuf::from);
    format_gui_bridge_chip_from_paths(&bpath, &hpath, now)
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct NumStr(String);

impl Ord for NumStr {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.0
            .len()
            .cmp(&other.0.len())
            .then_with(|| self.0.cmp(&other.0))
    }
}

impl PartialOrd for NumStr {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord)]
enum PreIdent {
    Num(NumStr),
    Alpha(String),
}

fn valid_strict_num(seg: &str) -> bool {
    !seg.is_empty()
        && seg.bytes().all(|b| b.is_ascii_digit())
        && (seg.len() == 1 || !seg.starts_with('0'))
}

fn valid_dot_idents(raw: &str, strict_num: bool) -> bool {
    !raw.is_empty()
        && raw.split('.').all(|seg| {
            !seg.is_empty()
                && seg.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                && (!strict_num
                    || !seg.bytes().all(|b| b.is_ascii_digit())
                    || valid_strict_num(seg))
        })
}

fn parse_semver(raw: &str) -> Option<(NumStr, NumStr, NumStr, u8, Vec<PreIdent>)> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 256 {
        return None;
    }
    let s = trimmed.strip_prefix('v').unwrap_or(trimmed);
    if s.is_empty() {
        return None;
    }
    let without_build = if let Some((w, b)) = s.split_once('+') {
        if !valid_dot_idents(b, false) {
            return None;
        }
        w
    } else {
        s
    };
    let (core, pre) = if let Some((c, p)) = without_build.split_once('-') {
        if !valid_dot_idents(p, true) {
            return None;
        }
        (c, p)
    } else {
        (without_build, "")
    };
    let mut parts = core.split('.');
    let maj = parts.next().filter(|p| valid_strict_num(p))?;
    let min = parts.next().filter(|p| valid_strict_num(p))?;
    let pat = parts.next().filter(|p| valid_strict_num(p))?;
    if parts.next().is_some() {
        return None;
    }
    let idents = if pre.is_empty() {
        Vec::new()
    } else {
        pre.split('.')
            .map(|t| {
                if t.bytes().all(|b| b.is_ascii_digit()) {
                    PreIdent::Num(NumStr(t.to_owned()))
                } else {
                    PreIdent::Alpha(t.to_owned())
                }
            })
            .collect()
    };
    Some((
        NumStr(maj.to_owned()),
        NumStr(min.to_owned()),
        NumStr(pat.to_owned()),
        u8::from(pre.is_empty()),
        idents,
    ))
}

fn format_plugin_update_chip_from_paths(
    ap_path: &Path,
    ck_path: &Path,
    pj_path: &Path,
    now: f64,
) -> Option<String> {
    if let Some(ap) = read_json_file(ap_path)
        && ap.get("status").and_then(Value::as_str) == Some("running")
        && let Some(ts) = ap.get("ts").and_then(Value::as_f64)
        && ts.is_finite()
    {
        let age = now - ts;
        if (-60.0..600.0).contains(&age) {
            let pid = ap.get("pid").and_then(Value::as_u64).unwrap_or(0);
            let alive = (pid == 0 && age <= 5.0) || (pid > 0 && hub_pid_alive(pid, 0));
            if alive {
                let raw_t = ap
                    .get("target")
                    .and_then(Value::as_str)
                    .map_or("", str::trim);
                return if parse_semver(raw_t).is_some() {
                    let tv = raw_t.strip_prefix('v').unwrap_or(raw_t);
                    Some(format!("{YELLOW}↻ v{tv}{RESET}"))
                } else {
                    Some(format!("{YELLOW}↻ upd{RESET}"))
                };
            }
        }
    }
    let lat_raw = read_json_file(ck_path)
        .and_then(|d| d.get("target").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_default();
    let inst_raw = read_json_file(pj_path)
        .and_then(|d| d.get("version").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_default();
    let lat_t = lat_raw.trim();
    let inst_t = inst_raw.trim();
    if let (Some(lv), Some(iv)) = (parse_semver(lat_t), parse_semver(inst_t))
        && lv > iv
    {
        let lat_s = lat_t.strip_prefix('v').unwrap_or(lat_t);
        return Some(format!("{YELLOW}↑v{lat_s}{RESET}"));
    }
    None
}

pub fn format_plugin_update_chip(now: f64) -> Option<String> {
    let cache = cli_dir().join("cache");
    let ap_path = std::env::var("OMO_PLUGIN_APPLY_STATE_PATH")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .map_or_else(|| cache.join("plugin-auto-update.json"), PathBuf::from);
    let ck_path = std::env::var("OMO_PLUGIN_UPDATE_STATE_PATH")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .map_or_else(|| cache.join("plugin-update-state.json"), PathBuf::from);
    let pj_path = std::env::var("OMO_NATIVE_PLUGIN_JSON_PATH")
        .ok()
        .map(|s| s.trim().to_owned())
        .filter(|s| !s.is_empty())
        .map_or_else(
            || {
                home_dir()
                    .join(".gemini")
                    .join("config")
                    .join("plugins")
                    .join("omo-native")
                    .join("plugin.json")
            },
            PathBuf::from,
        );
    format_plugin_update_chip_from_paths(&ap_path, &ck_path, &pj_path, now)
}

pub fn conv_id_from(data: &Value) -> String {
    for k in [
        "conversation_id",
        "conversationId",
        "session_id",
        "sessionId",
    ] {
        if let Some(s) = data.get(k).and_then(Value::as_str) {
            let t = s.trim();
            if !t.is_empty() {
                return t.to_owned();
            }
        }
    }
    String::new()
}

fn sid_matches(raw: Option<&Value>, conv_id: &str) -> bool {
    if conv_id.is_empty() {
        return false;
    }
    let Some(val) = raw else {
        return false;
    };
    let check_one = |s: &str| {
        let t = s.trim();
        t == conv_id
            || t.strip_prefix("agy:").is_some_and(|r| r == conv_id)
            || t.strip_prefix("senpi:").is_some_and(|r| r == conv_id)
    };
    match val {
        Value::String(s) => check_one(s),
        Value::Array(arr) => arr.iter().any(|x| x.as_str().is_some_and(check_one)),
        _ => false,
    }
}

fn find_roots(data: &Value) -> Vec<PathBuf> {
    let mut roots = Vec::new();
    let mut seeds = Vec::new();
    if let Some(c) = data.get("cwd").and_then(Value::as_str)
        && !c.trim().is_empty()
    {
        seeds.push(PathBuf::from(c.trim()));
    }
    if let Some(ws) = data.get("workspace").and_then(Value::as_object) {
        for k in ["current_dir", "project_dir"] {
            if let Some(c) = ws.get(k).and_then(Value::as_str)
                && !c.trim().is_empty()
            {
                seeds.push(PathBuf::from(c.trim()));
            }
        }
    }
    for seed in seeds {
        let mut cur = seed;
        for _ in 0..8 {
            if cur.is_dir()
                && !roots.contains(&cur)
                && (cur.join(".omo").is_dir() || cur.join(".git").exists() || roots.is_empty())
            {
                roots.push(cur.clone());
            }
            if !cur.pop() {
                break;
            }
        }
    }
    roots
}

fn fmt_exact_dur(sec: f64) -> String {
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let s = sec.max(0.0) as u64;
    if s < 60 {
        format!("{s}s")
    } else {
        format!("{}m {}s", s / 60, s % 60)
    }
}

fn push_kw(out: &mut Vec<String>, raw: &str, max_items: usize) {
    if out.len() >= max_items {
        return;
    }
    let up = raw.trim().to_ascii_uppercase();
    if !up.is_empty() && !out.contains(&up) {
        out.push(up);
    }
}

fn extract_keywords_from_doc(doc: &Value, max_items: usize) -> Vec<String> {
    let mut out = Vec::new();
    if let Some(arr) = doc.get("items").and_then(Value::as_array) {
        for v in arr {
            if let Some(s) = v.as_str() {
                push_kw(&mut out, s, max_items);
            }
        }
        return out;
    }
    if let Some(arr) = doc.get("keywords").and_then(Value::as_array) {
        for v in arr {
            if let Some(s) = v.as_str() {
                push_kw(&mut out, s, max_items);
            }
        }
    } else if let Some(csv) = doc.get("keywords").and_then(Value::as_str) {
        for part in csv.split(',') {
            push_kw(&mut out, part, max_items);
        }
    }
    out
}

fn ts_within_ttl(doc: &Value, now: f64) -> bool {
    doc.get("ts").and_then(Value::as_f64).is_some_and(|ts| {
        ts.is_finite() && ts > 0.0 && (now - ts) >= 0.0 && (now - ts) <= KEYWORD_TTL_SECS
    })
}

fn conv_id_matches_opt(doc: &Value, conv_id: &str) -> bool {
    match doc.get("convId") {
        None => true,
        Some(v) => v.as_str() == Some(conv_id),
    }
}

fn load_active_keywords(conv_id: &str, now: f64) -> Vec<String> {
    if conv_id.is_empty() {
        return Vec::new();
    }
    let dir = surface_base().join(sha256_prefix(conv_id, 24));
    let mut out = Vec::new();
    if let Some(doc) = read_json_file(&dir.join("active_keyword.json"))
        && ts_within_ttl(&doc, now)
        && conv_id_matches_opt(&doc, conv_id)
    {
        out = extract_keywords_from_doc(&doc, 4);
    }
    if let Some(doc) = read_json_file(&dir.join("ultrawork_armed.json"))
        && conv_id_matches_opt(&doc, conv_id)
        && doc.get("armed").and_then(Value::as_bool) == Some(true)
        && !out.iter().any(|k| k == "ULW" || k == "ULTRAWORK")
    {
        out.push("ULW".to_owned());
    }
    out
}

const STANDARD_CAP_ROLES: [&str; 6] = [
    "skill_catalog",
    "knowledge_base",
    "external_memory",
    "design_audit",
    "secrets_vault",
    "image_gen",
];

fn clean_goal_loop(val: Option<&Value>) -> &'static str {
    match val.and_then(Value::as_str).map(str::trim) {
        Some(s) if s.eq_ignore_ascii_case("running") => "running",
        Some(s) if s.eq_ignore_ascii_case("stopped") => "stopped",
        _ => "none",
    }
}

fn clean_safe_mode(val: Option<&Value>) -> String {
    val.and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| {
            s.len() <= 48
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        })
        .unwrap_or("")
        .to_owned()
}

fn clean_hex_sha(val: Option<&Value>) -> String {
    val.and_then(Value::as_str)
        .filter(|s| s.len() <= 40 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .map(|s| s.chars().take(12).collect())
        .unwrap_or_default()
}

pub fn load_omo_summary(conv_id: &str, now: f64) -> Option<Value> {
    if conv_id.is_empty() {
        return None;
    }
    let dir = surface_base().join(sha256_prefix(conv_id, 24));
    let cap_p = dir.join("capabilities_memory.json");
    let ak_p = dir.join("active_keyword.json");
    let ak_fresh = read_json_file(&ak_p)
        .filter(|d| d.is_object() && ts_within_ttl(d, now) && conv_id_matches_opt(d, conv_id))
        .map(|d| (d, fs::metadata(&ak_p).and_then(|m| m.modified()).ok()));
    if let Some(doc) = read_json_file(&cap_p)
        && doc.is_object()
        && doc.get("schemaVersion").and_then(Value::as_u64) == Some(1)
        && doc.get("conv_id").and_then(Value::as_str) == Some(conv_id)
    {
        let cap_mt = fs::metadata(&cap_p).and_then(|m| m.modified()).ok();
        let use_ak = ak_fresh
            .as_ref()
            .filter(|(_, ak_mt)| matches!((ak_mt, &cap_mt), (Some(a), Some(c)) if a > c))
            .map(|(d, _)| d);
        let modes = doc.get("modes").and_then(Value::as_object);
        let mem = doc.get("memfs").and_then(Value::as_object);
        let caps = doc.get("capabilities").and_then(Value::as_object);
        let by_role = caps
            .and_then(|c| c.get("by_role"))
            .and_then(Value::as_object);
        let kib = mem.and_then(|m| m.get("kibitz")).and_then(Value::as_object);
        let kws = if let Some(ak) = use_ak {
            extract_keywords_from_doc(ak, 5)
        } else {
            let mut out = Vec::new();
            if let Some(arr) = modes
                .and_then(|m| m.get("keywords"))
                .and_then(Value::as_array)
            {
                for v in arr {
                    if let Some(s) = v.as_str() {
                        push_kw(&mut out, s, 5);
                    }
                }
            }
            out
        };
        let armed = use_ak
            .and_then(|a| a.get("armed"))
            .or_else(|| modes.and_then(|m| m.get("armed")))
            .and_then(Value::as_bool)
            .unwrap_or(false);
        let goal_loop = clean_goal_loop(
            use_ak
                .and_then(|a| a.get("goal_loop"))
                .or_else(|| modes.and_then(|m| m.get("goal_loop"))),
        );
        let compound_mode = clean_safe_mode(
            use_ak
                .and_then(|a| a.get("compound_mode"))
                .or_else(|| modes.and_then(|m| m.get("compound_mode"))),
        );
        let mut active_roles: Vec<String> = by_role
            .map(|m| {
                m.iter()
                    .filter(|(k, e)| {
                        STANDARD_CAP_ROLES.contains(&k.as_str())
                            && e.get("connected").and_then(Value::as_bool) == Some(true)
                    })
                    .map(|(k, _)| k.clone())
                    .collect()
            })
            .unwrap_or_default();
        active_roles.sort();
        return Some(serde_json::json!({
            "seq": doc.get("seq").and_then(Value::as_u64).unwrap_or(0),
            "keywords": kws,
            "armed": armed,
            "goal_loop": goal_loop,
            "compound_mode": compound_mode,
            "memfs_head": clean_hex_sha(mem.and_then(|m| m.get("head_sha"))),
            "memfs_tokens_est": mem.and_then(|m| m.get("system_tokens_est")).and_then(Value::as_u64).unwrap_or(0),
            "kibitz_count": kib.and_then(|k| k.get("surfaced_count")).and_then(Value::as_u64).unwrap_or(0),
            "active_cap_roles": active_roles,
        }));
    }
    if let Some((doc, _)) = ak_fresh {
        return Some(serde_json::json!({
            "seq": 0,
            "keywords": extract_keywords_from_doc(&doc, 5),
            "armed": doc.get("armed").and_then(Value::as_bool).unwrap_or(false),
            "goal_loop": clean_goal_loop(doc.get("goal_loop")),
            "compound_mode": clean_safe_mode(doc.get("compound_mode")),
            "memfs_head": "",
            "memfs_tokens_est": 0,
            "kibitz_count": 0,
            "active_cap_roles": [],
        }));
    }
    None
}

fn memfs_id(path: &Path) -> String {
    let raw = path.to_string_lossy();
    let base = path
        .file_name()
        .and_then(|s| s.to_str())
        .unwrap_or("agent")
        .to_ascii_lowercase();
    let mut slug = String::new();
    let mut prev_dash = false;
    for ch in base.chars() {
        if ch.is_ascii_alphanumeric() {
            slug.push(ch);
            prev_dash = false;
        } else if !prev_dash && !slug.is_empty() {
            slug.push('-');
            prev_dash = true;
        }
        if slug.len() >= 40 {
            break;
        }
    }
    let trimmed = slug.trim_matches('-');
    let final_slug = if trimmed.is_empty() { "agent" } else { trimmed };
    format!("{final_slug}-{}", sha256_prefix(&raw, 8))
}

fn memfs_chip(roots: &[PathBuf], conv_id: &str, now: f64) -> Option<String> {
    let mem_home = std::env::var("OMO_MEMORY_HOME")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .map_or_else(|| home_dir().join(".omo").join("memory"), PathBuf::from);
    let adir = mem_home.join("agents");
    if !adir.is_dir() {
        return None;
    }
    let mut found_id = String::new();
    for r in roots {
        let mut cands = vec![r.clone()];
        if let Ok(canon) = fs::canonicalize(r)
            && canon != *r
        {
            cands.push(canon);
        }
        for c in cands {
            let aid = memfs_id(&c);
            if adir.join(&aid).join("repo").join(".git").exists() {
                found_id = aid;
                break;
            }
        }
        if !found_id.is_empty() {
            break;
        }
    }
    if found_id.is_empty() {
        return None;
    }
    let gdir = adir.join(&found_id).join("repo").join(".git");
    let head_txt = fs::read_to_string(gdir.join("HEAD")).unwrap_or_default();
    let ref_path = head_txt
        .trim()
        .strip_prefix("ref: ")
        .map(|r| gdir.join(r.trim()));
    let mt = ref_path
        .as_deref()
        .filter(|p| p.is_file())
        .and_then(|p| fs::metadata(p).ok())
        .or_else(|| fs::metadata(&gdir).ok())
        .and_then(|m| m.modified().ok())
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map_or(now, |d| d.as_secs_f64());
    let age = fmt_dur((now - mt).max(60.0));
    let short_name = found_id
        .rsplit_once('-')
        .map_or(found_id.as_str(), |(lhs, _)| lhs);
    let display = vis_trunc(short_name, 16);
    let mut extra = String::new();
    if !conv_id.is_empty() {
        let rs_path = surface_base()
            .join(sha256_prefix(conv_id, 24))
            .join("resume_state.json");
        if let Some(rs) = read_json_file(&rs_path)
            && let Some(steps) = rs.get("memStepsSinceReflection").and_then(Value::as_u64)
            && steps >= 15
        {
            let _ok = write!(extra, " (+{steps})").is_ok();
        }
        let safe: String = conv_id
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-') {
                    c
                } else {
                    '_'
                }
            })
            .take(64)
            .collect();
        let sc = safe.trim_matches(|c| matches!(c, '_' | '.' | '-'));
        let ledger = adir
            .join(&found_id)
            .join("runtime")
            .join("recall")
            .join("ledger")
            .join(format!("{sc}.json"));
        if let Some(doc) = read_json_file(&ledger)
            && let Some(surf) = doc.get("surfaced").and_then(Value::as_object)
            && !surf.is_empty()
        {
            let _ok = write!(extra, " kibitz:{}", surf.len()).is_ok();
        }
    }
    let extra_fmt = if extra.is_empty() {
        String::new()
    } else {
        format!("{DIM}{extra}{RESET}")
    };
    Some(format!("{MAGENTA}mem:{display}{RESET} {age}{extra_fmt}"))
}

fn load_active_todos(conv_id: &str, now: f64) -> Option<(u64, u64, String)> {
    if conv_id.is_empty() {
        return None;
    }
    let p = surface_base()
        .join(sha256_prefix(conv_id, 24))
        .join("active_todos.json");
    let doc = read_json_file(&p)?;
    let ts = doc.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
    if (now - ts) > TODO_TTL_SECS {
        return None;
    }
    let inc = doc
        .get("incomplete_count")
        .and_then(Value::as_u64)
        .unwrap_or(0);
    let tot = doc.get("total").and_then(Value::as_u64).unwrap_or(0);
    if inc == 0 {
        return None;
    }
    let items: Vec<Value> = doc
        .get("incomplete_json")
        .and_then(Value::as_str)
        .and_then(|raw| serde_json::from_str::<Vec<Value>>(raw).ok())
        .unwrap_or_default();
    let active_title = items
        .iter()
        .find(|x| x.get("status").and_then(Value::as_str) == Some("in_progress"))
        .or_else(|| items.first())
        .and_then(|x| x.get("title").and_then(Value::as_str))
        .unwrap_or("")
        .trim()
        .to_owned();
    Some((tot.saturating_sub(inc), tot.max(inc), active_title))
}

fn active_loop(roots: &[PathBuf], conv_id: &str) -> Option<(String, usize, usize, String, usize)> {
    let scid: String = conv_id
        .trim()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '-') {
                c
            } else {
                '_'
            }
        })
        .take(120)
        .collect();
    let scid = scid.trim_matches(|c| matches!(c, '.' | '_'));
    if scid.is_empty() {
        return None;
    }
    for r in roots {
        let p = r
            .join(".omo")
            .join("ulw-loop")
            .join(scid)
            .join("goals.json");
        let Some(doc) = read_json_file(&p) else {
            continue;
        };
        let Some(goals) = doc.get("goals").and_then(Value::as_array) else {
            continue;
        };
        if goals.is_empty() {
            continue;
        }
        let ds = doc
            .get("driverStatus")
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase();
        let comp = goals
            .iter()
            .filter(|g| g.get("status").and_then(Value::as_str) == Some("complete"))
            .count();
        if matches!(ds.as_str(), "completed" | "paused" | "stopped") || comp >= goals.len() {
            continue;
        }
        let act = goals
            .iter()
            .find(|g| g.get("status").and_then(Value::as_str) != Some("complete"))
            .unwrap_or(&goals[0]);
        let gid = act
            .get("id")
            .and_then(Value::as_str)
            .unwrap_or("G001")
            .to_owned();
        let title = act
            .get("title")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned();
        let stale = act
            .get("successCriteria")
            .and_then(Value::as_array)
            .map_or(0, |arr| {
                arr.iter()
                    .filter(|c| c.get("stale").and_then(Value::as_bool) == Some(true))
                    .count()
            });
        return Some((gid, comp, goals.len(), title, stale));
    }
    None
}

fn active_dag_lines(
    roots: &[PathBuf],
    conv_id: &str,
    now: f64,
    avail: usize,
    pipeline_style: &str,
) -> Vec<String> {
    if conv_id.is_empty() || pipeline_style == "off" {
        return Vec::new();
    }
    let mut out = Vec::new();
    for root in roots {
        let rdir = root.join(".omo").join("dags").join("runs");
        let Ok(entries) = fs::read_dir(&rdir) else {
            continue;
        };
        for entry in entries.flatten().take(24) {
            let path = entry.path();
            if path.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            let Ok(meta) = fs::metadata(&path) else {
                continue;
            };
            let mt = meta
                .modified()
                .ok()
                .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
                .map_or(0.0, |d| d.as_secs_f64());
            if (now - mt) > 1800.0 {
                continue;
            }
            let Some(doc) = read_json_file(&path) else {
                continue;
            };
            let owner = doc
                .get("conv_id")
                .or_else(|| doc.get("conversation_id"))
                .or_else(|| doc.get("session_id"));
            if !sid_matches(owner, conv_id) {
                continue;
            }
            let status = doc
                .get("status")
                .and_then(Value::as_str)
                .unwrap_or("running");
            if matches!(status, "completed" | "cancelled" | "canceled") {
                continue;
            }
            let Some(nodes) = doc.get("nodes").and_then(Value::as_object) else {
                continue;
            };
            if nodes.is_empty() {
                continue;
            }
            let name = doc.get("name").and_then(Value::as_str).unwrap_or("dag");
            let done = nodes
                .values()
                .filter(|v| v.get("status").and_then(Value::as_str) == Some("completed"))
                .count();
            let run = nodes
                .values()
                .filter(|v| v.get("status").and_then(Value::as_str) == Some("running"))
                .count();
            let fail = nodes
                .values()
                .filter(|v| v.get("status").and_then(Value::as_str) == Some("failed"))
                .count();
            if done >= nodes.len() && fail == 0 {
                continue;
            }
            let col = if fail > 0 {
                RED
            } else if run > 0 {
                YELLOW
            } else {
                CYAN
            };
            let glyph = if fail > 0 {
                "✗"
            } else if run > 0 {
                "▶"
            } else {
                "◌"
            };
            let line = format!(
                "{col}{glyph}{RESET} {} {DIM}{done}/{} ({status}){RESET}",
                vis_trunc(name, 22),
                nodes.len()
            );
            out.push(vis_trunc(&line, avail));
            if out.len() >= 2 {
                return out;
            }
        }
    }
    out
}

#[allow(clippy::too_many_lines)]
fn load_hc_lanes(
    conv_id: &str,
    now: f64,
    avail: usize,
    show_topology: bool,
) -> (Option<String>, Vec<String>) {
    if conv_id.is_empty() || !show_topology {
        return (None, Vec::new());
    }
    let p = surface_base().join("_hc_lanes.json");
    let Some(doc) = read_json_file(&p) else {
        return (None, Vec::new());
    };
    let Some(lanes) = doc.get("lanes").and_then(Value::as_object) else {
        return (None, Vec::new());
    };
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let spin = SPINNERS[((now * 4.0) as usize) % SPINNERS.len()];
    let mut act_cnt: usize = 0;
    let mut any_fail = false;
    let mut matched: Vec<(&str, &serde_json::Map<String, Value>)> = Vec::new();
    for (lid, v) in lanes {
        let Some(obj) = v.as_object() else {
            continue;
        };
        if !sid_matches(obj.get("conv_id"), conv_id) {
            continue;
        }
        let st = obj
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("running")
            .to_ascii_lowercase();
        let is_term = matches!(st.as_str(), "done" | "completed" | "failed" | "blocked");
        let ts = obj.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
        let ttl = if is_term { 120.0 } else { 1800.0 };
        if ts <= 0.0 || (now - ts) > ttl {
            continue;
        }
        if !is_term && st != "idle" {
            act_cnt += 1;
        }
        if matches!(st.as_str(), "failed" | "blocked") {
            any_fail = true;
        }
        matched.push((lid.as_str(), obj));
    }
    if matched.is_empty() {
        return (None, Vec::new());
    }
    let chip = if act_cnt > 0 {
        format!("hc {YELLOW}{act_cnt}{RESET}")
    } else if any_fail {
        format!("hc {RED}{}{RESET}", matched.len())
    } else {
        format!("hc {GREEN}{}{RESET}", matched.len())
    };
    let mut rows = Vec::new();
    for (lid, obj) in matched.into_iter().take(3) {
        let raw_st = obj
            .get("status")
            .and_then(Value::as_str)
            .unwrap_or("running")
            .to_ascii_lowercase();
        let st_lbl = if raw_st == "completed" {
            "done"
        } else {
            raw_st.as_str()
        };
        let (col, icon) = match st_lbl {
            "done" => (GREEN, "✓"),
            "failed" => (RED, "✗"),
            "blocked" => (RED, "⊟"),
            "idle" => (DIM, "·"),
            _ => (YELLOW, spin),
        };
        let mdl = obj
            .get("model")
            .or_else(|| obj.get("template"))
            .and_then(Value::as_str)
            .unwrap_or("hc");
        let desc = obj
            .get("activity")
            .or_else(|| obj.get("task"))
            .or_else(|| obj.get("name"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim();
        let started = obj.get("started_at").and_then(Value::as_f64).unwrap_or(now);
        let end_ts = if matches!(st_lbl, "done" | "failed" | "blocked") {
            obj.get("completed_at")
                .and_then(Value::as_f64)
                .unwrap_or(now)
        } else {
            now
        };
        let dur = fmt_exact_dur(end_ts - started);
        let head = if desc.is_empty() {
            format!("{col}{icon}{RESET} {CYAN}{}{RESET}", vis_trunc(mdl, 32))
        } else {
            format!(
                "{col}{icon}{RESET} {}{DOT_SEP}{CYAN}{}{RESET}",
                vis_trunc(desc, 48),
                vis_trunc(mdl, 24)
            )
        };
        let lane_id = obj.get("lane_id").and_then(Value::as_str).unwrap_or(lid);
        let row = format!(
            "{head}{DOT_SEP}{col}{st_lbl}{RESET}{DOT_SEP}{DIM}{}{RESET}{DOT_SEP}{DIM}{dur}{RESET}",
            vis_trunc(lane_id, 20)
        );
        rows.push(vis_trunc(&row, avail));
    }
    (Some(chip), rows)
}

pub fn render_omo_extra(
    data: &Value,
    avail: usize,
    now: f64,
    show_mem: bool,
    pipeline_style: &str,
    show_topology: bool,
    _suppress_native_tasks: bool,
) -> Vec<String> {
    let cid = conv_id_from(data);
    let roots = find_roots(data);
    let mut chips: Vec<String> = Vec::new();
    let kws = load_active_keywords(&cid, now);
    if !kws.is_empty() {
        chips.push(format!("{YELLOW}⚡ {}{RESET}", kws.join("·")));
    }
    let loop_info = active_loop(&roots, &cid);
    if let Some((ref gid, comp, total, _, stale)) = loop_info {
        let stale_s = if stale > 0 {
            format!(" {YELLOW}stale {stale}{RESET}")
        } else {
            String::new()
        };
        chips.push(format!(
            "{CYAN}goal{RESET} {gid} {GREEN}{comp}/{total}{RESET}{stale_s}"
        ));
    }
    let todos = load_active_todos(&cid, now);
    if let Some((done, tot, _)) = &todos {
        chips.push(format!("todo {CYAN}{done}/{tot}{RESET}"));
    }
    let (hc_chip, hc_rows) = load_hc_lanes(&cid, now, avail, show_topology);
    if let Some(hc) = hc_chip {
        chips.push(hc);
    }
    if show_mem && let Some(m) = memfs_chip(&roots, &cid, now) {
        chips.push(m);
    }
    let mut lines = if chips.is_empty() {
        Vec::new()
    } else {
        pack_sections(&[(chips, PIPE_SEP)], avail)
    };
    lines.extend(active_dag_lines(&roots, &cid, now, avail, pipeline_style));
    lines.extend(hc_rows);
    if let Some((_, _, title)) = todos
        && !title.is_empty()
    {
        lines.push(vis_trunc(&format!("{CYAN}▸{RESET} {title}"), avail));
    } else if let Some((gid, _, _, title, _)) = loop_info
        && !title.is_empty()
    {
        lines.push(vis_trunc(
            &format!("{YELLOW}▸ goal {gid}:{RESET} {title}"),
            avail,
        ));
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn extract_keywords_supports_items_array_and_csv_string() {
        let v_items =
            serde_json::json!({"keywords": "MASS-ULW,ULW-LOOP", "items": ["MASS-ULW", "ULW-LOOP"]});
        assert_eq!(
            extract_keywords_from_doc(&v_items, 4),
            vec!["MASS-ULW", "ULW-LOOP"]
        );
        let v_csv = serde_json::json!({"keywords": "ulw-cheat, teammode"});
        assert_eq!(
            extract_keywords_from_doc(&v_csv, 4),
            vec!["ULW-CHEAT", "TEAMMODE"]
        );
        assert!(ts_within_ttl(&serde_json::json!({"ts": 1000.0}), 1200.0));
        assert!(!ts_within_ttl(&serde_json::json!({"ts": 1000.0}), 5000.0));
        assert!(!ts_within_ttl(&serde_json::json!({"ts": 5000.0}), 1000.0));
    }

    #[test]
    fn load_omo_summary_reads_capabilities_and_active_keyword_fallback() -> std::io::Result<()> {
        let cid = format!("rust-omo-sum-{}", std::process::id());
        let dir = surface_base().join(sha256_prefix(&cid, 24));
        fs::create_dir_all(&dir)?;
        let cap_p = dir.join("capabilities_memory.json");
        let ak_p = dir.join("active_keyword.json");
        fs::write(
            &cap_p,
            format!(
                r#"{{"schemaVersion":1,"conv_id":"{cid}","seq":3,"modes":{{"keywords":["MASS-ULW","ULW-LOOP"],"armed":true,"goal_loop":"running","compound_mode":"mass-ulw-loop"}},"memfs":{{"head_sha":"abc1234","system_tokens_est":420,"kibitz":{{"surfaced_count":2}}}},"capabilities":{{"by_role":{{"skill_catalog":{{"connected":true}},"knowledge_base":{{"connected":false}},"rogue_role":{{"connected":true}}}}}}}}"#
            ),
        )?;
        let s1 = load_omo_summary(&cid, 2000.0);
        assert_eq!(
            s1.as_ref()
                .and_then(|v| v.get("seq"))
                .and_then(Value::as_u64),
            Some(3)
        );
        assert_eq!(
            s1.as_ref()
                .and_then(|v| v.get("active_cap_roles"))
                .and_then(Value::as_array)
                .map(Vec::len),
            Some(1)
        );
        assert_eq!(
            s1.as_ref()
                .and_then(|v| v.get("compound_mode"))
                .and_then(Value::as_str),
            Some("mass-ulw-loop")
        );
        assert_eq!(
            s1.as_ref()
                .and_then(|v| v.get("kibitz_count"))
                .and_then(Value::as_u64),
            Some(2)
        );
        fs::remove_file(&cap_p)?;
        fs::write(
            &ak_p,
            r#"{"keywords":"ULW-CHEAT","items":["ULW-CHEAT"],"armed":false,"goal_loop":"none","compound_mode":"","ts":1900.0}"#,
        )?;
        let s2 = load_omo_summary(&cid, 2000.0);
        assert_eq!(
            s2.as_ref()
                .and_then(|v| v.get("keywords"))
                .and_then(Value::as_array)
                .map(Vec::len),
            Some(1)
        );
        assert!(load_omo_summary(&cid, 9999.0).is_none());
        fs::write(
            &ak_p,
            r#"{"convId":"OTHER","keywords":"ULW-CHEAT","items":["ULW-CHEAT"],"ts":1900.0}"#,
        )?;
        assert!(load_active_keywords(&cid, 2000.0).is_empty());
        assert!(load_omo_summary(&cid, 2000.0).is_none());
        fs::write(
            &ak_p,
            r#"{"convId":null,"keywords":"ULW-CHEAT","items":["ULW-CHEAT"],"ts":1900.0}"#,
        )?;
        assert!(load_active_keywords(&cid, 2000.0).is_empty());
        assert!(load_omo_summary(&cid, 2000.0).is_none());
        fs::remove_dir_all(&dir)?;
        Ok(())
    }

    #[test]
    fn format_gui_bridge_chip_matches_python_cache_schema_and_skew() -> std::io::Result<()> {
        let dir = std::env::temp_dir().join(format!("rust-gui-chip-{}", std::process::id()));
        fs::create_dir_all(&dir)?;
        let bp = dir.join("gui-bridge-state.json");
        let hp = dir.join("agy-hub-state.json");
        let now = 100_000.0;
        fs::write(
            &bp,
            r#"{"ts":99950.0,"sharedServer":"auto-start","remoteControlRunning":true,"serverSkew":false}"#,
        )?;
        let c1 = format_gui_bridge_chip_from_paths(&bp, &hp, now).unwrap_or_default();
        assert!(c1.contains("⇄ gui") && !c1.contains("⚠skew"));
        fs::write(
            &bp,
            r#"{"ts":99950.0,"sharedServer":"auto-start","remoteControlRunning":true,"serverSkew":true}"#,
        )?;
        let c2 = format_gui_bridge_chip_from_paths(&bp, &hp, now).unwrap_or_default();
        assert!(c2.contains("⇄ gui") && c2.contains("⚠skew"));
        fs::write(
            &hp,
            format!(r#"{{"pid":{},"port":4400}}"#, std::process::id()),
        )?;
        let c3 = format_gui_bridge_chip_from_paths(&bp, &hp, now).unwrap_or_default();
        assert!(c3.contains("⇄ gui") && c3.contains("hub:4400") && c3.contains("⚠skew"));
        fs::write(
            &bp,
            r#"{"ts":100.0,"sharedServer":"auto-start","remoteControlRunning":true,"serverSkew":true}"#,
        )?;
        let c4 = format_gui_bridge_chip_from_paths(&bp, &hp, now).unwrap_or_default();
        assert!(c4.contains("◈ hub:4400") && !c4.contains("⇄ gui") && !c4.contains("⚠skew"));
        fs::remove_dir_all(&dir)?;
        Ok(())
    }

    #[test]
    fn format_plugin_update_chip_matches_python_running_and_outdated() -> std::io::Result<()> {
        let dir = std::env::temp_dir().join(format!("rust-upd-chip-{}", std::process::id()));
        fs::create_dir_all(&dir)?;
        let ap = dir.join("plugin-auto-update.json");
        let ck = dir.join("plugin-update-state.json");
        let pj = dir.join("plugin.json");
        let now = 200_000.0;
        fs::write(&pj, r#"{"version":"4.7.0"}"#)?;
        fs::write(&ck, r#"{"ts":199950,"target":"4.8.0"}"#)?;
        let c_out = format_plugin_update_chip_from_paths(&ap, &ck, &pj, now).unwrap_or_default();
        assert!(c_out.contains("↑v4.8.0"));
        fs::write(
            &ap,
            format!(
                r#"{{"ts":199990,"pid":{},"status":"running","target":"4.8.0"}}"#,
                std::process::id()
            ),
        )?;
        let c_run = format_plugin_update_chip_from_paths(&ap, &ck, &pj, now).unwrap_or_default();
        assert!(c_run.contains("↻ v4.8.0"));
        fs::write(
            &ap,
            r#"{"ts":199990,"pid":0,"status":"ok","after":"4.8.0"}"#,
        )?;
        fs::write(&pj, r#"{"version":"4.8.0"}"#)?;
        assert!(format_plugin_update_chip_from_paths(&ap, &ck, &pj, now).is_none());
        // SemVer 2.0.0 strict grammar & arbitrary-precision ordering parity
        assert!(parse_semver("4.9.0-").is_none());
        assert!(parse_semver("4.9.0-rc..1").is_none());
        assert!(parse_semver("4.9.0-rc.010").is_none());
        assert!(parse_semver("04.9.0").is_none());
        assert!(parse_semver("vv4.9.0").is_none());
        assert!(parse_semver(&format!("4.9.0-rc.{}", "9".repeat(300))).is_none());
        assert!(
            parse_semver("18446744073709551617.0.0") > parse_semver("18446744073709551616.0.0")
        );
        assert!(
            parse_semver("4.9.0-rc.100000000000000000000")
                > parse_semver("4.9.0-rc.99999999999999999999")
        );
        fs::write(&pj, r#"{"version":"4.9.0-rc.2"}"#)?;
        fs::write(&ck, r#"{"ts":199950,"target":"4.9.0-rc.10+build.1"}"#)?;
        let c_pre = format_plugin_update_chip_from_paths(&ap, &ck, &pj, now).unwrap_or_default();
        assert!(c_pre.contains("↑v4.9.0-rc.10+build.1"));
        fs::remove_dir_all(&dir)?;
        Ok(())
    }
}

//! Native Rust `OmO` surface, git branch, GUI bridge, memory, and active pipeline chips.

use crate::sha256::sha256_prefix;
use crate::state::surface_base;
use crate::statusline_fmt::{
    CYAN, DIM, DOT_SEP, GREEN, MAGENTA, PIPE_SEP, RED, RESET, YELLOW, cli_dir, fmt_dur, home_dir,
    pack_sections, read_json_file, vis_trunc,
};
use serde_json::Value;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

const KEYWORD_TTL_SECS: f64 = 1800.0;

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

pub fn format_gui_bridge_chip(show_gui: bool, now: f64) -> Option<String> {
    if !show_gui {
        return None;
    }
    let p = cli_dir().join("gui-bridge.json");
    let doc = read_json_file(&p)?;
    if doc.get("active").and_then(Value::as_bool) != Some(true) {
        return None;
    }
    let ts = doc.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
    if ts > 0.0 && (now - ts) > 43_200.0 {
        return None;
    }
    let mode = doc.get("mode").and_then(Value::as_str).unwrap_or("gui");
    Some(format!("{CYAN}GUI:{mode}{RESET}"))
}

pub fn conv_id_from(data: &Value) -> String {
    for k in ["conversation_id", "conversationId", "session_id", "sessionId"] {
        if let Some(s) = data.get(k).and_then(Value::as_str) {
            let t = s.trim();
            if !t.is_empty() {
                return t.to_owned();
            }
        }
    }
    String::new()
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
            if cur.is_dir() && !roots.contains(&cur) && (cur.join(".omo").is_dir() || cur.join(".git").exists() || roots.is_empty()) {
                roots.push(cur.clone());
            }
            if !cur.pop() {
                break;
            }
        }
    }
    roots
}

fn load_active_keywords(conv_id: &str, now: f64) -> Vec<String> {
    if conv_id.is_empty() {
        return Vec::new();
    }
    let p = surface_base()
        .join(sha256_prefix(conv_id, 24))
        .join("active_keyword.json");
    let Some(doc) = read_json_file(&p) else {
        return Vec::new();
    };
    let ts = doc.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
    if ts <= 0.0 || (now - ts) > KEYWORD_TTL_SECS {
        return Vec::new();
    }
    let mut out = Vec::new();
    if let Some(arr) = doc.get("keywords").and_then(Value::as_array) {
        for v in arr.iter().take(3) {
            if let Some(s) = v.as_str() {
                let up = s.trim().to_ascii_uppercase();
                if !up.is_empty() {
                    out.push(up);
                }
            }
        }
    }
    out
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
    let mut kib_txt = String::new();
    if !conv_id.is_empty() {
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
            kib_txt = format!(" {DIM}kibitz:{}{RESET}", surf.len());
        }
    }
    Some(format!("{MAGENTA}mem:{display}{RESET} {DIM}{age}{RESET}{kib_txt}"))
}

fn todo_chip(conv_id: &str, suppress_native_tasks: bool) -> Option<String> {
    if conv_id.is_empty() || suppress_native_tasks {
        return None;
    }
    let p = surface_base()
        .join(sha256_prefix(conv_id, 24))
        .join("todos.json");
    let doc = read_json_file(&p)?;
    let steps = doc.get("steps").and_then(Value::as_array)?;
    if steps.is_empty() {
        return None;
    }
    let done = steps
        .iter()
        .filter(|s| s.get("status").and_then(Value::as_str) == Some("done"))
        .count();
    let total = steps.len();
    let active = steps
        .iter()
        .find(|s| s.get("status").and_then(Value::as_str) == Some("in_progress"))
        .and_then(|s| s.get("title").and_then(Value::as_str))
        .map(|t| format!(" {DIM}▸ {}{RESET}", vis_trunc(t, 28)))
        .unwrap_or_default();
    Some(format!("{CYAN}todo{RESET} {done}/{total}{active}"))
}

fn active_dag_lines(roots: &[PathBuf], conv_id: &str, avail: usize, pipeline_style: &str) -> Vec<String> {
    if conv_id.is_empty() || pipeline_style == "off" {
        return Vec::new();
    }
    let mut out = Vec::new();
    for root in roots {
        let rdir = root.join(".omo").join("dags").join("runs");
        let Ok(entries) = fs::read_dir(&rdir) else {
            continue;
        };
        for entry in entries.flatten().take(12) {
            let path = entry.path();
            if path.extension().and_then(|e| e.to_str()) != Some("json") {
                continue;
            }
            let Some(doc) = read_json_file(&path) else {
                continue;
            };
            let owner = doc
                .get("conv_id")
                .or_else(|| doc.get("conversation_id"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim();
            if !owner.is_empty() && owner != conv_id {
                continue;
            }
            let status = doc.get("status").and_then(Value::as_str).unwrap_or("running");
            if matches!(status, "completed" | "cancelled") {
                continue;
            }
            let Some(nodes) = doc.get("nodes").and_then(Value::as_object) else {
                continue;
            };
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
            let col = if fail > 0 { RED } else if run > 0 { YELLOW } else { CYAN };
            let glyph = if fail > 0 { "✗" } else if run > 0 { "▶" } else { "◌" };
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

fn active_hc_lane_lines(conv_id: &str, now: f64, avail: usize, show_topology: bool) -> Vec<String> {
    if conv_id.is_empty() || !show_topology {
        return Vec::new();
    }
    let p = surface_base().join("_hc_lanes.json");
    let Some(doc) = read_json_file(&p) else {
        return Vec::new();
    };
    let Some(lanes) = doc.get("lanes").and_then(Value::as_object) else {
        return Vec::new();
    };
    let mut out = Vec::new();
    for (lid, v) in lanes {
        let owner = v.get("conv_id").and_then(Value::as_str).unwrap_or("");
        if owner != conv_id {
            continue;
        }
        let ts = v.get("ts").and_then(Value::as_f64).unwrap_or(0.0);
        if (now - ts) > 1800.0 {
            continue;
        }
        let st = v.get("status").and_then(Value::as_str).unwrap_or("running");
        if matches!(st, "completed" | "done" | "killed") {
            continue;
        }
        let mdl = v
            .get("model")
            .or_else(|| v.get("template"))
            .and_then(Value::as_str)
            .unwrap_or("lane");
        let line = format!("{GREEN}▸{RESET} {CYAN}{lid}{RESET} {DIM}{mdl} · {st}{RESET}");
        out.push(vis_trunc(&line, avail));
        if out.len() >= 3 {
            break;
        }
    }
    out
}

pub fn render_omo_extra(
    data: &Value,
    avail: usize,
    now: f64,
    show_mem: bool,
    pipeline_style: &str,
    show_topology: bool,
    suppress_native_tasks: bool,
) -> Vec<String> {
    let cid = conv_id_from(data);
    let roots = find_roots(data);
    let mut chips: Vec<String> = Vec::new();
    let kws = load_active_keywords(&cid, now);
    if !kws.is_empty() {
        chips.push(format!("{YELLOW}⚡ {}{RESET}", kws.join("·")));
    }
    if let Some(t) = todo_chip(&cid, suppress_native_tasks) {
        chips.push(t);
    }
    if show_mem
        && let Some(m) = memfs_chip(&roots, &cid, now)
    {
        chips.push(m);
    }
    let mut lines = if chips.is_empty() {
        Vec::new()
    } else {
        pack_sections(&[(chips, PIPE_SEP)], avail)
    };
    lines.extend(active_dag_lines(&roots, &cid, avail, pipeline_style));
    lines.extend(active_hc_lane_lines(&cid, now, avail, show_topology));
    let _ = DOT_SEP;
    lines
}

---
name: ultimate-browser
description: "Delegate Ultimate Browsing tasks to an available Codex or Claude hc child lane using the unchanged local omo-ai skill. In AGY, keep browser/web-reader ToS-safe handling when delegation is unavailable. Also handles ultimate-browsing requests."
---

# Ultimate Browser — delegated execution

When this skill is requested, delegate first if an interactive `hc` child lane is available. AGY orchestrates and consumes the worker's report; it must not load the upstream `ultimate-browsing` instructions or run its engine, cloak APIs, cookie extraction, or CAPTCHA bypass itself.

## Delegate

Write the user's concrete task, URLs, expected result, and output paths to a UTF-8 task file. Run the installed launcher with `run_command` (`python` on Windows):

```bash
python3 ~/.gemini/config/plugins/omo-native/scripts/ultimate_browser.py --task-file /absolute/path/task.txt --cwd /absolute/path/workspace
```

The launcher tries installed Codex/Claude CLIs (another worker is tried only if no lane was created), requires `hc`, and uses `execution_mode="hc"`, `fallback="none"`. Optional `--harness codex|claude` selects a specific worker. It passes the path to the unchanged skill in the worker's local `omo-ai` installation, never mounts that source in AGY, and preserves existing lane/model routing. Do not replace it with `omo-native_agents run` defaults: those may fall back to AGY or print mode.

The worker reads the original `SKILL.md` and relevant references, applies its own policies and upstream account/profile boundaries, performs the task, and returns evidence, source provenance, and unresolved challenges. Delegation does not change access permissions or authorize extra actions.

## Handle the result

- A lane receipt is evidence of delegation, not proof the browsing task succeeded. Inspect `ok`, `output`, `error`, `laneAddress`, and first-message/wait state before reporting results.
- If a lane exists but is waiting for input or still working, continue that lane with the existing `hc_wait` / `hc_send` tools; do not launch duplicates. Preserve the lane for follow-up, then clean up only task-owned lanes when done.
- If delegation is unavailable (`delegationUnavailable: true`), use `browser` (`omo-bundle_bsk`, `focused: false`, `bsk_assist` for login/OTP/CAPTCHA) or `web-reader` in AGY. Keep the current ToS-safe limits. If those routes cannot satisfy the task, report the missing prerequisite or remaining challenge.
- Never silently switch the original upstream workflow into an AGY lane, direct print-mode worker, or AGY runtime. Never copy the user's live profile/session into an owned browser.

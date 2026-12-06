#!/usr/bin/env python3
"""SessionStart hook: silent when OmO bundled skills & bsk are ready;
injects a concise diagnostic note only when a dependency is missing.
"""
import json
import os
import shutil
import sys

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"


def has_bsk():
    names = ["bsk.exe", "bsk"] if IS_WIN else ["bsk"]
    for name in names:
        if os.path.isfile(os.path.join(HOME, ".local", "bin", name)):
            return True
        if shutil.which(name):
            return True
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/bsk", "/usr/local/bin/bsk"):
            if os.path.isfile(p):
                return True
    return False


def main():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    try:
        _ = json.load(sys.stdin)
    except Exception:
        pass
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import link_omo_skills
        link_omo_skills.sync_links()
    except Exception:
        pass
    notes = []
    omo_skills = os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai", "plugin", "skills")
    if not os.path.isdir(omo_skills):
        notes.append("OmO bundled skills directory not found (~/.bun/install/global/node_modules/omo-ai/plugin/skills). Install/update `omo-ai` with bun.")
    if not has_bsk():
        notes.append("BrowserSkill CLI (`bsk`) not installed on this machine; run `~/.bun/bin/bun ~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs install --browser=chrome --json` when browser control is needed.")
    if not notes:
        print("{}")
        return
    print(
        json.dumps(
            {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": "[omo-bundle] Environment notice: " + " ".join(notes),
                        }
                    }
                ]
            }
        )
    )


if __name__ == "__main__":
    main()

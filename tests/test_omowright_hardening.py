from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
OMOWRIGHT_RUN = REPO_ROOT / "plugins" / "omo-bundle" / "scripts" / "omowright_run.mjs"


def _find_bun() -> str | None:
    cand = Path.home() / ".bun" / "bin" / "bun"
    if cand.is_file():
        return str(cand)
    return shutil.which("bun")


def test_omowright_runtime_strips_prohibited_apis_and_blocks_cloak_fallback() -> None:
    bun_bin = _find_bun()
    if not bun_bin:
        return

    safe_probe = (
        "const mod = await loadOmowright();"
        "return { hasPipe: typeof omowright.connectPipe, hasBsk: typeof omowright.connectBrowserSkill, "
        "cloakDirect: typeof omowright.connectCloakProfile, cloakLoaded: typeof mod.omowright.connectCloakProfile, "
        "captchaLoaded: typeof mod.omowright.createCaptcha, cookiesLoaded: typeof mod.omowright.injectCookies, "
        "joinedCloak: typeof omowright['con' + 'nectCloakProfile'] };"
    )
    ok_proc = subprocess.run([bun_bin, str(OMOWRIGHT_RUN), "eval", safe_probe], capture_output=True, text=True, timeout=20)
    assert ok_proc.returncode == 0, ok_proc.stderr
    payload = json.loads(ok_proc.stdout)
    assert payload["hasPipe"] == "function"
    assert payload["hasBsk"] == "function"
    assert payload["cloakDirect"] == "undefined"
    assert payload["cloakLoaded"] == "undefined"
    assert payload["captchaLoaded"] == "undefined"
    assert payload["cookiesLoaded"] == "undefined"
    assert payload["joinedCloak"] == "undefined"

    for blocked_expr in (
        "await omowright.connectCloakProfile();",
        "await omowright.connectBrowser({ allow: ['cloak'] });",
        "await omowright.connectBrowser({ prefer: 'cloak' });",
        "await import('/tmp/omowright/index.js');",
    ):
        bad_proc = subprocess.run([bun_bin, str(OMOWRIGHT_RUN), "eval", blocked_expr], capture_output=True, text=True, timeout=20)
        assert bad_proc.returncode != 0

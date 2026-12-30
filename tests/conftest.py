from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import omo_effective_models  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_omo_builtin_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", str(tmp_path / "missing-omo-ai"))
    monkeypatch.delenv("AGY_OMO_ERROR_LOG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_DISABLE_ERROR_LOG", raising=False)
    cache = getattr(omo_effective_models, "_CACHE", None)
    if isinstance(cache, dict):
        cache.clear()

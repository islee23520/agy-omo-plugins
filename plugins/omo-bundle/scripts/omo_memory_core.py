#!/usr/bin/env python3
"""OmO native git-backed memory core facade for Antigravity (`agy`)."""
from __future__ import annotations

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from omo_memory_git import (  # noqa: E402, F401
    DEFAULT_MAX_EXT_BYTES,
    DEFAULT_MAX_SYSTEM_BYTES,
    HOME,
    IS_WIN,
    MAX_READ_BYTES,
    SECRET_PATTERNS,
    MemoryError,
    RepoWriteLock,
    check_no_secrets,
    compute_agent_ids,
    find_git_root,
    git_commit_args as _git_commit_args,
    git_files_at_head as _git_files_at_head,
    git_run as _git,
    git_show as _git_show,
    head_sha,
    list_durable_identities,
    memory_root,
    resolve_identity,
    safe_rel_path,
)
from omo_memory_mutations import (  # noqa: E402, F401
    _handle_agreements,
    ensure_initialized as _ensure_initialized,
    init_repo,
    mutate_memory,
)
from omo_memory_notes import (  # noqa: E402, F401
    ID_LINE_RE,
    REL_RE,
    atomic_replace,
    atomic_write_json,
    memory_status,
    people_info,
    quick_memory_counts,
    read_note,
    search_notes,
)
from omo_memory_projection import (  # noqa: E402, F401
    BOUNDARIES_SEED,
    DISCIPLINE_SEED,
    EXPIRED_FM_KEYS,
    FM_RE,
    HUMAN_SEED,
    PERSONA_SEED,
    REMINDER_TEXT,
    SELF_AWARE_SEED,
    git_show_many as _git_show_many,
    is_expired as _is_expired,
    parse_frontmatter,
    render_projection,
    replace_or_insert_description as _replace_or_insert_description,
)

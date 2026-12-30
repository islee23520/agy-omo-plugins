#!/usr/bin/env python3
"""MCP tool schemas for `omo-bundle_omo-memory`."""

MEMORY_TOOLS = [
    {
        "name": "omo_memory",
        "description": (
            "Edit or initialize OmO's persistent git-backed memory blocks (`~/.omo/memory/agents/<agentId>/repo/`) "
            "with automatic local git commit. Supports `init`, `create`, `str_replace`, `insert`, "
            "`delete`, `rename`, `update_description`, `agreements`, and `log`. Never store secrets/tokens here."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "enum": ["create", "str_replace", "insert", "delete", "rename", "update_description", "init", "agreements", "log"],
                },
                "reason": {"type": "string"},
                "file_path": {"type": "string"},
                "old_path": {"type": "string"},
                "new_path": {"type": "string"},
                "old_string": {"type": "string"},
                "new_string": {"type": "string"},
                "insert_line": {"type": "integer"},
                "insert_text": {"type": "string"},
                "description": {"type": "string"},
                "file_text": {"type": "string"},
                "source": {"type": "string", "enum": ["user", "agent", "inferred"]},
                "user_quote": {"type": "string"},
                "agreements_action": {"type": "string", "enum": ["list", "add", "ack", "drop"]},
                "applies": {"type": "string", "enum": ["global", "project"]},
                "text": {"type": "string"},
                "agreement_id": {"type": "string"},
                "expected_sha256": {"type": "string", "description": "Optional optimistic-concurrency SHA-256 (full or >=8 hex prefix) from omo_memory_read; mutation fails closed if note changed."},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "omo_memory_read",
        "description": "Read a markdown note from OmO's native memory repository by relative path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "omo_memory_search",
        "description": "Search OmO's native memory notes across paths, YAML descriptions, and bodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "all_agents": {"type": "boolean"},
                "limit": {"type": "integer"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "omo_memory_people",
        "description": "List people cards & relationship graph in OmO native memory, or inspect a specific person.",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}, "cwd": {"type": "string"}, "agent_id": {"type": "string"}},
        },
    },
    {
        "name": "omo_memory_status",
        "description": "Inspect the resolved OmO agent identity, HEAD commit, token footprint, dirty files, and all local repos.",
        "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}, "agent_id": {"type": "string"}}},
    },
    {
        "name": "omo_memory_record_fact",
        "description": "Record a dated durable fact (`project` -> `notes/facts/YYYY-MM.md` or `person` -> `system/human.md` / `people/<slug>/`) with secret guard and git commit.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "enum": ["project", "person"]},
                "text": {"type": "string"},
                "date": {"type": "string"},
                "source": {"type": "string", "enum": ["user", "agent", "inferred"]},
                "user_quote": {"type": "string"},
                "person": {"type": "object"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["scope", "text"],
        },
    },
    {
        "name": "omo_memory_record_agreement",
        "description": "Create or reaffirm an agent working agreement in `system/agreements.md` (`facts` persona `record_agreement` native binding).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["new", "reaffirm"]},
                "text": {"type": "string"},
                "agreement_id": {"type": "string"},
                "applies": {"type": "string", "enum": ["global", "project"]},
                "date": {"type": "string"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "omo_memory_prepare_run",
        "description": "Materialize `$TRANSCRIPT_PATH`, `$AUDIT_PATH`, `$SYSTEM_TOKENS_PATH`, `$DREAM_POLICY_PATH`, and `personaContext` before invoking `dream`, `reflection`, `facts`, or `kibitzer`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "persona": {"type": "string", "enum": ["dream", "reflection", "facts", "kibitzer"]},
                "transcript_path": {"type": "string"},
                "recent_sessions": {"type": "integer"},
                "conversation_ids": {"type": "array", "items": {"type": "string"}},
                "target_doc": {"type": "string"},
                "focus": {"type": "string"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["persona"],
        },
    },
    {
        "name": "omo_memory_nudge",
        "description": "Kibitzer read-only nudge tool: queue a single-line factual observation (<=200 chars, non-system/) for the primary session's next turn as `<recalled-memory>`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "hint": {"type": "string"},
                "session_id": {"type": "string"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["path", "hint"],
        },
    },
    {
        "name": "omo_memory_admin",
        "description": (
            "Run OmO 5.1.101 memory admin actions (`doctor`, `adopt`, `unlock`, `memfs_diff`, `memfs_tokens`, "
            "`memfs_backup`, `memfs_restore`, `memfs_reset`, `memfs_repair`, `memfs_sync`, `repo_status`, "
            "`repo_set`, `repo_unset`, `repo_push`, `recompile`, `sleeptime`, `facts_status`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "doctor", "adopt", "unlock", "memfs_diff", "memfs_tokens", "memfs_backup",
                        "memfs_restore", "memfs_reset", "memfs_repair", "memfs_sync", "repo_status",
                        "repo_set", "repo_unset", "repo_push", "recompile", "sleeptime", "facts_status",
                    ],
                },
                "fix": {"type": "boolean"},
                "force": {"type": "boolean"},
                "lock_path": {"type": "string"},
                "backup_name": {"type": "string"},
                "url": {"type": "string"},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["action"],
        },
    },
]

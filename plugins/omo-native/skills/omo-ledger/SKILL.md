---
name: omo-ledger
description: "Reads, inspects, binds, and appends OmO workspace ledgers under `.omo/` (`.omo/boulder.json` v1/v2, `.omo/ulw-execute/ledger.jsonl`, and `.omo/ulw-loop/*` sessions). Use when resuming previous OmO work, inspecting progress/evidence, binding the current `agy` conversation to a Boulder plan, or recording `ulw-execute` ledger entries."
---

# omo-ledger (`.omo/` Ledger & Boulder Integration)

Use `~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py` and `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py` to inspect and continue existing `.omo/` state without corrupting OmO schemas.

## 1. Inspect Existing OmO Work (Read-Only)

```sh
# Inspect .omo/boulder.json (v1 & v2) and live plan checkbox counts
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py boulder-status

# Stream the tail of .omo/ulw-execute/ledger.jsonl (optionally filtered by --plan)
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py execute-tail --limit 20

# List all .omo/ulw-loop/ sessions (both goals.json and wave-ledger formats)
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py loop-sessions

# Inspect a specific OmO ulw-loop session's goals & ledger tail
python3 -I ~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py status --session <session-id>
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py loop-tail --session <session-id> --limit 20
```

*(On Windows, replace `python3 -I ~/.gemini/...` with `python -I "%USERPROFILE%\.gemini\..."`.)*

## 2. Bind / Resume Boulder in `agy`

`omo-native`'s `hook_stop.py` only auto-continues a Boulder work that is explicitly bound to the active `agy` `conversationId` (so unrelated `senpi:` sessions never hijack other conversations):

```sh
# Bind current agy conversation to a boulder work (preserves existing senpi: entries)
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py boulder-bind \
  --work-id <work_id> --session "agy:<conversationId>"

# Unbind when handing off or pausing
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py boulder-unbind \
  --work-id <work_id> --session "agy:<conversationId>"
```

## 3. Record `ulw-execute` Evidence

```sh
python3 -I ~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py execute-append \
  --event task-completed \
  --plan .omo/plans/<plan>.md \
  --task "<task-id>" \
  --session "agy:<conversationId>" \
  --commands-json '["pytest tests/test_foo.py"]' \
  --artifact .omo/evidence/task-1.txt \
  --adversarial-json '{"stale_state":"re-ran after final commit"}' \
  --cleanup-json '["temp dir removed"]'
```

`execute-append` validates that `--artifact` exists on disk before appending to `.omo/ulw-execute/ledger.jsonl`.

---
name: omo-ledger
description: "Reads, inspects, binds, and appends OmO workspace ledgers under `.omo/` (`.omo/boulder.json` v1/v2, `.omo/ulw-execute/ledger.jsonl`, and `.omo/ulw-loop/*` sessions). Use when resuming previous OmO work, inspecting progress/evidence, binding the current `agy` conversation to a Boulder plan, or recording `ulw-execute` ledger entries."
---

# omo-ledger (`.omo/` Ledger & Boulder Integration)

Use `agy-omo ledger` and `agy-omo loop` (`omo_ledger.py` / `ulw_loop.py`) to inspect and continue existing `.omo/` state without corrupting OmO schemas.

## 1. Inspect Existing OmO Work (Read-Only)

```sh
# Inspect .omo/boulder.json (v1 & v2) and live plan checkbox counts
agy-omo ledger boulder-status

# Stream the tail of .omo/ulw-execute/ledger.jsonl (optionally filtered by --plan)
agy-omo ledger execute-tail --limit 20

# List all .omo/ulw-loop/ sessions (both goals.json and wave-ledger formats)
agy-omo ledger loop-sessions

# Inspect a specific OmO ulw-loop session's goals & ledger tail
agy-omo loop status --session <session-id>
agy-omo ledger loop-tail --session <session-id> --limit 20
```

## 2. Bind / Resume Boulder in `agy`

`omo-native`'s `hook_stop.py` only auto-continues a Boulder work that is explicitly bound to the active `agy` `conversationId` (so unrelated `senpi:` sessions never hijack other conversations):

```sh
# Bind current agy conversation to a boulder work (preserves existing senpi: entries)
agy-omo ledger boulder-bind \
  --work-id <work_id> --session "agy:<conversationId>"

# Unbind when handing off or pausing
agy-omo ledger boulder-unbind \
  --work-id <work_id> --session "agy:<conversationId>"
```

## 3. Record `ulw-execute` Evidence

```sh
agy-omo ledger execute-append \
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

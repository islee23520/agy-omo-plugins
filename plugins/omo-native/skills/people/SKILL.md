---
name: people
description: "Inspect OmO memory people cards, aliases, and relationship notes, or update a person record."
---

# `/people` — People Roster and Relationship Graph

1. Call `omo_memory_people(name=...)` via `omo-bundle_omo-memory` (omit `name` to list all people cards and relationships, or pass `name` to inspect one person).
2. If the user asks to record a durable fact about a person, use `omo_memory_record_fact(scope="person", text=..., person={"name": ...}, source="user")`.

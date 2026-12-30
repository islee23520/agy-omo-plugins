---
name: visualize
description: "Build self-contained offline HTML charts, diagrams, and dashboards via generative_ui, omo-native_visualize, and runtime-discovered local audit tools."
---

<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Visualize — Self-Contained Inline HTML, Data Visuals & Dashboards

Create clear, self-contained HTML visuals (charts, comparisons, diagrams, dashboards) when a visual reads faster than prose. Pair `data-scientist` for source-accurate numbers, `frontend` for layout/a11y, and any **runtime-discovered local skill-catalog or design-audit MCP** surfaced by `[omo-native runtime-capabilities]` when present in the user's environment.

## Native Antigravity Loop

1. **Compute real data first (`data-scientist`)**: Query the source via `agy-omo query` (DuckDB), SQLite, or Python so every figure traces directly back to data. Never invent vanity numbers.
2. **Consult runtime-discovered design capabilities (when present locally)**:
   - Before coding non-trivial dashboards, decks, or brand visuals, check any local `skill_catalog` or `design_audit` MCP surfaced at runtime for project-specific design contracts, rubrics, or guidelines.
3. **Build one self-contained HTML page**:
   - **Zero external network calls**: Inline all CSS, SVG, and JS (no CDN scripts, external fonts, or remote assets).
   - **Theme-aware tokens**: Declare `:root { color-scheme: light dark; }` and use semantic CSS variables with `light-dark(...)` fallbacks so both light and dark modes stay legible and high-contrast.
   - **Readable without hover or scripts**: Put findings in the title, labels directly on bars/points or inside an accessible `<details>` data table, and `role="img"` + `aria-label` on chart containers.
   - **Responsive & crisp**: Fixed pixel heights on chart containers, HTML/SVG labels that never clip at `390px` width, tabular numbers (`font-variant-numeric: tabular-nums`), and explicit empty/error states.
   - **Traceable**: Include a compact muted footer noting data window, source query, and caveats.
4. **Lint, render & verify**:
   - Always pass `omo-native_visualize.visualize_lint` (zero external network URLs or broken markup) and render via `omo-native_visualize.visualize_render` (or Antigravity App `generative_ui`).
   - Open via `omo-native_visualize.visualize_open` or `browser` (`omo-bundle_bsk`) — and run any runtime-discovered local `design_audit` MCP checks when available — verifying **light + dark themes**, **desktop + 390px mobile widths**, and clean console output.
5. **Present concisely**: Show or link the verified page and summarize only insights not already obvious in the visual.

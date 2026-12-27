---
schemaVersion: design-md-v1
name: "Antigravity Pure-TUI Statusline & Cockpit"
aesthetic: "Restrained, architectural pure-TUI terminal instrument — crisp Unicode box geometry, strict cell alignment across 80x24..120x36 viewports, calm semantic ANSI hierarchy, and zero-friction keyboard ergonomics."
profile: "tui-cli-app"
platform: "terminal-tui"
spacing_base_px: 8
colors:
  - "#0E1116"
  - "#E6EDF3"
  - "#39C5CF"
  - "#30363D"
fonts:
  - "IBM Plex Mono"
  - "JetBrains Mono"
forbidden:
  - "TUI OVERFLOW / BROKEN WRAP: Any rendered line exceeding terminal columns (accounting for CJK full-width glyphs) or wrapping keybinding/status bars mid-word is an immediate FAIL."
  - "WEB BLOAT IN CLI PLUGIN: Statusline and cockpit belong strictly in the terminal TUI; never embed browser HTTP servers or duplicate web orchestration panels inside the CLI plugin."
  - "UNMOTIVATED ANSI NOISE: Avoid rainbow/neon clutter on structural chrome; reserve color strictly for focus, active state, health, and errors, with full NO_COLOR / TERM=dumb degradation."
---

# Antigravity Pure-TUI Statusline & Cockpit

## Aesthetic Direction
Restrained, architectural pure-TUI terminal instrument. Every frame locks cleanly to terminal width and height (`80×24` through `120×36+`), renders the live statusline preview at exact inner cell width, and exposes full interactive keyboard control across Overview, Pipeline, and Settings tabs without leaving the terminal.

## Structural & Terminal Rules
- **Exact Cell Width**: Every box border (`╭─╮│╰╯├─┤`), tab bar, preview line, inspector row, and keybinding footer enforces `vis_width(line) <= min(cols, 120)` with CJK/East-Asian width accounting.
- **Height Discipline**: Scrollable windowing on Pipeline and Settings tabs guarantees zero vertical overflow on `80×24` viewports.
- **Zero-Flicker Redraw**: Interactive 25-FPS loop diffs rendered frames before writing to stdout and degrades cleanly under `NO_COLOR=1` / `TERM=dumb`.
- **Keyboard-First Ergonomics**: `1/2/3`, `Tab`, `←/→` (`h/l`) switch tabs; `↑/↓` (`j/k`) move cursor; `Enter`/`Space` pins focus (Pipeline) or toggles/cycles settings (Settings); context-aware keybinding footer adapts cleanly to narrow (`80`) and wide (`120`) terminals.

---
name: visual-qa
description: "Runs structured visual QA across web, HTML report, and terminal UI surfaces using native `/browser`, standalone MIT `omo-bundle_bsk`, and `multimodal-looker` screenshot inspection: paired light/dark and desktop/mobile captures, console/network audit, and per-item PASS/FAIL verdict."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Visual QA (Paired Viewport/Theme Evidence & PASS/FAIL Audit)

Never declare a UI, webpage, diagram, or styled HTML report "looks good" from code alone. Capture real rendered evidence across viewports and color schemes, inspect every capture visually, and issue an objective per-item PASS/FAIL verdict.

## 1. Choose Capture Surface
- **Local dev server / standalone HTML / quick DevTools audit**: Use Antigravity's native `/browser` (App built-in browser / CLI Chrome DevTools MCP) or `omo-native_visualize` (`visualize_lint` + `visualize_render`).
- **Signed-in web apps or live Chrome/Edge/Firefox tabs**: Use the `browser` skill (`omo-bundle_bsk` MCP: `bsk_session` with `focused: false`, `bsk_page`, `bsk_inspect` `screenshot`, `bsk_debug`; stop session when done).
- **Never** bypass login/CAPTCHA gates — call `bsk_assist` (`request_help`) for human handoff if authentication is required.

## 2. Capture Matrix (Paired Coverage)
Capture screenshots for all applicable combinations of the real rendered surface:
- **Viewports**: Desktop (`1440x900` or `1280x800`) AND Mobile (`375x812`) for responsive web surfaces.
- **Themes**: Light mode AND Dark mode (whenever the surface supports theming or `prefers-color-scheme`).
- **Key States**: Default loaded state plus critical interactive states (open modal/drawer, form validation error, empty/loading state, active tab/filter).
- **Runtime Diagnostics**: Collect console errors, uncaught page errors, failed network requests (`4xx`/`5xx`), and broken images/fonts via `bsk_debug` or native `/browser` DevTools.

## 3. Visual Inspection via `multimodal-looker`
Pass captured screenshots to `multimodal-looker` (context-firewall visual inspector) with the checklist below so findings come from actual rendered pixels, not wishful assumptions.

## 4. Design & Ergonomics Checklist (Per-Item PASS / FAIL)
1. **Layout & Overflow**: Zero unintended horizontal scrollbars, zero clipped text/cards, zero overlapping elements at desktop and mobile widths.
2. **Visual Hierarchy & Spacing**: Clear focal point, balanced whitespace, consistent alignment and baseline rhythm, readable line lengths.
3. **Typography & Legibility**: No tiny unreadable labels, broken webfont fallbacks, cramped line-height, or colliding numbers/axes.
4. **Contrast & Color Semantics**: Strong text/background contrast in both light and dark modes (`>= 4.5:1` body, `>= 3:1` UI/large text); status indicators distinguishable without color alone.
5. **Interactive Affordances & States**: Buttons, links, inputs, and focus rings look clickable/active; hover/selected/disabled/error states are visually clear.
6. **Console & Asset Hygiene**: Zero console errors, zero broken SVGs/images, zero failed asset loads.

## 5. Verdict & Remediation
- Present a concise table with each checklist item, its `PASS` / `FAIL` / `N/A` status, exact viewport/theme where any defect appeared, and screenshot file path.
- Fix every `FAIL`, re-capture the exact failing viewport/theme, and verify visually until all applicable items report `PASS`.

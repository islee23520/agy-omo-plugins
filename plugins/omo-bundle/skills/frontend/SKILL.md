---
name: frontend
description: "Builds, styles, and refines HTML, CSS, SVG, web UI, dashboards, interactive components, printable HTML reports, and diagrams. Pairs native `generative_ui` (App) and `omo-native_visualize` MCP (offline self-contained HTML) with responsive layout, typography, contrast, and accessibility rigor."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Frontend & Visual Craft

Build cohesive, intentional, responsive web interfaces, components, SVG diagrams, and standalone HTML artifacts. Pair Antigravity's native `generative_ui` (when rendering inline/side-panel widgets in the App) with `omo-native_visualize` (`visualize_lint`, `visualize_render`, `visualize_open`) for self-contained offline HTML reports and previews.

## 1. Establish Visual Direction Before Coding
- Match the host project's existing design system first (CSS variables, design tokens, Tailwind/PostCSS config, component primitives, icon library, font stack).
- When starting greenfield, define a deliberate token sheet upfront in `:root`:
  - **Surface & Ink**: primary/elevated/muted backgrounds, high-contrast foreground (`>= 4.5:1` for body text, `>= 3:1` for large text and UI controls), subtle hairline borders.
  - **Typography**: clear hierarchy (display, heading, body, tabular monospace for numbers/code), comfortable measure (`55–72ch` for prose), consistent line-height (`1.45–1.6` body, `1.15–1.25` headings).
  - **Spacing & Rhythm**: stick to a single 4px/8px scale; use whitespace for grouping rather than heavy nested card borders.
  - **Color Discipline**: one primary accent, semantic status colors (`success`, `warning`, `danger`, `info`) never conveyed by color alone (pair with text or icon).
  - **Dark & Light Themes**: support `@media (prefers-color-scheme: dark)` or explicit theme tokens cleanly without broken shadows or low-contrast muted text.

## 2. Layout, Responsiveness & Accessibility
- **Intrinsic CSS Layout**: Prefer CSS Grid and Flexbox (`minmax()`, `clamp()`, container queries) over brittle fixed pixel widths or absolute positioning.
- **No Overflow or Clipping**: Verify zero horizontal scroll at `375px` mobile and `1440px` desktop; apply `min-width: 0` on flex/grid children that contain long strings or code blocks.
- **Semantic HTML & Keyboard Support**: Use real `<button>`, `<a>`, `<nav>`, `<main>`, `<label>`, and `<table>` elements. Preserve visible `:focus-visible` rings, keyboard navigation, `aria-label` on icon-only buttons, and `prefers-reduced-motion` fallbacks for animations.
- **Interactive States**: Design default, hover, focus-visible, active, disabled, loading (skeleton/spinner), empty, and error states intentionally.

## 3. Standalone HTML & SVG Artifacts (`omo-native_visualize`)
- Keep offline HTML pages 100% self-contained (inline CSS/JS, system font stacks, crisp inline SVG graphics with explicit `viewBox`).
- Run `omo-native_visualize` `visualize_lint` before rendering to catch broken markup, missing accessibility metadata, or external CDN leaks, then render/open with `visualize_render` / `visualize_open`.

## 4. Visual Verification (Never Ship Blind)
- Always inspect the rendered output on the real surface (`visual-qa` skill: native `/browser` or `omo-bundle_bsk` screenshots at desktop and mobile viewports in light and dark modes, reviewed via `multimodal-looker`).
- Check console errors, broken images/fonts, layout shifts, clipped labels, and overlapping elements before declaring the UI complete.

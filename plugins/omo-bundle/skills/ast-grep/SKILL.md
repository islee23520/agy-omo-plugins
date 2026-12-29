---
name: ast-grep
description: "Searches, scans, and rewrites source code by syntax tree (AST) shape via the standalone MIT `omo-bundle_ast-grep` MCP server (`search`, `rewrite`, `scan`). Use for structural queries, multi-file codemods, and YAML lint rules; use `rg` for plain strings, comments, or filenames."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# AST-Grep (`omo-bundle_ast-grep` MCP)

Use `omo-bundle_ast-grep` (a clean-room stdio MCP wrapper around the MIT-licensed `ast-grep` CLI) whenever you need syntax-aware code search, structural refactoring, or YAML-rule scanning across supported languages.

## When to Use `ast-grep` vs `rg`

| Need | Preferred Tool |
|---|---|
| Literal strings, comments, config keys, filenames, logs | `rg` (`run_command`) |
| Call shapes, imports, decorators, type annotations, JSX tags, control-flow patterns | `omo-bundle_ast-grep` `search` |
| Safe structural multi-file codemods preserving formatting & bindings | `omo-bundle_ast-grep` `rewrite` |
| Multi-condition lint/audit rules (`all`, `any`, `not`, `inside`, `has`) | `omo-bundle_ast-grep` `scan` |

## MCP Tools & Parameters

### 1. `search` — Structural Pattern Discovery
- Required: `pattern` (AST snippet with metavariables), `lang` (e.g., `python`, `typescript`, `tsx`, `javascript`, `rust`, `go`, `java`, `c`, `cpp`).
- Optional: `path` (default `.`), `paths` (string array), `maxMatches` (default `50`, max `500`).
- Metavariable rules:
  - `$NAME`: matches one single AST node (identifier, expression, literal).
  - `$$$ARGS`: matches zero or more sibling nodes (argument lists, statements, parameters).
  - `$_`: anonymous wildcard (matches without capturing/enforcing equality across occurrences).
  - Reusing `$X` in the same pattern enforces structural equality (e.g., `$X == $X`).

### 2. `rewrite` — Preview-First Structural Codemods
- Required: `pattern`, `rewrite`, `lang`.
- Optional: `path` / `paths`, `apply` (`false` by default — dry-run preview), `maxMatches` (default `50`, max `500`).
- **Mandatory workflow**:
  1. Always run `rewrite` with `apply: false` first and inspect every matched hunk.
  2. Narrow `path`/`paths` or tighten the pattern if unintended call sites match.
  3. Re-run with `apply: true` only after verifying the preview.
  4. Review `git diff` and run tests/linters/LSP diagnostics on all modified files.

### 3. `scan` — Composite YAML Rules
- Provide either `ruleFile` (path to a YAML file) or `inlineRules` (YAML text up to 64 KiB; mutually exclusive).
- Optional: `path` / `paths`, `apply` (default `false`), `maxMatches`.
- Ideal when a pattern needs relational constraints (`inside`, `has`, `follows`, `precedes`, `not`, `regex`, `kind`) or auto-fix templates (`fix:`).

```yaml
id: no-bare-except
language: python
rule:
  pattern: |
    try:
      $$$BODY
    except:
      $$$HANDLER
```

## Troubleshooting & Installation

- If a pattern returns zero matches, confirm `lang` matches the file dialect (`tsx` vs `typescript`) and that the snippet parses as a valid standalone AST node in that language.
- If `ast-grep` is missing on the host, install the official MIT binary:
  - macOS: `brew install ast-grep`
  - Cargo (cross-OS): `cargo install ast-grep --locked`
  - npm/Bun: `npm i -g @ast-grep/cli`
- After large rewrites, verify syntax and semantics with `omo-native_lsp` diagnostics and the project test suite.

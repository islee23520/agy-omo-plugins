---
name: lsp-setup
description: "Installs, configures, and troubleshoots language server integration for `omo-native_lsp` using the pinned MIT `blackwell-systems/agent-lsp` binary (`agy-omo lsp install|doctor`) and system language servers (pyright, rust-analyzer, typescript-language-server, gopls, clangd). Use when diagnostics, references, or rename tools need setup."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# LSP Setup (`omo-native_lsp` + MIT `blackwell-systems/agent-lsp`)

Configure semantic code intelligence (diagnostics, go-to-definition, references, symbols, rename, format) for Antigravity via the standalone MIT `blackwell-systems/agent-lsp` MCP engine and system language servers.

## 1. Check Current LSP Readiness

Run the diagnostic report first:

```bash
agy-omo lsp doctor
```

This reports:
- Detected platform/arch (`darwin-arm64`, `darwin-x64`, `linux-x64`, `linux-arm64`, `win32-x64`, `win32-arm64`).
- Whether the pinned `agent-lsp` binary is installed (`~/.omo/engines/agent-lsp/<host>/` or `PATH` / `AGY_LSP_BIN`).
- Detected system language servers on `PATH` (including `~/.cargo/bin` and `~/go/bin`).

## 2. Install Pinned `agent-lsp` Binary (SHA-256 Verified)

If `agent-lsp` is missing or outdated, install the pinned release directly:

```bash
agy-omo lsp install
# Force re-install or upgrade if needed:
agy-omo lsp install --force
```

- Downloads the official MIT `blackwell-systems/agent-lsp` release archive, verifies its pinned SHA-256 checksum, and installs atomically (with safe rename-aside on Windows if an older server is running).
- Custom binary overrides: set `AGY_LSP_BIN` (path to binary) and optional `AGY_LSP_ARGS` (JSON array or shell-split flags).

## 3. Install Missing Language Servers by Ecosystem

`agent-lsp` delegates language semantics to the standard system LSP server for each language:

| Language | Recommended LSP Server | Standard Install Command |
|---|---|---|
| Python | `basedpyright-langserver` or `pyright-langserver` | `uv tool install basedpyright` or `npm i -g pyright` |
| TypeScript / JavaScript | `typescript-language-server` | `npm i -g typescript typescript-language-server` |
| Rust | `rust-analyzer` | `rustup component add rust-analyzer` |
| Go | `gopls` | `go install golang.org/x/tools/gopls@latest` |
| C / C++ | `clangd` | `brew install llvm` / OS `clangd` package |

## 4. Project Root & Configuration Hygiene
- **Python**: Provide `pyproject.toml` or `pyrightconfig.json` with accurate `venvPath`/`pythonVersion` so imports resolve cleanly.
- **TypeScript**: Ensure `tsconfig.json` (or `jsconfig.json`) exists and dependencies are installed (`node_modules/`).
- **Rust**: Ensure `Cargo.toml` is at workspace root and `cargo metadata` succeeds.
- **Go**: Ensure `go.mod` is present and `go env GOPATH` is on `PATH`.
- **C/C++**: Generate `compile_commands.json` (`cmake -DCMAKE_EXPORT_COMPILE_COMMANDS=ON` or `bear -- make`).

## 5. Verify Live MCP Tools
After installing `agent-lsp` or a language server:
1. Re-run `agy-omo lsp doctor` and confirm both `installed: true` and the target server path are non-null.
2. Reconnect MCP if needed (`/mcp` in `agy`), then test `omo-native_lsp` `status` and `diagnostics` on a real source file in the repository.

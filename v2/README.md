# gameplan-ui (v2)

Tauri v2 desktop shell for the `gameplan` UI. Wraps the Python `gameplan` CLI and SQLite state DB in a native desktop webview built with Rust, React, TypeScript, shadcn/ui, and React Flow.

## Quickstart

```bash
cd v2
pnpm install

# Run the React dev server in a browser (preview mode with mocked Tauri commands)
pnpm dev

# Run the full Tauri desktop shell (Vite + Rust hot reload)
pnpm tauri dev
```

The Rust backend (`src-tauri/`) embeds the React webview, exposes Tauri IPC commands for reading/writing plans, profiles, runs, settings, and OpenSpec changes, and serves a local health endpoint at `GET http://127.0.0.1:14210/health`.

## Packaged build

```bash
cd v2
pnpm install
pnpm tauri build
```

On macOS, output lands at:

```
v2/src-tauri/target/release/bundle/macos/gameplan-ui.app
```

**Note:** Packaged macOS apps launched from Finder get launchd's minimal `PATH` (`/usr/bin:/bin:/usr/sbin:/sbin`). The Rust backend prepends common tool directories automatically (`procenv.rs::augmented_path()`), and you can also set `GAMEPLAN_BIN` or symlink `gameplan` into `~/.local/bin/gameplan`.

Configure repositories shown in the Issues view with `GAMEPLAN_REPOS="owner/repo-a,owner/repo-b"`.

## Testing

```bash
# Frontend tests (Vitest + React Testing Library)
cd v2
pnpm vitest run

# TypeScript typecheck
pnpm exec tsc --noEmit

# Rust backend tests
cd v2/src-tauri
cargo test
```

## Layout

```
v2/
├── package.json              # pnpm + Vite + React + React Flow + Vitest
├── tsconfig.json
├── vite.config.ts
├── index.html
├── src/
│   ├── main.tsx
│   ├── App.tsx
│   ├── components/           # DAG editor, profile editor, command palette, etc.
│   ├── lib/                  # Tauri IPC wrappers and helpers
│   └── routes/               # Editor, Profiles, Runs, Issues, OpenSpec, Settings
└── src-tauri/                # Rust backend
    ├── Cargo.toml
    ├── tauri.conf.json
    ├── build.rs
    └── src/
```

## License

AGPL-3.0

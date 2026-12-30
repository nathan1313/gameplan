# Tasks: v3-dag-drag-to-connect

- [x] 1.1 Read PlanCanvas.tsx; identify onConnect hook point
- [x] 1.2 Wire onConnect to append edges via setEdges
- [x] 1.3 Right-click context menu for edges (delete)
- [x] 1.4 Right-click context menu for nodes (delete)
- [x] 1.5 Save button: wire to save_plan Tauri command
- [x] 1.6 Cycle detection on save (Kahn's algorithm)
- [x] 1.7 save_plan Rust command: read + mutate + write
- [x] 1.8 Vitest cases: onConnect, delete-node, delete-edge, cycle
- [x] 1.9 Cargo tests: save_plan round-trip, cycle warning, malformed YAML
- [x] 1.10 Build green

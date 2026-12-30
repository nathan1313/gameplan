# Tasks: v2-app-nav

## 1. Navigation

- [x] 1.1 Replace static header in App.tsx with nav bar: NavLink per surface (Editor /editor, Profiles /profiles, Runs /runs, Issues /issues), active link highlighted
- [x] 1.2 Remove the "v2 — placeholder surfaces" subtitle
- [x] 1.3 Register `/editor/:name` route alongside `/editor`

## 2. Tests

- [x] 2.1 App.test.tsx: renders all four nav links; clicking a link renders the target surface (MemoryRouter); active link has the highlighted class
- [x] 2.2 App.test.tsx: /editor/example-default-createpr deep link mounts Editor with the named plan (mock planLoader)

## 3. Verify

- [x] 3.1 `pnpm vitest run` green
- [x] 3.2 `pnpm build` (tsc + vite) green

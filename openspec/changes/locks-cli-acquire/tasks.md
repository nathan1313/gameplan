## 1. Lockfile.steal() helper

- [ ] 1.1 Add `Lockfile.steal()` method in `src/gameplan/core/lockfile.py` that writes the current PID + ISO timestamp unconditionally, after logging the prior PID if any.
- [ ] 1.2 Add a unit test in `tests/test_lockfile.py` covering: (a) fresh steal, (b) steal over a live-PID entry (must raise), (c) steal over a dead-PID entry (must succeed).

## 2. CLI lock subcommands

- [ ] 2.1 Wire `acquire` / `release` / `show` subcommands under `locks` in `src/gameplan/cli.py`. Add `cmd_locks_acquire`, `cmd_locks_release`, `cmd_locks_show` handlers.
- [ ] 2.2 Make `--project` and `--ticket` required on `acquire`. Add optional `--steal` (uses `Lockfile.steal()`).
- [ ] 2.3 Exit code 75 (`EX_TEMPFAIL`) on lock contention from any subcommand.

## 3. Smoke tests

- [ ] 3.1 `tests/test_cli.py`: `test_locks_acquire_creates_file` — runs the CLI in a tmpdir and asserts the lockfile exists with PID + ISO timestamp.
- [ ] 3.2 `tests/test_cli.py`: `test_locks_acquire_fails_with_exit_75_when_held` — spawns a dummy `sleep 60 &` holder, runs `acquire`, asserts rc=75.
- [ ] 3.3 `tests/test_cli.py`: `test_locks_acquire_steal_overwrites_live_lock` — runs `acquire --steal` against a live-PID holder, asserts the lockfile is overwritten.
- [ ] 3.4 `tests/test_cli.py`: `test_locks_show_prints_holder_info`.
- [ ] 3.5 `tests/test_cli.py`: `test_locks_release_removes_file`.

## 4. Validation

- [ ] 4.1 `pytest` — baseline 126 passing.
- [ ] 4.2 `openspec validate locks-cli-acquire`.

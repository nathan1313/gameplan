## Context

`CostLedger` (`src/gameplan/github.py`) currently exposes:

```
CostLedger()
  .record(run_id, profile, model, amount_usd, ts) -> None
  .get_total(ticket_id) -> float
  .close() -> None
```

The backing table:

```sql
CREATE TABLE cost_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  profile TEXT NOT NULL,
  model TEXT NOT NULL,
  amount_usd REAL NOT NULL,
  ts REAL NOT NULL
);
CREATE INDEX idx_cost_ledger_ts ON cost_ledger(ts);
```

`cmd_cost` (`src/gameplan/cli.py` line 209) currently:
- No args: prints "(no project-wide rollup yet — pass a ticket_id)" — placeholder.
- Positional `<ticket>`: prints per-ticket total.

The CLI surface needs to grow. The SQL is in place.

## Goals / Non-Goals

**Goals:**
- Per-profile rollup, current month by default.
- Per-ticket rollup, opt-in via `--by ticket`.
- Arbitrary-month filter via `--month YYYY-MM`.
- Positional `<ticket>` path preserved.

**Non-Goals:**
- Multi-month aggregation.
- CSV / JSON export (use existing `--json` if needed).
- Per-project cost ceilings.
- Timezone handling beyond UTC — current ledger stores Unix timestamp; month bucket is UTC.

## Decisions

### Decision: SQL GROUP BY is sufficient

The `cost_ledger` table is small. `SELECT profile, SUM(amount_usd) FROM
cost_ledger WHERE ts BETWEEN ? AND ? GROUP BY profile` is fast enough.

### Decision: month bucket is UTC

`--month 2026-09` maps to `ts >= 2026-09-01T00:00:00Z AND ts <
2026-10-01T00:00:00Z`. UTC keeps the contract simple.

### Decision: --by default is profile

Per-profile is the operator's primary use case.

### Decision: keep existing per-ticket positional argument

`gameplan cost 573` keeps working.

### Decision: zero-spend months print `(no spend)`

Operators running `cost` against a fresh install should not see an
empty table.

## Risks / Trade-offs

- **Index on `ts`**: there's already `idx_cost_ledger_ts`. No migration.
- **Decimal precision**: `amount_usd` is REAL (float). Acceptable for a visibility tool.
- **No profile dimension migration**: existing ledger already stores `profile`.

## ASCII Sketch — rollup SQL

```
-- gameplan cost (default: profile, current month)
SELECT profile, ROUND(SUM(amount_usd), 4) AS amount
FROM cost_ledger
WHERE ts >= :month_start AND ts < :month_end
GROUP BY profile
ORDER BY amount DESC;

-- gameplan cost --by ticket
SELECT run_id AS ticket, ROUND(SUM(amount_usd), 4) AS amount
FROM cost_ledger
WHERE ts >= :month_start AND ts < :month_end
GROUP BY run_id
ORDER BY amount DESC;
```

## Open Questions

None.

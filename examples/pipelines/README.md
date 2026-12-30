# examples/pipelines/

Six reference pipelines that demonstrate gameplan's step composition
patterns. Each is a real plan YAML you can copy, modify, and use as
your operator-local starting point.

## What's here

| Plan | Pattern | Cost/ticket | When to use |
|---|---|---|---|
| [`risk-graded`](risk-graded.yaml) | Jev score triage gates the pipeline | +$0.000018 | Most daily-driver work — skip trivial tickets to humans |
| [`self-merge`](self-merge.yaml) | Validator + auto-merge | Same as default | When you trust the validator + coder combo |
| [`test-gated-merge`](test-gated-merge.yaml) | Tests as hard gate before PR/merge | Same as default | When test-passing is a precondition for shipping |
| [`route-and-dispatch`](route-and-dispatch.yaml) | Jev choice routing to per-team profiles | +$0.000018 | Multi-team triage — billing/tech/sales/etc. |
| [`breaking-change-guard`](breaking-change-guard.yaml) | Jev noul pre-merge check | +$0.000018 | Public-API repos; halt on breaking changes |
| [`trust-ladder`](trust-ladder.yaml) | Composite — every gate stacked | +$0.000036 | Lowest shipping-bug rate; trust-ladder is the heaviest pipeline |

## How to use

```bash
# Copy to your plans dir
cp examples/pipelines/*.yaml ~/.gameplan/plans/

# Validate one
gameplan plan validate trust-ladder

# Run one
gameplan run --plan trust-ladder --ticket <owner>/<repo>#<issue>
```

## What's NOT here

A few pipelines that look useful but the runner doesn't support yet:

- **Self-healing merge with a resolve→merge loop.** The runner's
  `Gameplan.validate()` rejects cycles, so `merge → resolve → merge`
  can't be expressed. Would need either a "bounded cycle" runner
  extension or a recursive `do_dispatch_batch` step. Both deferred.
- **Cross-PR coordination** ("wait for PR-A to merge before starting
  PR-B"). Requires a scheduler-level primitive the runner doesn't have.
- **Stateful memory across runs.** `do_recall_prior_runs` queries
  prior runs by ticket_id, but no step yet *writes* to a long-term
  memory. A `do_remember` step would be the natural follow-up.

These are listed so you know they were considered and rejected, not
silently skipped.

## How to add your own

The patterns are:

1. **Identify the outcome vocabulary** your branches need. Jev gives
   you `pass`/`fail` (noul), option ids (choice), or `high`/`medium`/`low`
   (score). Validator gives `success`/`rejected`. Tests give
   `passed`/`failed`.

2. **Wire `condition:` on edges** to the exact outcome string. The
   runner does a case-insensitive equality match, so `"Merge"` and
   `"merge"` both work — but typos silently halt the plan. The
   `test_pipelines_examples.py` test class catches Jev-step
   misconfigurations specifically.

3. **Add `retry_on: [infra_failure]` to LLM steps.** Without it, a
   transient 429 from OpenRouter halts the run. With it, the runner
   retries the step up to `max_attempts` times.

4. **Test your plan** with `gameplan plan validate <name>` before
   running it for real. The validator catches structural bugs; the
   runner catches semantic ones.

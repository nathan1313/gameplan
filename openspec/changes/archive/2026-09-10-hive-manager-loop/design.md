# Design: hive manager loop

## The loop

```
round 0:  all workers run the step prompt in parallel (as today)
round 1..max_rounds:
          manager turn (resumed session) sees the transcript so far
          manager emits directives:
            DELEGATE: <worker-name>     (one or more blocks)
            TASK: <instructions>
          or
            FINAL: <the synthesized answer>
          DELEGATE blocks execute in parallel against the named
          workers (resumed worker sessions); results feed the next
          manager turn as labeled transcript entries
cap hit:  one forced manager turn — "synthesize now, FINAL: only"
```

## Manager directive protocol

The manager's system prompt (the hive profile's system_prompt) is
amended at run time with the roster and the protocol:

- `DELEGATE: <worker-name>` on its own line, followed by
  `TASK: <instructions>` (free text until the next DELEGATE/FINAL
  or end of output). Multiple DELEGATE blocks per turn allowed;
  they run in parallel.
- `FINAL:` on its own line ends the loop; everything after it is
  the hive's answer.
- Parse-miss (no FINAL, no DELEGATE): the whole output is treated
  as a FINAL answer. Permissive on purpose — a manager that just
  answers the question has effectively finalized; an infra-level
  hard error would punish a good answer for a formatting slip.

## Session threading

`run_hermes_chat(..., resume_session: str | None = None)` adds
`--resume <id>` to the hermes argv. HermesResult.session_id
(already parsed from stderr) feeds the next turn:

- The manager keeps ONE session across all rounds (full memory of
  every delegation and result).
- Each worker keeps ONE session across rounds. Round 0 starts it;
  a re-delegation in round 3 resumes it, so "address point 2" has
  the worker's own prior attempt in context.

## Failure policy

- A delegated worker that fails (infra/unknown) contributes an
  error-labeled transcript entry; the manager sees it and can
  delegate elsewhere or finalize.
- Manager turn fails (infra): retry once with a fresh manager
  session; second failure ends the loop as infra-failure with all
  costs/transcripts preserved.
- All workers dead at round 0: unchanged from today — immediate
  infra-failure, no manager call.

## Result aggregation (unchanged contract)

Outcome/branch/session_id from the FINAL manager turn; cost summed
across EVERY turn (round-0 workers + every manager turn + every
delegation); raw_output appends the full round-by-round transcript.

## max_rounds

`hive.max_rounds` (int, optional, default 6, min 1). Bounds the
manager loop; total invocations ≤ workers + 1 + max_rounds ×
(1 manager + delegations). GUI: number input in the hive section.

## Non-goals

- Peer-to-peer delegation (workers calling each other) — CrewAI's
  allow_delegation between coworkers. The manager is the only
  router; if peer consults are ever wanted, they arrive as a
  DELEGATE with instructions to summarize-for-peer.
- Mid-loop budget aborts (max_rounds is the cost bound).

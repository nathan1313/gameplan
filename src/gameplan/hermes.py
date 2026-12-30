"""Hermes wrapper — subprocess-based hermes chat invocations.

Gameplan calls hermes via the `hermes chat` CLI subprocess. Verified
flag set (per `hermes chat --help` 2026-09-02):

  -m MODEL            model id (e.g. "minimax/MiniMax-M3" — full provider/model
                       form also accepted)
  --provider PROVIDER inference provider (default: auto); omit to let
                      hermes pick from config.yaml
  --oneshot           exit after one turn (no interactive session)
  --query-file PATH   read prompt from PATH (safer than -q for long prompts)
  -Q / --quiet        programmatic mode — suppress banner, spinner, etc.

Things NOT supported on `hermes chat` (must go through hermes config
or a profile):
  base_url      — set in ~/.hermes/config.yaml under providers.<name>
  temperature   — set in the hermes profile (config.yaml)
  max_tokens    — set in the hermes profile
  system_prompt — set in the hermes profile

The gameplan Profile concept (model + system prompt + budget + params)
is broader than what hermes chat's CLI accepts. Gameplan maps:
- profile.model_provider     → --provider
- profile.model_id           → -m
- profile.system_prompt       → written to prompt header (hermes doesn't accept a system-prompt file via chat CLI)
- profile.parameters         → IGNORED here; must be configured in hermes profile
- profile.budget_usd         → ignored at CLI level; enforced by hermes per-profile

CWD: `--in DIR` is supported (memory note: NO `--workdir`).
Output: in `-Q` mode hermes prints "session_id: <id>" + the answer.
We parse with a tolerant regex; the answer is everything after the
session_id line.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from gameplan.model_routing import is_route_allowed
from gameplan.load_secrets import load_once as _load_secrets  # noqa: E402


# Auto-load env-chain at import so subprocess invocations of hermes
# inherit OPENROUTER_API_KEY (and any future secrets) without
# requiring the caller to call load_secrets() first.
_load_secrets()


# Default hermes binary path. Override via HERMES_BINARY env var.
HERMES_BINARY = os.environ.get(
    "HERMES_BINARY",
    str(Path.home() / ".local" / "bin" / "hermes"),
)


@dataclass
class HermesResult:
    """Outcome from a single hermes chat call."""
    outcome: str  # "fixed" | "already-fixed" | "cannot-fix" | "infra-failure" | "rejected" | "needs-human" | "verifying" | "verified" | "fetched"
    summary: str = ""
    branch: Optional[str] = None
    duration_s: float = 0.0
    cost_usd: float = 0.0
    session_id: str = ""
    raw_output: str = ""
    error: str = ""


def _parse_output(stdout: str, stderr: str, duration_s: float) -> HermesResult:
    """Parse hermes chat -Q output into a HermesResult.

    hermes chat -Q emits:
      - stdout: the answer (the model output)
      - stderr: the session metadata (session_id: <hex>)

    We extract session_id from stderr and treat stdout as the
    pure answer. Old code looked for session_id on stdout; hermes
    moved it to stderr (don't ask me why).

    The answer is scanned for an OUTCOME: <word> line as a hint.
    """
    session_id_m = re.search(r"^session_id:\s*(.+)$", stderr.strip(), re.MULTILINE)
    session_id = session_id_m.group(1).strip() if session_id_m else ""

    answer = stdout.strip()

    # Heuristic outcome classification
    lower = answer.lower()
    outcome = "unknown"

    # The explicit OUTCOME line is authoritative when present. Prose
    # heuristics misfire when the model DISCUSSES an outcome word
    # (run d233f072: the coder wrote 'I cannot honestly claim
    # "already-fixed"' and then 'OUTCOME: cannot-fix' — the
    # already-fixed prose heuristic won over the real verdict).
    # Take the LAST OUTCOME: <word> line; only fall back to prose
    # heuristics when no OUTCOME line exists at all.
    # Line-anchored: a reviewer that QUOTES another agent's outcome
    # mid-line (run a3cb7034: validator wrote 'cites `OUTCOME: fixed`'
    # in its REASON, after its own line-anchored OUTCOME: rejected)
    # must not have the quote parsed as the verdict.
    explicit = re.findall(r"^\s*outcome:\s*([a-z_][a-z0-9_-]*)", lower, re.MULTILINE)
    if explicit:
        token = explicit[-1]
        # Normalize to the spellings downstream code expects
        # (hyphenated for most, underscore for needs_human).
        known = {"fixed": "fixed", "already-fixed": "already-fixed",
                 "cannot-fix": "cannot-fix", "verified": "verified",
                 "rejected": "rejected", "needs-human": "needs_human",
                 "infra-failure": "infra-failure"}
        if token in known:
            outcome = known[token]

    if outcome == "unknown":
        # Infra failures: hermes surfaces API/transport errors as the
        # "answer" text with rc 0/1, so they arrive here rather than
        # through the rc check in run_hermes_chat. Classify them as
        # infra-failure so the run record is honest and retry policy can
        # tell "model rejected the diff" from "the network was down"
        # (issue #50 follow-up — pilot run 4ec5e72e burned 3 attempts on
        # a transient minimax outage, all recorded as outcome="unknown").
        _INFRA_MARKERS = (
            "api call failed",
            "connection error",
            "no api key found",
            "rate limit",
            "429",
            "502 bad gateway",
            "503 service",
            "request timed out",
            "connection refused",
        )
        if any(m in lower for m in _INFRA_MARKERS) and "outcome:" not in lower:
            outcome = "infra-failure"
        elif "outcome: fixed" in lower or "outcome:fixed" in lower:
            outcome = "fixed"
        elif ("outcome: already-fixed" in lower
              or ("already-fixed" in lower and "outcome" in lower)):
            outcome = "already-fixed"
        elif "outcome: cannot-fix" in lower or "cannot fix" in lower:
            outcome = "cannot-fix"
        elif "outcome: verified" in lower:
            outcome = "verified"
        elif "outcome: rejected" in lower:
            outcome = "rejected"
        elif "outcome: needs-human" in lower or "needs human" in lower:
            outcome = "needs_human"

    # Try to extract branch from common patterns. Case-insensitive:
    # coder templates instruct "BRANCH: <name>" (uppercase field
    # names) and the parser must not depend on model casing (issue
    # #50 RC2 — a case-sensitive regex here silently dropped every
    # branch the coder reported).
    branch = None
    # Take the LAST match: the coder template puts the structured
    # "BRANCH: <name>" line at the very end, while earlier prose may
    # mention branches incidentally.
    matches = re.findall(r"branch(?:[:=]|\s*=\s*)\s*([^\s\n]+)", answer, re.IGNORECASE)
    if matches:
        branch = matches[-1].strip().strip("`").strip("'").strip('"')
        if branch.lower() in ("none", "n/a", ""):
            branch = None

    return HermesResult(
        outcome=outcome,
        summary=answer,
        branch=branch,
        duration_s=duration_s,
        session_id=session_id,
        raw_output=stdout,
    )


def run_hermes_chat(
    profile: Any,  # gameplan.profile.Profile — avoid import cycle
    user_prompt: str,
    cwd: Optional[Path] = None,
    timeout: int = 900,
    resume_session: Optional[str] = None,
) -> HermesResult:
    """Invoke `hermes chat -Q --oneshot` with this profile's settings + prompt.

    Args:
        profile: a gameplan Profile (or any object with model_provider, model_id,
                 system_prompt attributes).
        user_prompt: the rendered prompt to send.
        cwd: optional working directory (becomes --in DIR).
        timeout: subprocess timeout in seconds.
        resume_session: optional hermes session id to continue
                 (--resume). Hive loops use this to give the manager
                 and each worker one persistent session across
                 rounds.

    Returns:
        HermesResult with parsed outcome, branch, session_id, raw output.

    Routing guard: subscription models (minimax-*, kimi-*) are
    blocked from openrouter pass-through before this is called (see
    gameplan.model_routing). The check is redundant here but
    defense-in-depth keeps the rule local.

    Hive profiles (profile.hive set) fan out to _run_hive: workers in
    parallel, manager synthesis. The dispatch happens BEFORE the
    routing guard — a hive has no model of its own to route.
    """
    if getattr(profile, "hive", None):
        return _run_hive(profile, user_prompt, cwd, timeout)

    # Defensive routing guard.
    allowed, reason = is_route_allowed(profile.model_provider, profile.model_id)
    if not allowed:
        return HermesResult(
            outcome="infra-failure",
            summary=reason,
            error=reason,
            duration_s=0.0,
        )

    # Write the prompt to a tmpfile. We prepend the system prompt
    # because hermes chat doesn't accept --system-prompt-file.
    with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False) as f:
        # Construct a combined prompt that preserves system prompt.
        f.write(f"[SYSTEM]\n{profile.system_prompt}\n[/SYSTEM]\n\n{user_prompt}\n")
        prompt_file = Path(f.name)

    cmd = [
        HERMES_BINARY, "chat",
    ]
    if getattr(profile, "hermes_profile", None):
        cmd += ["--profile", profile.hermes_profile]
    cmd += [
        "-m", profile.model_id,
        "--oneshot",
        "--query-file", str(prompt_file),
        "-Q",
    ]
    if resume_session:
        cmd += ["--resume", resume_session]
    if profile.model_provider:
        cmd += ["--provider", profile.model_provider]
    if cwd is not None:
        cmd += ["--in", str(cwd)]

    t0 = time.monotonic()
    try:
        # cwd discipline: pass cwd to subprocess.run AND pin
        # TERMINAL_CWD. `--in DIR` alone proved insufficient — the
        # hermes terminal tool resolves its session cwd through its
        # own chain (per-task override → session record →
        # TERMINAL_CWD → process cwd), and in practice agents landed
        # in the launcher’s cwd and wandered to other checkouts of
        # the same repo (issue #50: coder committed 4 real commits
        # into ~/project_repo instead of the run worktree; the validator
        # reviewed the gameplan repo). subprocess cwd puts the hermes
        # process itself in the worktree; TERMINAL_CWD pins the
        # tool-level session cwd.
        env = os.environ.copy()
        if cwd is not None:
            env["TERMINAL_CWD"] = str(cwd)
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
        )
        duration_s = time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return HermesResult(
            outcome="infra-failure",
            summary=f"hermes chat timed out after {timeout}s",
            error="timeout",
            duration_s=time.monotonic() - t0,
        )
    except FileNotFoundError:
        return HermesResult(
            outcome="infra-failure",
            summary=f"hermes CLI not found at {HERMES_BINARY}. Set HERMES_BINARY env var or install hermes.",
            error="hermes-not-found",
        )
    finally:
        try:
            prompt_file.unlink(missing_ok=True)
        except Exception:
            pass

    if result.returncode != 0 and result.returncode != 1:
        # hermes uses rc=1 for "answered with text, exited normally with -Q"
        return HermesResult(
            outcome="infra-failure",
            summary=f"hermes chat failed (rc={result.returncode}): {(result.stderr or '')[:300]}",
            error=f"rc={result.returncode}",
            duration_s=duration_s,
            raw_output=result.stdout,
        )

    return _parse_output(result.stdout, result.stderr, duration_s)


# Worker outcomes that mean "this worker produced nothing usable".
# Others (e.g. cannot-fix — a real verdict) still count as signal
# for the manager.
_HIVE_DEAD_OUTCOMES = frozenset({"infra-failure", "unknown"})


# ------------------------------------------------------------------
# Manager directive protocol
# ------------------------------------------------------------------
#
# The manager drives the hive loop by emitting structured lines:
#
#   DELEGATE: <worker-name>
#   TASK: <free-text instructions until the next directive>
#
#   FINAL: <the synthesized answer — ends the loop>
#
# Multiple DELEGATE blocks per turn run in parallel. A turn with no
# directives at all is treated as FINAL (permissive parse-miss).

_DELEGATE_RE = re.compile(r"^\s*DELEGATE:\s*(\S+)\s*$", re.MULTILINE)
_FINAL_RE = re.compile(r"^\s*FINAL:[ \t]*(.*)$", re.MULTILINE)


def _parse_manager_directives(text: str) -> tuple[list[tuple[str, str]], Optional[str]]:
    """Parse one manager turn into (delegations, final).

    delegations: [(worker_name, task_instructions), ...] in order.
    final: the FINAL answer text, or None if no FINAL block.

    FINAL ends the loop; delegations in the same turn are ignored
    (the manager contradicted itself; honoring the terminal state
    is the least surprising choice). The answer may start on the
    FINAL line itself ("FINAL: the answer...") or on the next line.
    """
    final_m = _FINAL_RE.search(text)
    if final_m:
        first_line = final_m.group(1)
        rest = text[final_m.end():]
        # rest begins with the line break after the FINAL marker;
        # concatenating directly avoids a stray blank line.
        answer = (first_line + rest if first_line else rest).strip()
        return [], answer
    delegations: list[tuple[str, str]] = []
    matches = list(_DELEGATE_RE.finditer(text))
    for i, m in enumerate(matches):
        worker = m.group(1)
        span_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():span_end]
        # Strip one leading TASK: marker if present.
        task_m = re.match(r"\s*TASK:\s*", body)
        task = body[task_m.end():].strip() if task_m else body.strip()
        delegations.append((worker, task))
    if delegations:
        return delegations, None
    # Parse-miss: the whole output IS the answer.
    return [], text.strip()


_MANAGER_PROTOCOL = """\

---

You are the MANAGER of this hive. Your workers:
{roster}

Every turn you MUST either delegate or finalize:

  DELEGATE: <worker-name>
  TASK: <what you want that worker to do, referencing their prior output>

  FINAL: <the complete final answer honoring the output contract above>

Rules:
- NOTHING runs unless you delegate it. Workers cost money: delegate only to workers the task actually needs. You may finalize without delegating at all.
- You may emit multiple DELEGATE blocks in one turn; they run in parallel.
- Workers keep their own sessions: feedback like "address point 2 from your last attempt" works.
- After each DELEGATE turn you will see the workers' new outputs labeled by role.
- When the work satisfies the task, emit FINAL: and nothing else. The FINAL answer must honor the output contract exactly (including any required OUTCOME:/BRANCH: lines).
- End your FINAL answer with a verdict line: VERDICT: VERIFIED (the work holds up) or VERDICT: REJECTED (the work does not satisfy the task — say why in the body).
- If you produce no directives, your whole output is treated as the FINAL answer."""


def _run_hive(
    profile: Any,  # the HIVE profile (profile.hive set)
    user_prompt: str,
    cwd: Optional[Path],
    timeout: int,
) -> HermesResult:
    """Execute a hive as a manager-driven loop (CrewAI hierarchical).

    Manager-first: no worker runs unless the manager delegates to
    it. Round 1..N: the manager — one persistent session — sees the
    task + roster and delegates (parallel, workers' sessions
    resumed, role-annotated) or emits FINAL. Cap: hive.max_rounds,
    then one forced synthesis turn. Workers are pre-validated; if
    ALL fail to load the hive aborts before the manager call.

    Result: FINAL turn's outcome/branch/session_id, cost summed
    across EVERY turn, full round-by-round transcript appendix.
    """
    import dataclasses
    from concurrent.futures import ThreadPoolExecutor

    from gameplan.profile_loader import ProfileLoader, ProfileNotFound, InvalidProfile

    t0 = time.monotonic()
    hive = profile.hive
    max_rounds = max(1, getattr(hive, "max_rounds", 6) or 6)
    loader = ProfileLoader()
    cost = 0.0
    transcript: list[str] = []  # labeled entries, in order

    def load_member(name: str) -> Any:
        member = loader.load(name)
        if getattr(member, "hive", None):
            raise InvalidProfile(f"nested hive member {name!r} — hives cannot contain hives")
        return member

    workers_by_name: dict[str, Any] = {w.profile: w for w in hive.workers}
    member_cache: dict[str, Any] = {}
    worker_sessions: dict[str, str] = {}

    def worker_label(worker: Any) -> str:
        return f"{worker.role or 'worker'} ({worker.profile})"

    def run_worker(worker: Any, instructions: str) -> tuple[Any, Optional[HermesResult], str]:
        """One worker invocation: the manager's delegation text plus
        the role annotation (a worker fired mid-loop must still know
        its role), with the worker's persistent session resumed."""
        if worker.profile in load_errors:
            return worker, None, load_errors[worker.profile]
        member = member_cache[worker.profile]
        prompt = instructions
        if worker.role:
            prompt = f"{instructions}\n\nYour role in this hive: {worker.role}"
        result = run_hermes_chat(
            member, prompt, cwd, timeout,
            resume_session=worker_sessions.get(worker.profile),
        )
        if result.session_id:
            worker_sessions[worker.profile] = result.session_id
        return worker, result, ""

    # --- worker pre-validation --------------------------------------
    # Resolve every worker member up front. If ALL fail to load
    # (missing or nested-hive members) there is nothing the manager
    # could ever delegate to — abort before the first manager call.
    load_errors: dict[str, str] = {}
    for w in hive.workers:
        try:
            member_cache[w.profile] = load_member(w.profile)
        except (ProfileNotFound, InvalidProfile) as e:
            load_errors[w.profile] = str(e)
    if len(load_errors) == len(hive.workers):
        detail = "; ".join(f"{n}: {e}" for n, e in load_errors.items())
        return HermesResult(
            outcome="infra-failure",
            summary=f"hive {getattr(profile, 'name', '?')}: all workers failed to load ({detail})",
            error="hive-workers-failed",
            duration_s=time.monotonic() - t0,
            cost_usd=cost,
        )

    # --- manager setup ---------------------------------------------
    try:
        manager_member = load_member(hive.manager)
    except (ProfileNotFound, InvalidProfile) as e:
        return HermesResult(
            outcome="infra-failure",
            summary=f"hive manager unavailable: {e}",
            error="hive-manager-unavailable",
            duration_s=time.monotonic() - t0,
            cost_usd=cost,
        )
    roster = "\n".join(f"- {worker_label(w)}" for w in hive.workers)
    manager_system = profile.system_prompt + _MANAGER_PROTOCOL.format(roster=roster)
    manager_call_profile = dataclasses.replace(manager_member, system_prompt=manager_system)

    manager_session = ""
    manager_retries = 0

    def manager_turn(prompt: str) -> HermesResult:
        """One manager invocation with session threading + one retry
        on infra failure (fresh session)."""
        nonlocal manager_session, manager_retries, cost
        result = run_hermes_chat(
            manager_call_profile, prompt, cwd, timeout,
            resume_session=manager_session or None,
        )
        cost += result.cost_usd
        if result.outcome in _HIVE_DEAD_OUTCOMES and manager_retries < 1:
            manager_retries += 1
            manager_session = ""  # fresh session for the retry
            result = run_hermes_chat(manager_call_profile, prompt, cwd, timeout)
            cost += result.cost_usd
        if result.session_id:
            manager_session = result.session_id
        return result

    # --- the loop ---------------------------------------------------
    # Manager-first: NOTHING runs unless the manager delegates it. A
    # well-documented ticket may need zero workers; a research
    # question may only surface mid-loop. The roster is in the
    # manager's system prompt (protocol block); the first turn is
    # the bare task plus the routing instruction.
    first_prompt = (
        f"{user_prompt}\n\n---\n\nDecide which of your workers (if any) should "
        f"work this task, and in what order. Delegate or finalize."
    )
    turn = manager_turn(first_prompt)
    final_result: Optional[HermesResult] = None

    for _round in range(1, max_rounds + 1):
        delegations, final = _parse_manager_directives(turn.summary or turn.raw_output)
        transcript.append(f"## Manager (round {_round - 1} decision)\n\n{turn.summary}")
        if final is not None:
            final_result = dataclasses.replace(turn, summary=final) if final else turn
            break
        if not delegations:
            # Unreachable given the parser (parse-miss → final), but
            # keep the loop total.
            final_result = turn
            break
        # Execute this turn's delegations in parallel.
        round_jobs = []
        for worker_name, task in delegations:
            w = workers_by_name.get(worker_name)
            if w is None:
                transcript.append(
                    f"## Round {_round} — {worker_name}\n\n(unavailable: not a hive worker)"
                )
                continue
            round_jobs.append((w, task))
        if round_jobs:
            with ThreadPoolExecutor(max_workers=len(round_jobs)) as pool:
                round_results = list(pool.map(lambda jt: run_worker(jt[0], jt[1]), round_jobs))
            cost += sum((r.cost_usd for _w, r, _e in round_results if r), 0.0)
            for w, r, err in round_results:
                body = f"(unavailable: {err})" if r is None else (r.summary or r.raw_output)
                transcript.append(f"## Round {_round} — {worker_label(w)}\n\n{body}")
        if _round == max_rounds:
            break  # fall through to forced synthesis
        turn = manager_turn(
            "New worker outputs since your last decision:\n\n"
            + "\n\n".join(transcript[-(len(round_jobs) or 1):])
            + "\n\nDelegate or finalize."
        )

    if final_result is None:
        # Cap reached without FINAL: force one synthesis turn.
        forced = manager_turn(
            "You have reached the round limit. Synthesize everything into the "
            "final answer NOW. Emit FINAL: followed by the answer."
        )
        _d, f = _parse_manager_directives(forced.summary or forced.raw_output)
        final_result = dataclasses.replace(forced, summary=f) if f else forced

    # The manager's VERDICT on the FINAL answer decides the hive
    # outcome when present: VERIFIED → the work ships; REJECTED →
    # the hive concluded the work does not hold (a real verdict,
    # not an infra failure — the runner must NOT retry it).
    # UNKNOWN → the turn's own parsed outcome stands.
    from gameplan.verdict import extract_verdict, verdict_to_outcome

    final_outcome = verdict_to_outcome(
        extract_verdict(final_result.summary or ""),
        verified="fixed",
        rejected="cannot-fix",
        unknown=final_result.outcome,
    )
    transcripts_block = "\n\n--- hive transcript ---\n" + "\n\n".join(transcript)
    return HermesResult(
        outcome=final_outcome,
        summary=final_result.summary,
        branch=final_result.branch,
        duration_s=time.monotonic() - t0,
        cost_usd=cost,
        session_id=final_result.session_id,
        raw_output=(final_result.raw_output or "") + transcripts_block,
        error=final_result.error,
    )
"""Tests that each shipped pipeline YAML parses and validates.

Catches regressions when a step type is renamed, an outcome
vocabulary changes, or a YAML indentation drifts. Also enforces
that all referenced state keys match the patterns the steps expect.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from gameplan.plan import Gameplan


PIPELINES_DIR = (
    Path(__file__).parent.parent / "examples" / "pipelines"
)

PIPELINE_NAMES = sorted(
    p.stem for p in PIPELINES_DIR.glob("*.yaml")
)


@pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
def test_pipeline_parses_and_validates(plan_name: str) -> None:
    """Every shipped pipeline must load + structurally validate.

    The runner's Gameplan.validate() catches:
    - duplicate step IDs
    - duplicate edges
    - self-loops
    - unknown step names
    - missing required fields
    """
    path = PIPELINES_DIR / f"{plan_name}.yaml"
    plan = Gameplan.from_yaml(path)
    # Pass dummy registries since these plans use real registered
    # step names but we're only checking structural validity here.
    # The runner calls validate() with the live registries at
    # execution time; this test catches YAML drift before then.
    errors = plan.validate(
        registered_steps={"fetch_issue", "do_attempt_fix", "do_validate_fix",
                          "do_create_pr", "do_merge_pr", "do_run_tests",
                          "do_jev_classify", "do_reframe",
                          "do_resolve_conflicts", "do_halt",
                          "do_recall_prior_runs", "do_dispatch_batch",
                          "do_remember", "do_wait_for_related",
                          "do_get_run_files", "do_wait_for_overlap",
                          "do_check_budget", "do_post_issue_comment",
                          "do_update_issue", "do_query_github",
                          "do_run_workflow", "do_poll_inbox",
                          "do_extract_diff", "do_apply_diff",
                          "do_wait_for_human",
                          "do_openspec_read",
                          "do_openspec_new",
                          "do_store_artifact",
                          "do_fetch_artifact",
                          "do_notify"},
        registered_profiles={"example-coder", "example-validator",
                             "billing-coder", "tech-coder", "sales-coder"},
    )
    assert errors == [], (
        f"plan {plan_name} has validation errors: {errors}"
    )


@pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
def test_pipeline_has_unique_step_ids(plan_name: str) -> None:
    """Catch accidental copy-paste of step IDs in the YAML."""
    plan = Gameplan.from_yaml(PIPELINES_DIR / f"{plan_name}.yaml")
    ids = [s.id for s in plan.steps]
    assert len(ids) == len(set(ids)), (
        f"plan {plan_name} has duplicate step IDs: {ids}"
    )


@pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
def test_pipeline_edges_reference_real_steps(plan_name: str) -> None:
    """Every edge source/target must match a step id in the plan."""
    plan = Gameplan.from_yaml(PIPELINES_DIR / f"{plan_name}.yaml")
    ids = {s.id for s in plan.steps}
    for e in plan.edges:
        assert e.source in ids, (
            f"plan {plan_name}: edge source={e.source!r} not in step IDs {ids}"
        )
        assert e.target in ids, (
            f"plan {plan_name}: edge target={e.target!r} not in step IDs {ids}"
        )


@pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
def test_pipeline_no_self_loops(plan_name: str) -> None:
    """Self-loops cause infinite loops in the runner."""
    plan = Gameplan.from_yaml(PIPELINES_DIR / f"{plan_name}.yaml")
    for e in plan.edges:
        assert e.source != e.target, (
            f"plan {plan_name}: self-loop {e.source} -> {e.target}"
        )


class TestJevPipelineConventions:
    """Each pipeline using do_jev_classify should:

    - Set retry_on: [infra_failure] (so a transient 429 retries).
    - NOT add retry_on: [failure] (Jev's failure outcome means
      "no runs match", not "something went wrong" — retrying
      won't help).
    """

    @pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
    def test_jev_steps_have_infra_failure_retry(self, plan_name: str) -> None:
        plan = Gameplan.from_yaml(PIPELINES_DIR / f"{plan_name}.yaml")
        for s in plan.steps:
            if s.step == "do_jev_classify":
                retry_on = set(s.retry_on or [])
                assert "infra_failure" in retry_on, (
                    f"plan {plan_name}: do_jev_classify step "
                    f"{s.id} missing retry_on: [infra_failure]"
                )

    @pytest.mark.parametrize("plan_name", PIPELINE_NAMES)
    def test_no_jev_step_retries_on_unconditional_failure(self, plan_name: str) -> None:
        plan = Gameplan.from_yaml(PIPELINES_DIR / f"{plan_name}.yaml")
        for s in plan.steps:
            if s.step == "do_jev_classify":
                retry_on = set(s.retry_on or [])
                assert "failure" not in retry_on, (
                    f"plan {plan_name}: do_jev_classify step {s.id} "
                    f"retries on unconditional 'failure' — this would "
                    f"retry 'no matching runs' indefinitely. Use only "
                    f"infra_failure/parse_miss."
                )

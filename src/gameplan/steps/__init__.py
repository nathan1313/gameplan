"""Step implementations — the generic building blocks.

Each Step subclasses the abstract Step ABC. Each returns a typed
Result struct (no mega-state mutation). The runner wires them together.

The 5 steps mirror the legacy orchestrator's pipeline:
1. fetch_issue — populate state.issue from GitHub
2. do_attempt_fix — run coder, return AttemptFixResult
3. do_validate_fix — cross-model review, return ValidateFixResult
4. do_run_tests — build + test (or defer), return RunTestsResult
5. do_create_pr — push + open PR (or close as discovered), return CreatePrResult

Concerns SEPARATED OUT (NOT in step bodies):
- Resume hydration → resume.py
- Retry policy → retry.py
- Branch management → branch.py
- Telemetry → telemetry.py
- Hermès call → hermes.py
- GitHub ops → gh_ops.py
"""

from .fetch_issue import FetchIssueStep
from .do_check_budget import DoCheckBudgetStep
from .do_apply_diff import DoApplyDiffStep, DoExtractDiffStep
from .do_store_artifact import DoFetchArtifactStep, DoStoreArtifactStep
from .do_attempt_fix import DoAttemptFixStep
from .do_wait_for_human import DoWaitForHumanStep
from .do_validate_fix import DoValidateFixStep
from .do_run_tests import DoRunTestsStep
from .do_create_pr import DoCreatePrStep
from .do_merge_pr import DoMergePrStep
from .do_reframe import DoReframeStep
from .do_resolve_conflicts import DoResolveConflictsStep
from .do_halt import DoHaltStep
from .do_jev_classify import DoJevClassifyStep
from .do_dispatch_batch import DoDispatchBatchStep
from .do_query_github import DoQueryGithubStep
from .do_run_workflow import DoRunWorkflowStep
from .do_poll_inbox import DoPollInboxStep
from .do_recall_prior_runs import DoRecallPriorRunsStep
from .do_wait_for_related import DoWaitForRelatedStep
from .do_get_run_files import DoGetRunFilesStep
from .do_wait_for_overlap import DoWaitForOverlapStep
from .do_remember import DoRememberStep
from .do_post_issue_comment import DoPostIssueCommentStep
from .do_update_issue import DoUpdateIssueStep
from .do_notify import DoNotifyStep
from .do_openspec import DoOpenspecReadStep, DoOpenspecNewStep


__all__ = [
    "FetchIssueStep",
    "DoAttemptFixStep",
    "DoFetchArtifactStep",
    "DoStoreArtifactStep",
    "DoApplyDiffStep",
    "DoExtractDiffStep",
    "DoCheckBudgetStep",
    "DoValidateFixStep",
    "DoWaitForHumanStep",
    "DoRunTestsStep",
    "DoCreatePrStep",
    "DoMergePrStep",
    "DoReframeStep",
    "DoResolveConflictsStep",
    "DoHaltStep",
    "DoJevClassifyStep",
    "DoDispatchBatchStep",
    "DoRecallPriorRunsStep",
    "DoPollInboxStep",
    "DoQueryGithubStep",
    "DoRunWorkflowStep",
    "DoWaitForRelatedStep",
    "DoGetRunFilesStep",
    "DoWaitForOverlapStep",
    "DoRememberStep",
    "DoPostIssueCommentStep",
    "DoUpdateIssueStep",
    "DoNotifyStep",
    "DoOpenspecReadStep",
    "DoOpenspecNewStep",

]
"""Tests for the Jev HTTP client + question/answer helpers.

Coverage (the brief requires 10+):

- build_noul with and without criteria
- build_choice with 5 options
- build_score with 4 levels
- HTTP request: bearer auth + JSON body shape (mocked urlopen)
- 429 retry then succeed
- 429 exhausts retries → JevRateLimitError
- 422 no-retry → JevValidationError
- 401 no-retry → JevAuthError
- Response parsing: noul / choice / score
- Missing TYPESAFE_API_KEY → clear ValueError from from_env
"""

from __future__ import annotations

import json
import os
import urllib.error
from io import BytesIO
from typing import Any
from unittest import mock

import pytest

from gameplan.jev import (
    ChoiceAnswer,
    JevAuthError,
    JevClient,
    JevRateLimitError,
    JevServerError,
    JevValidationError,
    NoulAnswer,
    ScoreAnswer,
    build_choice,
    build_noul,
    build_score,
    parse_answer,
)


# ---------------------------------------------------------------------
# build_noul
# ---------------------------------------------------------------------


def test_build_noul_no_criteria() -> None:
    """build_noul with no criteria emits type+instructions only."""
    q = build_noul("Is the bug fixed?")
    assert q == {"type": "noul", "instructions": "Is the bug fixed?"}


def test_build_noul_with_criteria_includes_both() -> None:
    """build_noul with criteria emits them nested under `criteria`.

    The wire-format shape is `criteria: {true: ..., false: ...}`
    (per https://docs.typesafe.ai/api#noul), NOT the flat
    `criteria_true`/`criteria_false` keys. This test pins the
    nested form.
    """
    q = build_noul(
        "Is this a billing issue?",
        criteria_true="billing",
        criteria_false="not billing",
    )
    assert q == {
        "type": "noul",
        "instructions": "Is this a billing issue?",
        "criteria": {"true": "billing", "false": "not billing"},
    }


def test_build_noul_one_criterion_only_emits_only_that() -> None:
    """criteria_true without criteria_false → only `true` in nested criteria."""
    q = build_noul("Q", criteria_true="yes means yes")
    assert "criteria" in q
    assert q["criteria"] == {"true": "yes means yes"}
    assert "false" not in q["criteria"]


# ---------------------------------------------------------------------
# build_choice
# ---------------------------------------------------------------------


def test_build_choice_with_5_options() -> None:
    """build_choice with 5 options emits type+instructions+criteria."""
    criteria: dict[str, str | None] = {
        "billing": "Stripe / payouts",
        "auth": "Login / session",
        "ui": "Visual / layout",
        "perf": "Latency / perf",
        "other": "Doesn't fit above",
    }
    q = build_choice("Route this ticket to a team.", criteria)
    assert q["type"] == "choice"
    assert q["instructions"] == "Route this ticket to a team."
    assert q["criteria"] == criteria
    assert len(q["criteria"]) == 5


def test_build_choice_empty_raises() -> None:
    """An empty choice dict is rejected (zero options makes no sense)."""
    with pytest.raises(ValueError):
        build_choice("x", {})


def test_build_choice_over_255_raises() -> None:
    """Jev supports at most 255 options per the API."""
    criteria: dict[str, str | None] = {f"opt{i}": None for i in range(256)}
    with pytest.raises(ValueError):
        build_choice("x", criteria)


def test_build_choice_accepts_none_descriptions() -> None:
    """A choice option's description can be None — Jev doesn't require it."""
    q = build_choice("x", {"a": "alpha", "b": None})
    assert q["criteria"] == {"a": "alpha", "b": None}


# ---------------------------------------------------------------------
# build_score
# ---------------------------------------------------------------------


def test_build_score_with_4_levels() -> None:
    """build_score with 4 levels emits type+instructions+criteria.

    The wire-format key is `criteria` (matching the Jev API) — the
    Python kwarg is named `levels` for ergonomics in the step layer
    (state.jev_levels). See build_score docstring.
    """
    levels = ["low", "medium", "high", "critical"]
    q = build_score("Rate the severity.", levels)
    assert q == {
        "type": "score",
        "instructions": "Rate the severity.",
        "criteria": ["low", "medium", "high", "critical"],
    }


def test_build_score_accepts_criteria_override() -> None:
    """build_score accepts a `criteria=` kwarg as an explicit override.

    Used by tests that need to mirror the upstream API contract
    verbatim. When `criteria` is None (default), falls back to
    `levels`.
    """
    levels = ["low", "high"]
    q = build_score("x", levels, criteria=["alpha", "beta"])
    assert q["criteria"] == ["alpha", "beta"]


def test_build_score_criteria_defaults_to_levels() -> None:
    """build_score's `criteria` defaults to `levels` when not given."""
    q = build_score("x", ["a", "b"])
    assert q["criteria"] == ["a", "b"]


def test_build_score_too_few_levels_raises() -> None:
    """Score requires at least 2 levels."""
    with pytest.raises(ValueError):
        build_score("x", ["only_one"])


def test_build_score_too_many_levels_raises() -> None:
    """Score supports at most 10 levels per the API."""
    with pytest.raises(ValueError):
        build_score("x", [f"lvl{i}" for i in range(11)])


# ---------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------


def test_response_parses_noul_answer() -> None:
    """parse_answer('noul', ...) returns NoulAnswer with noul + confidence."""
    raw = {"type": "noul", "noul": 0.92, "confidence": 0.88}
    ans = parse_answer("noul", raw)
    assert isinstance(ans, NoulAnswer)
    assert ans.noul == 0.92
    assert ans.confidence == 0.88
    assert ans.as_bool() is True
    assert ans.as_bool(threshold=0.95) is False


def test_response_parses_choice_answer_with_probabilities() -> None:
    """parse_answer('choice', ...) returns ChoiceAnswer with distribution."""
    raw = {
        "type": "choice",
        "choice": "billing",
        "probabilities": {"billing": 0.7, "auth": 0.2, "ui": 0.1},
        "confidence": 0.7,
    }
    ans = parse_answer("choice", raw)
    assert isinstance(ans, ChoiceAnswer)
    assert ans.choice == "billing"
    assert ans.probabilities == {"billing": 0.7, "auth": 0.2, "ui": 0.1}
    assert ans.confidence == 0.7


def test_response_parses_score_answer_with_legend() -> None:
    """parse_answer('score', ...) returns ScoreAnswer with legend + probs."""
    raw = {
        "type": "score",
        "score": 0.78,
        "legend": {"low": "L", "medium": "M", "high": "H"},
        "probabilities": {"low": 0.05, "medium": 0.15, "high": 0.80},
        "confidence": 0.80,
    }
    ans = parse_answer("score", raw)
    assert isinstance(ans, ScoreAnswer)
    assert ans.score == 0.78
    assert ans.legend == {"low": "L", "medium": "M", "high": "H"}
    assert ans.probabilities["high"] == 0.80
    assert ans.confidence == 0.80


# ---------------------------------------------------------------------
# HTTP client — request shape
# ---------------------------------------------------------------------


class _FakeUrlopen:
    """Stand-in for `urllib.request.urlopen` that returns a pre-built JSON
    payload and remembers the last Request it received.

    Wrapped in a module-level function (`_fake_urlopen_call`) so it
    can be used inside `mock.patch(..., side_effect=[...])` lists —
    mock only invokes plain functions in side_effect lists, not
    user-defined callable class instances.
    """

    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.last_req: Any = None
        self.last_timeout: float | None = None
        self.call_count = 0

    def __call__(self, req: Any, timeout: float | None = None) -> "_FakeResp":
        self.last_req = req
        self.last_timeout = timeout
        self.call_count += 1
        return _FakeResp(self._body)


class _FakeResp:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False


def _fake_urlopen_ok(payload: dict[str, Any]) -> "_FakeUrlopen":
    """Build a `_FakeUrlopen` for use as a single side_effect value.

    When you need to mix a successful response with exceptions in
    a single test, wrap `_FakeUrlopen` + `_http_error(...)` in a
    plain function that pops from a queue (mock.patch only invokes
    plain functions in side_effect, not callable class instances).
    """
    return _FakeUrlopen(payload)


def test_request_uses_bearer_auth_and_json_body() -> None:
    """The POST sends Authorization: Bearer ... + JSON body to /v1/systemone."""
    payload = {
        "model": "jev-latest",
        "answers": {"main": {"type": "noul", "noul": 0.5, "confidence": 0.6}},
        "usage": {"input_tokens": 100, "output_tokens": 5},
    }
    fake = _fake_urlopen_ok(payload)
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=fake):
        client = JevClient("k-test-key")
        result = client.evaluate(
            "state text",
            {"main": build_noul("Q?")},
        )
    req = fake.last_req
    assert req.method == "POST"
    assert req.full_url == "https://api.typesafe.ai/v1/systemone"
    assert req.headers["Authorization"] == "Bearer k-test-key"
    assert req.headers["Content-type"] == "application/json"
    sent = json.loads(req.data.decode("utf-8"))
    assert sent["model"] == "jev-latest"
    assert sent["state"] == "state text"
    assert sent["questions"] == {"main": {"type": "noul", "instructions": "Q?"}}
    assert result == payload


def test_request_with_dict_state_and_choice_question() -> None:
    """State can be a dict; choice questions work end-to-end on the wire."""
    payload = {
        "model": "jev-latest",
        "answers": {"main": {"type": "choice", "choice": "x", "confidence": 0.5}},
        "usage": {"input_tokens": 50, "output_tokens": 2},
    }
    fake = _fake_urlopen_ok(payload)
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=fake):
        client = JevClient("k")
        client.evaluate(
            {"foo": "bar"},
            {"main": build_choice("route", {"x": "X", "y": "Y"})},
        )
    sent = json.loads(fake.last_req.data.decode("utf-8"))
    assert sent["state"] == {"foo": "bar"}
    assert sent["questions"]["main"]["criteria"] == {"x": "X", "y": "Y"}


# ---------------------------------------------------------------------
# HTTP client — retries + error mapping
# ---------------------------------------------------------------------


def _http_error(status: int, body: Any = None) -> urllib.error.HTTPError:
    """Build a urllib.error.HTTPError with the given status + JSON body."""
    err_body = json.dumps(body).encode("utf-8") if body is not None else b""
    return urllib.error.HTTPError(
        url="https://api.typesafe.ai/v1/systemone",
        code=status,
        msg=f"HTTP {status}",
        hdrs={},  # type: ignore[arg-type]
        fp=BytesIO(err_body),
    )


def test_429_triggers_retry_then_succeeds() -> None:
    """A 429 followed by a 200 succeeds; only 1 sleep in between."""
    ok_payload = {
        "model": "jev-latest",
        "answers": {"main": {"type": "noul", "noul": 0.5, "confidence": 0.5}},
        "usage": {"input_tokens": 10, "output_tokens": 1},
    }
    fake = _fake_urlopen_ok(ok_payload)
    # Build a stateful side-effect: each call pops the next response
    # off the queue. This is the only way to interleave an exception
    # (429) with a successful callable response in mock.patch.
    queue: list[Any] = [
        _http_error(429, {"error": "rate limited"}),
        fake,
    ]

    def _urlopen_dispatcher(req: Any, timeout: float | None = None) -> Any:
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        # Plain callable (the FakeUrlopen) — call it.
        return item(req, timeout=timeout)

    sleep_calls: list[float] = []
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=_urlopen_dispatcher), \
         mock.patch("gameplan.jev.time.sleep", side_effect=lambda s: sleep_calls.append(s)):
        client = JevClient("k", retries=3)
        result = client.evaluate("s", {"main": build_noul("Q?")})

    assert result == ok_payload
    # First retry waits 1s (first backoff slot); subsequent retries
    # would have been 2s, 4s. We only needed 1 retry here.
    assert sleep_calls == [1.0]
    # The fake captured the second request.
    assert fake.call_count == 1


def test_429_exhausts_retries_raises_rate_limit_error() -> None:
    """Persistent 429s after `retries+1` total attempts → JevRateLimitError."""
    responses = [_http_error(429, {"error": "still limited"})] * 10

    sleep_calls: list[float] = []
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=responses), \
         mock.patch("gameplan.jev.time.sleep", side_effect=lambda s: sleep_calls.append(s)):
        client = JevClient("k", retries=2)
        with pytest.raises(JevRateLimitError) as excinfo:
            client.evaluate("s", {"main": build_noul("Q?")})

    # 2 retries → 3 total attempts; 2 sleeps between them.
    assert len(sleep_calls) == 2
    assert sleep_calls == [1.0, 2.0]
    assert excinfo.value.status_code == 429


def test_422_raises_validation_error_no_retry() -> None:
    """422 is a caller bug — raise immediately, no retry, no sleep."""
    responses = [_http_error(422, {"error": "missing 'state'"})]
    sleep_calls: list[float] = []
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=responses), \
         mock.patch("gameplan.jev.time.sleep", side_effect=lambda s: sleep_calls.append(s)):
        client = JevClient("k", retries=3)
        with pytest.raises(JevValidationError) as excinfo:
            client.evaluate("s", {"main": build_noul("Q?")})

    assert sleep_calls == []  # no backoff for 422
    assert excinfo.value.status_code == 422


def test_401_raises_auth_error_no_retry() -> None:
    """401 is an auth bug — raise immediately, no retry, no sleep."""
    responses = [_http_error(401, {"error": "bad key"})]
    sleep_calls: list[float] = []
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=responses), \
         mock.patch("gameplan.jev.time.sleep", side_effect=lambda s: sleep_calls.append(s)):
        client = JevClient("k", retries=3)
        with pytest.raises(JevAuthError) as excinfo:
            client.evaluate("s", {"main": build_noul("Q?")})

    assert sleep_calls == []
    assert excinfo.value.status_code == 401


def test_5xx_retries_then_raises_server_error() -> None:
    """5xx is retryable; when all attempts exhausted → JevServerError."""
    responses = [_http_error(503, {"error": "unavailable"})] * 10

    sleep_calls: list[float] = []
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=responses), \
         mock.patch("gameplan.jev.time.sleep", side_effect=lambda s: sleep_calls.append(s)):
        client = JevClient("k", retries=2)
        with pytest.raises(JevServerError) as excinfo:
            client.evaluate("s", {"main": build_noul("Q?")})

    assert len(sleep_calls) == 2
    assert excinfo.value.status_code == 503


# ---------------------------------------------------------------------
# from_env: TYPESAFE_API_KEY handling
# ---------------------------------------------------------------------


def test_from_env_missing_api_key_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When TYPESAFE_API_KEY is unset, from_env raises ValueError with a
    useful message pointing at the secrets file (not at os.environ).
    """
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with pytest.raises(ValueError) as excinfo:
        JevClient.from_env()
    msg = str(excinfo.value)
    assert "TYPESAFE_API_KEY" in msg
    assert ".env.secrets" in msg or "export" in msg


def test_from_env_reads_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """from_env uses os.environ.get; a set env var flows through."""
    monkeypatch.setenv("TYPESAFE_API_KEY", "tk_live_test")
    client = JevClient.from_env()
    assert client is not None
    # Confirm by calling evaluate and inspecting the Authorization
    # header sent.
    fake = _fake_urlopen_ok(
        {"model": "x", "answers": {}, "usage": {"input_tokens": 1, "output_tokens": 0}}
    )
    with mock.patch("gameplan.jev.urllib.request.urlopen", side_effect=fake):
        client.evaluate("s", {"main": build_noul("Q?")})
    assert fake.last_req.headers["Authorization"] == "Bearer tk_live_test"


# ---------------------------------------------------------------------
# Construction guards
# ---------------------------------------------------------------------


def test_constructor_rejects_empty_api_key() -> None:
    """An empty key is a config bug — don't silently make a useless client."""
    with pytest.raises(ValueError):
        JevClient("")


def test_evaluate_rejects_empty_questions() -> None:
    """Empty questions dict would be a no-op; fail fast."""
    with mock.patch("gameplan.jev.urllib.request.urlopen") as _urlopen:
        client = JevClient("k")
        with pytest.raises(ValueError):
            client.evaluate("s", {})
    _urlopen.assert_not_called()

def test_build_score_wire_format_matches_api_contract() -> None:
    """build_score emits `criteria` (not `levels`) for the API.

    The Jev API rejects score questions with `levels` (422). This
    test is the offline canary: build_score must always emit the
    exact wire-format key documented at
    https://docs.typesafe.ai/api#score.

    If this fails, the step is silently broken — score questions
    will return 422 from Jev and the step will mark every call as
    infra-failure in production. CI must catch this.
    """
    q = build_score("Rate severity.", ["low", "high"])
    assert "criteria" in q, (
        "build_score must emit 'criteria' on the wire — Jev's API "
        "expects criteria, not levels (see docs.typesafe.ai/api#score)."
    )
    assert "levels" not in q, (
        "build_score must NOT emit 'levels' on the wire — Jev's API "
        "rejects this as a 422 validation error."
    )


def test_build_choice_wire_format_matches_api_contract() -> None:
    """build_choice emits `criteria` (a dict), the API contract.

    This is the same offline canary as the score variant. Choice
    questions have used `criteria` from the start, but a future
    refactor could drift.
    """
    q = build_choice("Which team?", {"a": "alpha", "b": "beta"})
    assert "criteria" in q
    assert isinstance(q["criteria"], dict)


def test_build_noul_wire_format_matches_api_contract() -> None:
    """build_noul emits `criteria` as a nested {true, false} object.

    The Jev API accepts both the nested form (per docs at
    https://docs.typesafe.ai/api#noul) and a flat
    `criteria_true`/`criteria_false` form, but the nested form
    matches the docs and matches the choice/score `criteria`
    convention. This test pins the nested form.
    """
    q_min = build_noul("Is it urgent?")
    assert q_min == {"type": "noul", "instructions": "Is it urgent?"}

    q_full = build_noul("Is it urgent?", criteria_true="yes", criteria_false="no")
    assert q_full["criteria"] == {"true": "yes", "false": "no"}

    q_one_sided = build_noul("Is it urgent?", criteria_true="yes")
    assert q_one_sided["criteria"] == {"true": "yes"}



# ---------------------------------------------------------------------
# Score band threshold parameterization
# ---------------------------------------------------------------------


class TestScoreBandThresholds:
    """_score_band takes configurable high/low cutoffs so callers
    can tune the bands per plan. Defaults preserve the equal-area
    thirds split (0.66 / 0.33).
    """

    def test_default_thresholds_match_thirds(self) -> None:
        from gameplan.steps.do_jev_classify import _score_band
        assert _score_band(0.0) == "low"
        assert _score_band(0.32) == "low"
        assert _score_band(0.33) == "medium"
        assert _score_band(0.5) == "medium"
        assert _score_band(0.65) == "medium"
        assert _score_band(0.66) == "high"
        assert _score_band(1.0) == "high"

    def test_custom_high_threshold(self) -> None:
        from gameplan.steps.do_jev_classify import _score_band
        # Tighter "high" band: only ≥ 0.9 is high.
        assert _score_band(0.85, high=0.9, low=0.5) == "medium"
        assert _score_band(0.9, high=0.9, low=0.5) == "high"

    def test_custom_low_threshold(self) -> None:
        from gameplan.steps.do_jev_classify import _score_band
        # Looser "low" band: anything < 0.5 is low.
        assert _score_band(0.4, high=0.9, low=0.5) == "low"
        assert _score_band(0.5, high=0.9, low=0.5) == "medium"

    def test_extreme_thresholds_clamped(self) -> None:
        """Caller-validated at step entry, but defense-in-depth:
        out-of-range values are clamped so a bad plan still produces
        a routable outcome instead of crashing.
        """
        from gameplan.steps.do_jev_classify import _score_band
        # high=2.0 clamps to 1.0; low=0.5 unchanged. score 0.99 falls
        # in the medium band (≥ 0.5 and < 1.0) — the test asserts the
        # call does NOT crash and produces a routable outcome.
        assert _score_band(0.99, high=2.0, low=0.5) == "medium"
        # low=-1.0 clamps to 0.0; everything is at or above it, so a
        # score of 0.0 is "medium" (≥ low, < high).
        assert _score_band(0.0, high=0.9, low=-1.0) == "medium"
        # low > high → low clamped to high
        assert _score_band(0.5, high=0.3, low=0.7) in ("high", "medium")

    def test_state_keys_for_thresholds_listed_in_step_info(self) -> None:
        """step info should advertise the new state keys so operators
        can wire them in their plan YAML.
        """
        from gameplan.step_info import step_info
        info = step_info("do_jev_classify")
        assert "jev_score_high_threshold" in info.parameters
        assert "jev_score_low_threshold" in info.parameters


class TestScoreThresholdStepIntegration:
    """The step reads state.jev_score_high_threshold and
    state.jev_score_low_threshold and threads them into _score_band.
    Mocked HTTP; verifies the threshold wires through end-to-end.
    """

    def _patch_score_call(self, monkeypatch: pytest.MonkeyPatch, score: float) -> dict:
        from gameplan.steps import do_jev_classify as mod
        from gameplan.jev import NoulAnswer, ScoreAnswer  # noqa: F401

        payload = {
            "model": "jev-1.13.0",
            "answers": {
                "main": {
                    "score": score,
                    "legend": ["low", "medium", "high"],
                    "probabilities": {"low": 0.2, "medium": 0.3, "high": 0.5},
                    "confidence": 0.6,
                }
            },
            "usage": {"input_tokens": 100, "output_tokens": 0},
        }
        # Capture what the step called the API with.
        captured: dict = {"score": score}

        def fake_evaluate(self, state, questions, model="jev-latest"):  # noqa: ARG001
            captured["model"] = model
            return payload

        monkeypatch.setattr(mod.JevClient, "evaluate", fake_evaluate)
        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key")
        return captured

    def test_default_thresholds_route_score_correctly(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from gameplan.steps.do_jev_classify import DoJevClassifyStep
        # score 0.5 with default thresholds (0.66/0.33) → medium
        self._patch_score_call(monkeypatch, score=0.5)
        result = DoJevClassifyStep().run(
            {"jev_state": "x", "jev_question_type": "score",
             "jev_instructions": "x", "jev_levels": ["a", "b", "c"]},
            profiles=[],
        )
        assert result.outcome == "medium"

    def test_custom_high_threshold_routes_0_85_to_medium(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from gameplan.steps.do_jev_classify import DoJevClassifyStep
        self._patch_score_call(monkeypatch, score=0.85)
        result = DoJevClassifyStep().run(
            {"jev_state": "x", "jev_question_type": "score",
             "jev_instructions": "x", "jev_levels": ["a", "b", "c"],
             "jev_score_high_threshold": 0.9,
             "jev_score_low_threshold": 0.5},
            profiles=[],
        )
        # 0.85 < high(0.9), so → medium (not high with default 0.66)
        assert result.outcome == "medium"

    def test_invalid_high_threshold_clamped_not_crashed(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Bad plan YAML value doesn't crash the step — clamped.
        Defense-in-depth: even a 5.0 threshold should produce a
        routable outcome.
        """
        from gameplan.steps.do_jev_classify import DoJevClassifyStep
        self._patch_score_call(monkeypatch, score=0.5)
        result = DoJevClassifyStep().run(
            {"jev_state": "x", "jev_question_type": "score",
             "jev_instructions": "x", "jev_levels": ["a", "b", "c"],
             "jev_score_high_threshold": 5.0},  # invalid, but don't crash
            profiles=[],
        )
        # high=5.0 clamps to 1.0; 0.5 < 1.0 → medium (assuming default low=0.33)
        assert result.outcome == "medium"

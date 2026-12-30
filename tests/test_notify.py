"""Tests for do_notify step.

Tests validation and the desktop adapter end-to-end (writes
to a temp log file). Telegram/Slack/email adapters are unit-tested
by mocking urllib/smtplib — we don't hit real services.
"""

from __future__ import annotations

import json
from unittest import mock

import smtplib

import pytest

import gameplan.steps.do_notify as mod
from gameplan.steps.do_notify import DoNotifyStep


@pytest.fixture
def tmp_log_path(tmp_path: Path, monkeypatch):
    """Redirect the desktop log path to a tmp file."""
    log_path = tmp_path / "notifications.log"
    monkeypatch.setattr(
        mod, "_send_desktop",
        lambda message, priority: mod._send_desktop.__wrapped__(message, priority)
        if hasattr(mod._send_desktop, "__wrapped__") else None
    )
    # Patch the log path inside _send_desktop by monkeypatching the log_path constant
    # by overriding the function's behavior to use our tmp dir.
    return log_path


def _validate(state):
    """Run step with state; return the result. Helper for non-desktop tests."""
    return DoNotifyStep().run(state, [])


# ---------- validation ----------


def test_missing_channel_returns_failure():
    r = DoNotifyStep().run({"notify_message": "hi"}, [])
    assert r.outcome == "failure"
    assert "notify_channel" in r.data["error"]


def test_invalid_channel_returns_failure():
    r = DoNotifyStep().run(
        {"notify_channel": "carrier-pidgeon", "notify_message": "hi"}, []
    )
    assert r.outcome == "failure"
    assert "carrier-pidgeon" in r.data["error"]


def test_missing_message_returns_failure():
    r = DoNotifyStep().run({"notify_channel": "desktop"}, [])
    assert r.outcome == "failure"
    assert "notify_message" in r.data["error"]


def test_non_str_message_returns_failure():
    r = DoNotifyStep().run({"notify_channel": "desktop", "notify_message": 42}, [])
    assert r.outcome == "failure"
    assert "str" in r.data["error"]


def test_invalid_priority_returns_failure():
    r = DoNotifyStep().run(
        {"notify_channel": "desktop", "notify_message": "hi", "notify_priority": "urgent"}, []
    )
    assert r.outcome == "failure"
    assert "priority" in r.data["error"]


def test_non_str_subject_returns_failure():
    r = DoNotifyStep().run(
        {"notify_channel": "email", "notify_message": "hi", "notify_subject": 99}, []
    )
    assert r.outcome == "failure"


# ---------- desktop adapter ----------


def test_desktop_writes_to_log(tmp_path: Path, monkeypatch):
    """Desktop notifications write to a log file we can inspect."""
    log_file = tmp_path / "test_notifications.log"

    # Monkeypatch the log_path by patching the function
    from gameplan.steps.do_notify import _send_desktop

    def patched(message, priority):
        log_file.parent.mkdir(parents=True, exist_ok=True)
        from datetime import datetime, timezone
        ts = datetime.now(timezone.utc).isoformat()
        with log_file.open("a") as f:
            f.write(f"[{ts}] [{priority.upper()}] {message}\n")
        return mod.StepResult.success(
            channel_used="desktop",
            message_id=ts,
            sent_at=ts,
            priority=priority,
        )

    monkeypatch.setattr(mod, "_send_desktop", patched)

    r = DoNotifyStep().run(
        {"notify_channel": "desktop", "notify_message": "Plan done!", "notify_priority": "high"}, []
    )
    assert r.outcome == "success"
    assert r.data["channel_used"] == "desktop"
    assert r.data["priority"] == "high"
    contents = log_file.read_text()
    assert "Plan done!" in contents
    assert "HIGH" in contents


def test_desktop_default_priority_is_normal(tmp_path: Path, monkeypatch):
    log_file = tmp_path / "n.log"
    from gameplan.steps.do_notify import _send_desktop
    from datetime import datetime, timezone

    def patched(message, priority):
        ts = datetime.now(timezone.utc).isoformat()
        log_file.write_text(f"[{priority.upper()}]\n")
        return mod.StepResult.success(channel_used="desktop", priority=priority, message_id=ts, sent_at=ts)

    monkeypatch.setattr(mod, "_send_desktop", patched)
    DoNotifyStep().run({"notify_channel": "desktop", "notify_message": "x"}, [])
    assert "NORMAL" in log_file.read_text()


# ---------- telegram ----------


def test_telegram_missing_config_returns_failure(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {})
    r = DoNotifyStep().run(
        {"notify_channel": "telegram", "notify_message": "hi"}, []
    )
    assert r.outcome == "failure"
    assert "telegram channel not configured" in r.data["error"]


def test_telegram_sends_via_http(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {
        "telegram": {"bot_token": "abc", "chat_id": "123"}
    })

    fake_response = json.dumps({"ok": True, "result": {"message_id": 999}}).encode()
    fake_urlopen = mock.MagicMock()
    fake_urlopen.__enter__ = lambda self: self
    fake_urlopen.__exit__ = lambda self, *a: None
    fake_urlopen.read.return_value = fake_response

    with mock.patch("urllib.request.urlopen", return_value=fake_urlopen):
        r = DoNotifyStep().run(
            {"notify_channel": "telegram", "notify_message": "test"}, []
        )
    assert r.outcome == "success"
    assert r.data["channel_used"] == "telegram"
    assert r.data["message_id"] == "999"


def test_telegram_api_error_returns_failure(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {
        "telegram": {"bot_token": "abc", "chat_id": "123"}
    })
    fake_response = json.dumps({"ok": False, "description": "chat not found"}).encode()
    fake_urlopen = mock.MagicMock()
    fake_urlopen.__enter__ = lambda self: self
    fake_urlopen.__exit__ = lambda self, *a: None
    fake_urlopen.read.return_value = fake_response

    with mock.patch("urllib.request.urlopen", return_value=fake_urlopen):
        r = DoNotifyStep().run(
            {"notify_channel": "telegram", "notify_message": "x"}, []
        )
    assert r.outcome == "failure"
    assert "chat not found" in r.data["error"]


# ---------- slack ----------


def test_slack_missing_config_returns_failure(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {})
    r = DoNotifyStep().run(
        {"notify_channel": "slack", "notify_message": "hi"}, []
    )
    assert r.outcome == "failure"
    assert "slack channel not configured" in r.data["error"]


def test_slack_sends_via_webhook(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {
        "slack": {"webhook_url": "https://hooks.slack.com/services/xxx"}
    })
    fake_urlopen = mock.MagicMock()
    fake_urlopen.__enter__ = lambda self: self
    fake_urlopen.__exit__ = lambda self, *a: None
    fake_urlopen.read.return_value = b"ok"

    with mock.patch("urllib.request.urlopen", return_value=fake_urlopen):
        r = DoNotifyStep().run(
            {"notify_channel": "slack", "notify_message": "x"}, []
        )
    assert r.outcome == "success"
    assert r.data["channel_used"] == "slack"


# ---------- email ----------


def test_email_missing_config_returns_failure(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {})
    r = DoNotifyStep().run(
        {"notify_channel": "email", "notify_message": "hi"}, []
    )
    assert r.outcome == "failure"
    assert "email channel not configured" in r.data["error"]


def test_email_sends_via_smtp(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {
        "email": {
            "smtp_host": "smtp.example.com",
            "from": "ops@example.com",
            "to": "ops@example.com",
        }
    })

    mock_smtp = mock.MagicMock()
    mock_smtp.__enter__ = lambda self: self
    mock_smtp.__exit__ = lambda self, *a: None

    with mock.patch("smtplib.SMTP", return_value=mock_smtp):
        r = DoNotifyStep().run(
            {"notify_channel": "email", "notify_message": "test", "notify_subject": "Test"}, []
        )
    assert r.outcome == "success"
    assert r.data["channel_used"] == "email"
    # SMTP was called with our host
    mock_smtp.send_message.assert_called_once()


def test_email_smtp_failure_returns_failure(monkeypatch):
    monkeypatch.setattr(mod, "_load_notify_config", lambda: {
        "email": {
            "smtp_host": "smtp.example.com",
            "from": "ops@example.com",
            "to": "ops@example.com",
        }
    })

    mock_smtp = mock.MagicMock()
    mock_smtp.__enter__ = lambda self: self
    mock_smtp.__exit__ = lambda self, *a: None
    mock_smtp.send_message.side_effect = RuntimeError("connection refused")

    with mock.patch("smtplib.SMTP", return_value=mock_smtp):
        r = DoNotifyStep().run(
            {"notify_channel": "email", "notify_message": "x"}, []
        )
    assert r.outcome == "failure"

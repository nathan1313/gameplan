"""DoNotifyStep — send a notification to a configured channel.

Until now "plan completed" surfaces only in the run history DB
and the desktop UI. For overnight / long-running plans the
operator needs a push notification when:

- A plan hits needs_human and they're away from the machine
- A plan completes successfully after hours of work
- A do_check_budget fires
- A do_wait_for_human question is waiting

This step routes notifications to a configured channel
adapter. The default is "desktop" (no-op stub that records
the notification). Telegram, Slack, and email adapters can
be wired in via gameplan.notify_channels.

State keys read:
    state.notify_channel            "desktop" | "telegram" | "slack" | "email"
    state.notify_message            str (required)
    state.notify_subject            str (optional, email only)
    state.notify_priority           "low" | "normal" | "high" (default "normal")

State keys written (via StepResult.data):
    channel_used, message_id, sent_at

Outcomes:
    success         notification sent (or queued, for some channels)
    failure         channel not configured, credentials missing, IO error
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


from gameplan.step import Step, StepResult, step


_VALID_CHANNELS = ("desktop", "telegram", "slack", "email")
_VALID_PRIORITIES = ("low", "normal", "high")


# Channel config sourced from ~/.gameplan/notify.yaml
_NOTIFY_CONFIG_PATH = Path(os.environ.get("GAMEPLAN_NOTIFY_CONFIG", str(Path.home() / ".gameplan" / "notify.yaml")))


def _load_notify_config() -> dict:
    """Best-effort load of notify.yaml. Empty dict if missing."""
    if not _NOTIFY_CONFIG_PATH.exists():
        return {}
    try:
        # Lazy import: yaml is heavy
        import yaml
        return yaml.safe_load(_NOTIFY_CONFIG_PATH.read_text()) or {}
    except Exception:
        return {}


def _send_desktop(message: str, priority: str) -> StepResult:
    """Desktop notifications: write to ~/.gameplan/notifications.log
    and (when available) trigger macOS notification center."""
    log_path = Path.home() / ".gameplan" / "notifications.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    ts = datetime.now(timezone.utc).isoformat()
    entry = f"[{ts}] [{priority.upper()}] {message}\n"
    try:
        with log_path.open("a") as f:
            f.write(entry)
    except OSError as e:
        return StepResult.failure(
            error=f"could not write notification log: {e}",
            channel="desktop",
        )

    # Try macOS notification center (best-effort; never fail the step)
    if os.uname().sysname == "Darwin":
        try:
            import subprocess
            subprocess.run(
                [
                    "osascript", "-e",
                    f'display notification "{message[:200]}" with title "gameplan" subtitle "{priority}"',
                ],
                capture_output=True,
                timeout=5,
            )
        except Exception:
            pass  # desktop notifications are best-effort

    return StepResult.success(
        channel_used="desktop",
        message_id=ts,
        sent_at=ts,
        priority=priority,
        log_path=str(log_path),
    )


def _send_telegram(message: str, priority: str, config: dict) -> StepResult:
    tg = config.get("telegram") or {}
    bot_token = tg.get("bot_token")
    chat_id = tg.get("chat_id")
    if not bot_token or not chat_id:
        return StepResult.failure(
            error="telegram channel not configured (need bot_token + chat_id in notify.yaml)",
            channel="telegram",
        )

    try:
        import urllib.request
        import urllib.parse
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        payload = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": f"[{priority.upper()}] {message}",
        }).encode()
        req = urllib.request.Request(url, data=payload)
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = json.loads(resp.read())
            if not body.get("ok"):
                return StepResult.failure(
                    error=f"telegram API error: {body.get('description', 'unknown')}",
                    channel="telegram",
                )
            return StepResult.success(
                channel_used="telegram",
                message_id=str(body.get("result", {}).get("message_id", "")),
                sent_at=datetime.now(timezone.utc).isoformat(),
                priority=priority,
            )
    except Exception as e:
        return StepResult.failure(
            error=f"telegram send failed: {e}",
            channel="telegram",
        )


def _send_slack(message: str, priority: str, config: dict) -> StepResult:
    """Slack via incoming webhook (simplest)."""
    slack = config.get("slack") or {}
    webhook_url = slack.get("webhook_url")
    if not webhook_url:
        return StepResult.failure(
            error="slack channel not configured (need webhook_url in notify.yaml)",
            channel="slack",
        )

    try:
        import urllib.request
        payload = json.dumps({"text": f"[{priority.upper()}] {message}"}).encode()
        req = urllib.request.Request(
            webhook_url,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return StepResult.success(
                channel_used="slack",
                message_id=resp.headers.get("X-Request-Id", ""),
                sent_at=datetime.now(timezone.utc).isoformat(),
                priority=priority,
            )
    except Exception as e:
        return StepResult.failure(
            error=f"slack send failed: {e}",
            channel="slack",
        )


def _send_email(message: str, subject: Optional[str], priority: str, config: dict) -> StepResult:
    email_cfg = config.get("email") or {}
    smtp_host = email_cfg.get("smtp_host")
    from_addr = email_cfg.get("from")
    to_addr = email_cfg.get("to")
    if not (smtp_host and from_addr and to_addr):
        return StepResult.failure(
            error="email channel not configured (need smtp_host, from, to in notify.yaml)",
            channel="email",
        )

    try:
        import smtplib
        from email.message import EmailMessage

        msg = EmailMessage()
        msg["Subject"] = subject or f"[gameplan {priority}]"
        msg["From"] = from_addr
        msg["To"] = to_addr
        msg.set_content(message)

        smtp_port = int(email_cfg.get("smtp_port", 587))
        smtp_user = email_cfg.get("smtp_user")
        smtp_password = email_cfg.get("smtp_password")

        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
            server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(msg)

        return StepResult.success(
            channel_used="email",
            message_id=msg["Subject"],
            sent_at=datetime.now(timezone.utc).isoformat(),
            priority=priority,
        )
    except Exception as e:
        return StepResult.failure(
            error=f"email send failed: {e}",
            channel="email",
        )


def _validate_state(state: dict) -> StepResult | None:
    channel = state.get("notify_channel")
    if not channel:
        return StepResult.failure(error="notify_channel is required")
    if channel not in _VALID_CHANNELS:
        return StepResult.failure(
            error=f"notify_channel must be one of {_VALID_CHANNELS}, got {channel!r}"
        )

    message = state.get("notify_message")
    if not message or not isinstance(message, str):
        return StepResult.failure(
            error=f"notify_message is required and must be str, got {message!r}"
        )

    priority = state.get("notify_priority", "normal")
    if priority not in _VALID_PRIORITIES:
        return StepResult.failure(
            error=f"notify_priority must be one of {_VALID_PRIORITIES}, got {priority!r}"
        )

    subject = state.get("notify_subject")
    if subject is not None and not isinstance(subject, str):
        return StepResult.failure(
            error=f"notify_subject must be str, got {type(subject).__name__}"
        )

    return None


@step
class DoNotifyStep(Step):
    name = "do_notify"

    def run(self, state: dict, profiles: list) -> StepResult:
        bad = _validate_state(state)
        if bad is not None:
            return bad

        channel = state["notify_channel"]
        message = state["notify_message"]
        priority = state.get("notify_priority", "normal")
        subject = state.get("notify_subject")

        if channel == "desktop":
            return _send_desktop(message, priority)

        config = _load_notify_config()
        if channel == "telegram":
            return _send_telegram(message, priority, config)
        if channel == "slack":
            return _send_slack(message, priority, config)
        if channel == "email":
            return _send_email(message, subject, priority, config)

        return StepResult.failure(
            error=f"channel handler not implemented: {channel!r}",
            channel=channel,
        )

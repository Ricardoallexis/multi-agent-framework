# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Bounded, quota-free live plan readings from the installed Codex and Copilot CLIs."""
from __future__ import annotations

import json
import math
import re
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from ..executors import process
from .usage_sources import (CopilotQuota, FIVE_HOUR, PlanObservation, RateWindow, RESET_APP_EPOCH,
                            WEEKLY, parse_instant)

TIMEOUT_SECONDS = 8.0
MAX_OUTPUT_BYTES = 64 * 1024
MAX_MESSAGES = 64
_PLAN = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")


def _number(value: object, *, maximum: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value)
    except OverflowError:
        return None
    return result if math.isfinite(result) and result >= 0 and (maximum is None or result <= maximum) else None


def _note(app: str, reason: str) -> str:
    return f"source_unavailable: {app} live quota {reason}"


def parse_codex_response(message: object, now: datetime) -> tuple[PlanObservation | None, str | None]:
    """Extract only the rate-limit fields of the account/rateLimits/read reply."""
    result = message.get("result") if isinstance(message, Mapping) and message.get("id") == 2 else None
    limits = result.get("rateLimits") if isinstance(result, Mapping) else None
    if not isinstance(limits, Mapping):
        return None, _note("codex", "unreadable")
    windows = []
    for field, fallback in (("primary", FIVE_HOUR), ("secondary", WEEKLY)):
        row = limits.get(field)
        if not isinstance(row, Mapping):
            continue
        percent = _number(row.get("usedPercent"), maximum=100)
        minutes = _number(row.get("windowDurationMins"), maximum=60 * 24 * 30)
        reset = parse_instant(row.get("resetsAt"))
        if percent is None or minutes is None or reset is None:
            return None, _note("codex", "unreadable")
        duration = int(minutes) if minutes.is_integer() and minutes > 0 else None
        if duration is None:
            return None, _note("codex", "unreadable")
        name = {300: FIVE_HOUR, 10080: WEEKLY}.get(duration, fallback)
        windows.append(RateWindow(name, percent, reset, duration, RESET_APP_EPOCH))
    if not windows:
        return None, _note("codex", "unreadable")
    raw_plan = limits.get("planType")
    plan = raw_plan if isinstance(raw_plan, str) and _PLAN.fullmatch(raw_plan) else None
    raw_credits = limits.get("credits")
    credits = None
    if isinstance(raw_credits, Mapping):
        balance = raw_credits.get("balance")
        credits = {"has_credits": raw_credits.get("hasCredits") if isinstance(raw_credits.get("hasCredits"), bool) else None,
                   "unlimited": raw_credits.get("unlimited") if isinstance(raw_credits.get("unlimited"), bool) else None,
                   "balance": balance if isinstance(balance, str) and len(balance) <= 32 and
                   re.fullmatch(r"\d+(?:\.\d+)?", balance) else None}
    return PlanObservation("codex", "codex_app_server", now, plan=plan, windows=tuple(windows), credits=credits), None


def _framed_message(raw: bytes) -> tuple[dict[str, Any] | None, str | None]:
    position = 0
    for _ in range(MAX_MESSAGES):
        end = raw.find(b"\r\n\r\n", position)
        if end < 0 or end - position > 1024:
            break
        header = raw[position:end]
        lengths = [line[15:].strip() for line in header.split(b"\r\n") if line.lower().startswith(b"content-length:")]
        if len(lengths) != 1 or not lengths[0].isdigit():
            break
        size = int(lengths[0])
        start = end + 4
        if size > MAX_OUTPUT_BYTES or start + size > len(raw):
            break
        position = start + size
        try:
            message = json.loads(raw[start:position].decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError):
            continue
        if isinstance(message, dict) and message.get("id") == 1:
            return message, None
    return None, _note("copilot", "unreadable")


def parse_copilot_output(raw: bytes, now: datetime) -> tuple[CopilotQuota | None, str | None]:
    """Read Content-Length in bytes, skipping notifications before the quota reply."""
    if len(raw) > MAX_OUTPUT_BYTES:
        return None, _note("copilot", "oversized")
    message, note = _framed_message(raw)
    result = message.get("result") if message else None
    snapshots = result.get("quotaSnapshots") if isinstance(result, Mapping) else None
    premium = snapshots.get("premium_interactions") if isinstance(snapshots, Mapping) else None
    if not isinstance(premium, Mapping):
        return None, note or _note("copilot", "unreadable")
    entitlement = _number(premium.get("entitlementRequests"))
    used = _number(premium.get("usedRequests"))
    percent = _number(premium.get("remainingPercentage"), maximum=100)
    resets = parse_instant(premium.get("resetDate"))
    unlimited = premium.get("isUnlimitedEntitlement") is True
    if (premium.get("hasQuota") is False or resets is None or resets <= now
            or (not unlimited and (entitlement is None or used is None or percent is None))):
        return None, _note("copilot", "unreadable")
    remaining = entitlement - used if entitlement is not None and used is not None else None
    return CopilotQuota(now, resets, entitlement, remaining, percent, unlimited,
                        premium.get("overageAllowedWithExhaustedQuota") is True, now), None


def _empty_folder() -> tempfile.TemporaryDirectory[str]:
    """A new folder to run in. One that cannot be removed yet must not cost the answer that was already read."""
    return tempfile.TemporaryDirectory(prefix="multiagent-quota-", ignore_cleanup_errors=True)


@contextmanager
def _stopped_at_the_end() -> Iterator[list[process.ProcessHandle]]:
    """Stop the children before their folder is removed: Windows keeps the working folder of a live program."""
    children: list[process.ProcessHandle] = []
    try:
        yield children
    finally:
        for child in children:
            child.cancel()
            try:
                child.wait(timeout=5)
            except Exception:
                pass


def read_codex_live(executable: str, now: datetime) -> tuple[PlanObservation | None, str | None]:
    """Keep stdin open through both app-server requests; always stop the child we started."""
    try:
        with _empty_folder() as folder, _stopped_at_the_end() as children:
            handle = process.start([executable, "app-server"], cwd=Path(folder), stdin_text=None,
                                   timeout_seconds=TIMEOUT_SECONDS, output_cap_bytes=MAX_OUTPUT_BYTES, duplex=True)
            children.append(handle)
            deadline = time.monotonic() + TIMEOUT_SECONDS
            handle.write_line(json.dumps({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "multiagent", "version": "1"}}}))
            initialized = False
            for _ in range(MAX_MESSAGES):
                line = handle.read_line(timeout=max(0.01, deadline - time.monotonic()))
                if line is None:
                    break
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("id") == 1 and not initialized:
                    initialized = True
                    handle.write_line(json.dumps({"method": "initialized"}))
                    handle.write_line(json.dumps({"id": 2, "method": "account/rateLimits/read"}))
                elif message.get("id") == 2 and initialized:
                    return parse_codex_response(message, now)
            return None, _note("codex", "unreadable")
    except Exception:  # protocol and launch failures must not expose their raw text
        return None, _note("codex", "failed")


def read_copilot_live(executable: str, now: datetime) -> tuple[CopilotQuota | None, str | None]:
    """Ask the headless Copilot protocol for account quota without a model call."""
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "account.getQuota", "params": {}}, separators=(",", ":"))
    wire = f"Content-Length: {len(request.encode('utf-8'))}\r\n\r\n{request}"
    try:
        with _empty_folder() as folder:
            outcome = process.run([executable, "--headless", "--stdio", "--no-auto-update", "--log-level", "error"],
                                  cwd=Path(folder), stdin_text=wire, timeout_seconds=TIMEOUT_SECONDS,
                                  output_cap_bytes=MAX_OUTPUT_BYTES)
        if outcome.exit_code != 0 or outcome.timed_out or outcome.stdout_truncated:
            return None, _note("copilot", "failed")
        return parse_copilot_output(outcome.stdout_tail.encode("utf-8"), now)
    except Exception:  # protocol and launch failures must not expose their raw text
        return None, _note("copilot", "failed")

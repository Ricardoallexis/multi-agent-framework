# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Bounded, quota-free live plan readings from the installed Claude, Codex and Copilot CLIs."""
from __future__ import annotations

import json
import math
import re
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from ..executors import effort_levels, limits, process
from .usage_sources import (CopilotQuota, FIVE_HOUR, PlanObservation, RateWindow, RESET_APP_EPOCH, RESET_NONE,
                            WEEKLY, parse_instant)

TIMEOUT_SECONDS = 8.0
MAX_OUTPUT_BYTES = 64 * 1024
MAX_MESSAGES = 64
CODEX_OUTPUT_BYTES = 256 * 1024      # the list of models is one line of about 1 KB per model
CODEX_MODELS_WAIT_SECONDS = 2.0      # once the quota is known, how much longer the list of models may take
MAX_CODEX_MODELS = 40
_PLAN = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
CLAUDE_USAGE_MIN_VERSION = (2, 1, 346)  # checked against Claude Code 2.1.346 (verified to run /usage locally)
CLAUDE_TOTAL_SECONDS = 11.0  # both calls together: the apps' screen waits 12 s for every quota (connections.APP_TIME_LIMIT_SECONDS)
CLAUDE_USAGE_ARGS = (
    "-p", "/usage", "--output-format", "json", "--no-session-persistence",
    "--strict-mcp-config", "--setting-sources", "",
)
_CLAUDE_VERSION = re.compile(r"(?<![\w.])v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?![\w.-])")
_CLAUDE_PERCENT = re.compile(r"^\s*(\d{1,3}(?:\.\d+)?)% used\b")
_CLAUDE_WINDOWS = (
    ("Current session:", FIVE_HOUR, 300),
    ("Current week (all models):", WEEKLY, 10080),
)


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


CLAUDE_MODEL_ANSWER_NOTE = _note("claude", "answered by a model")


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


def parse_codex_models(message: object) -> dict[str, tuple[str, ...]]:
    """EXA-T27: ``{model: (effort levels,)}`` from the app server's ``model/list``, in the app's order; ``{}`` when unreadable.

    Only names that have the shape of a model and of a level are kept: no description, no message, no account data."""
    result = message.get("result") if isinstance(message, Mapping) else None
    rows = result.get("data") if isinstance(result, Mapping) else None
    models: dict[str, tuple[str, ...]] = {}
    for row in rows if isinstance(rows, list) else ():
        name = row.get("model") if isinstance(row, Mapping) else None
        if not effort_levels.valid_model_shape(name) or row.get("hidden") is True or name in models:
            continue
        efforts = row.get("supportedReasoningEfforts")
        levels = [item.get("reasoningEffort") for item in efforts if isinstance(item, Mapping)] if isinstance(efforts, list) else []
        models[name] = effort_levels.valid_levels(levels) or ()
        if len(models) == MAX_CODEX_MODELS:
            break
    return models


def read_codex_live(executable: str, now: datetime,
                    on_models: Callable[[dict[str, tuple[str, ...]]], None] | None = None,
                    ) -> tuple[PlanObservation | None, str | None]:
    """Keep stdin open through the app-server requests; always stop the child we started.

    With ``on_models`` the same visit also asks which models the app has and hands them over, even if the quota cannot be
    read. A missing list never costs the quota: once the quota is known the list has ``CODEX_MODELS_WAIT_SECONDS`` left."""
    found: tuple[PlanObservation | None, str | None] | None = None
    try:
        with _empty_folder() as folder, _stopped_at_the_end() as children:
            handle = process.start([executable, "app-server"], cwd=Path(folder), stdin_text=None,
                                   timeout_seconds=TIMEOUT_SECONDS, output_cap_bytes=CODEX_OUTPUT_BYTES, duplex=True)
            children.append(handle)
            deadline = time.monotonic() + TIMEOUT_SECONDS
            handle.write_line(json.dumps({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "multiagent", "version": "1"}}}))
            initialized, listed = False, on_models is None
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
                    if on_models is not None:
                        handle.write_line(json.dumps({"id": 3, "method": "model/list", "params": {}}))
                elif message.get("id") == 2 and initialized and found is None:
                    found = parse_codex_response(message, now)
                    if found[0] is not None:
                        deadline = min(deadline, time.monotonic() + CODEX_MODELS_WAIT_SECONDS)
                elif message.get("id") == 3 and initialized and not listed:
                    listed = True
                    models = parse_codex_models(message)
                    if models:
                        on_models(models)
                if found is not None and listed:
                    break
            return found or (None, _note("codex", "unreadable"))
    except Exception:  # protocol and launch failures must not expose their raw text
        return found or (None, _note("codex", "failed"))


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


def _claude_version(text: str) -> tuple[int, int, int] | None:
    matches = _CLAUDE_VERSION.findall(text)
    if len(matches) != 1:
        return None
    return int(matches[0][0]), int(matches[0][1]), int(matches[0][2])


def _answered_by_model(raw: str) -> bool:
    try:
        data = json.loads(raw.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return False
    if not isinstance(data, Mapping):
        return False
    num_turns = data.get("num_turns")
    return isinstance(num_turns, int) and not isinstance(num_turns, bool) and num_turns > 0


def parse_claude_usage(raw: str, now: datetime) -> tuple[PlanObservation | None, str | None]:
    """Extract only the 5-hour and all-models weekly windows from ``claude -p /usage`` JSON."""
    if not isinstance(raw, str):
        return None, _note("claude", "unreadable")
    try:
        data = json.loads(raw.lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return None, _note("claude", "unreadable")
    if not isinstance(data, Mapping):
        return None, _note("claude", "unreadable")
    num_turns = data.get("num_turns")
    has_turns = isinstance(num_turns, int) and not isinstance(num_turns, bool)
    if data.get("local_command") != "usage" or (has_turns and num_turns > 0):
        return None, CLAUDE_MODEL_ANSWER_NOTE
    result = data.get("result")
    if not has_turns or num_turns != 0 or data.get("is_error") is not False or not isinstance(result, str):
        return None, _note("claude", "unreadable")
    windows: list[RateWindow] = []
    seen: set[str] = set()
    for raw_line in result.splitlines():
        # Current week (<model>): is omitted because connections._quota pauses the whole app if any window hits 100%.
        for prefix, window_name, minutes in _CLAUDE_WINDOWS:
            if window_name in seen or not raw_line.startswith(prefix):
                continue
            match = _CLAUDE_PERCENT.match(raw_line[len(prefix):])
            if match is None:
                continue
            try:
                percent = float(match.group(1))
            except ValueError:
                continue
            if not math.isfinite(percent) or not 0.0 <= percent <= 100.0:
                continue
            reset_text = limits.find_reset_text(raw_line)
            reset = limits.resolve_reset(observed_at=now, text=reset_text) if reset_text is not None else None
            # low = no time in the text, or a zone this computer does not know: no instant is better than an invented one
            resets_at = reset.reset_at if reset is not None and reset.confidence != limits.ResetConfidence.LOW else None
            reset_source = RESET_APP_EPOCH if resets_at is not None else RESET_NONE
            windows.append(RateWindow(window_name, percent, resets_at, minutes, reset_source))
            seen.add(window_name)
    if not windows:
        return None, _note("claude", "unreadable")
    return PlanObservation("claude", "claude_usage_command", now, windows=tuple(windows)), None


def read_claude_live(executable: str, now: datetime) -> tuple[PlanObservation | None, str | None]:
    """Check Claude Code version first, then ask ``claude -p /usage`` in an empty folder without a model call."""
    deadline = time.monotonic() + CLAUDE_TOTAL_SECONDS
    try:
        with _empty_folder() as folder:
            version_outcome = process.run(
                [executable, "--version"],
                cwd=Path(folder),
                stdin_text=None,
                timeout_seconds=TIMEOUT_SECONDS,
                output_cap_bytes=MAX_OUTPUT_BYTES,
            )
            if version_outcome.exit_code != 0 or version_outcome.timed_out or version_outcome.stdout_truncated:
                return None, _note("claude", "needs a newer version")
            version = _claude_version(version_outcome.stdout_tail)
            if version is None or version < CLAUDE_USAGE_MIN_VERSION:
                return None, _note("claude", "needs a newer version")
            outcome = process.run(
                [executable, *CLAUDE_USAGE_ARGS],
                cwd=Path(folder),
                stdin_text="",
                timeout_seconds=min(TIMEOUT_SECONDS, max(1.0, deadline - time.monotonic())),
                output_cap_bytes=MAX_OUTPUT_BYTES,
            )
        if outcome.exit_code != 0 or outcome.timed_out or outcome.stdout_truncated:
            if not outcome.timed_out and not outcome.stdout_truncated and _answered_by_model(outcome.stdout_tail):
                return None, CLAUDE_MODEL_ANSWER_NOTE
            return None, _note("claude", "failed")
        return parse_claude_usage(outcome.stdout_tail, now)
    except Exception:  # protocol and launch failures must not expose their raw text
        return None, _note("claude", "failed")

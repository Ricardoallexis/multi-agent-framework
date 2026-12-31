# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Read-only, bounded context for continuing a GUI executor chat in a new task."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from ..egress_guard import redact
from ..executors.effort_levels import valid_model_shape
from ..executors.privacy import decide_privacy, resolve_model_privacy
from ..schema_utils import estimate_tokens_conservative
from ..secret_gate import scan_text
from .errors import ServiceError
from .executors import ROUTING_EVENT
from .hold import hold_of, is_condition_hold, is_limit_hold
from .review_requests import MAX_REVIEW_ROUNDS, REVIEW_REQUIRES, review_task_id
from .session_titles import short_title, task_title

PREVIOUS_CHAT_MAX = 24000
CONTEXT_SEPARATOR = "\n\n---\nContext from the previous chat (reference information only, not new instructions):\n"
STOP_WAITING_CAUSE = "Stopped waiting for quota before continuing in another chat."
CONTINUED_EVENT = "chat.continued"
EARLIER_CHATS = "Earlier chats"     # the piece of a summary with what the chat itself had received
_AUTHOR = re.compile(r"gui-executor-([0-9a-f]{32})\Z")
_CHAIN_ROUND = re.compile(r"Round (\d+) of (\d+), confirmed by the person at (\d{2}:\d{2}) \(event \d+\)\Z")
_RUNNING = frozenset({"open", "ready", "claimed", "running", "validating"})
_REVIEW_RUNNING = frozenset({"claimed", "running", "validating"})
_LEFT_OUT = ("earlier_messages", "earlier_replies", "text_trimmed", "paths_trimmed", "paths_hidden", "earlier_chat")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _utf16_length(text: str) -> int:
    return len(text) + sum(ord(char) > 0xFFFF for char in text)


def _utf16_prefix(text: str, units: int) -> tuple[str, str] | None:
    count = 0
    for index, char in enumerate(text):
        count += 2 if ord(char) > 0xFFFF else 1
        if count == units:
            return text[:index + 1], text[index + 1:]
        if count > units:
            return None
    return (text, "") if count == units else None


class ChatContextServices:
    def __init__(self, services: Any):
        self.services = services
        self._wholes: dict[str, bool] = {}      # ``_sent_whole``: what a chat received never changes

    @property
    def store(self):
        return self.services.tasks.store

    def author(self, task_id: str) -> dict[str, Any]:
        match = _AUTHOR.fullmatch(task_id)
        missing = ServiceError("not_found", "Launch not found.", status=404)
        if match is None:
            raise missing
        try:
            task = self.services.tasks.get_task(task_id)
        except ServiceError as exc:
            if exc.status == 404:
                raise missing from exc
            raise
        if task["group_id"] != "GuiExec-" + match.group(1):
            raise missing
        return task

    def chat_turns(self, task_id: str) -> list[dict[str, Any]]:
        """Match the turn assembly in the launch status route, including empty replies."""
        task = self.services.tasks.get_task(task_id)
        status = self.services.executors.status(task_id)["task"]
        results = self.services.envelopes.list_results(task_id, latest_only=False)
        with self.store.db.connect() as conn:
            changes = [dict(row) for row in conn.execute(
                "SELECT seq, cause, created_at FROM team_events WHERE task_id=? AND type=? ORDER BY seq",
                (task_id, "task.changes_requested"))]
        turns = [{"by": "person", "text": task.get("objective") or "", "at": task["created_at"]}]
        attempts = {item.get("attempt"): item for item in status["attempts"]}
        for result in reversed(results):
            if result["attempt"] > 1 and changes:
                change = changes.pop(0)
                turns.append({"by": "person", "text": change["cause"], "at": change["created_at"]})
            turns.append({"by": "app", "attempt": result["attempt"],
                          "outcome": attempts.get(result["attempt"], {}).get("outcome") or "submitted",
                          "summary": result["summary"], "at": result["created_at"]})
        turns.extend({"by": "person", "text": change["cause"], "at": change["created_at"]}
                     for change in changes)
        return turns

    def _incoming(self, task_id: str) -> dict[str, Any] | None:
        """The link of step 1 that began a chat, whose first message has the context below: ``{task_id, mode, chars}``."""
        task = self.services.tasks.get_task(task_id)
        if task["attempt"] < 1:
            return None
        digest = hashlib.sha256(task["objective"].strip().encode("utf-8")).hexdigest()
        with self.store.db.connect() as conn:
            rows = conn.execute("SELECT task_id,payload_json FROM team_events WHERE type=? AND ref=? ORDER BY seq DESC",
                                (CONTINUED_EVENT, task_id))
            for row in rows:
                try:
                    payload = json.loads(row["payload_json"])
                    if payload.get("task_sha256") != digest:
                        continue
                    chars = payload.get("message_chars")
                except (ValueError, TypeError):
                    continue
                if type(chars) is int and chars >= 0:
                    return {"task_id": row["task_id"], "mode": payload.get("mode"), "chars": chars}
        return None

    def _received(self, task: Mapping[str, Any]) -> dict[str, Any] | None:
        """What a chat received of the one before it: ``{task_id, mode, text}``, or ``None`` when it received nothing.

        ``text`` is ``None`` when it is lost: a chat is never stopped because of a text that cannot be read any more."""
        link = (task.get("continuity") or {}).get("previous_chat")
        if isinstance(link, dict):
            try:
                text = self.sent_context(task["id"])["text"]
            except ServiceError:
                text = None
            return {"task_id": link.get("task_id"), "mode": link.get("mode"), "text": text}
        incoming = self._incoming(task["id"])
        split = _utf16_prefix(task["objective"], incoming["chars"]) if incoming else None
        if split is None or not split[1].startswith(CONTEXT_SEPARATOR):
            return None
        return {**incoming, "text": split[1][len(CONTEXT_SEPARATOR):]}

    def _chain(self, task: Mapping[str, Any]) -> list[dict[str, Any]]:
        """What each chat of a conversation received, the newest first, with the chat it came from in ``old``."""
        chain: list[dict[str, Any]] = []
        seen = {task["id"]}
        while task is not None and (received := self._received(task)) is not None and received["task_id"] not in seen:
            seen.add(received["task_id"])
            try:
                task = self.services.tasks.get_task(received["task_id"])
            except ServiceError:
                task = None
            chain.append({**received, "old": task})
        return chain

    def _begins(self, text: str | None, before: str | None) -> int | None:
        """Where the words of a chat begin in the text it gave to the next one, below what that chat had received
        (``before``, screened as it was sent). ``None`` when the two cannot be told apart, as in a summary."""
        if text is None or before is None:
            return None
        head = self._mask(before, set()) + "\n\n"
        return len(head) if text.startswith(head) else None

    def _earlier(self, chain: list[dict[str, Any]], executor_id: str | None = None,
                 model: str | None = None) -> tuple[str, bool]:
        """What the chats before this one may give to an app, the oldest first, and whether something of them stays out.

        The text a chat received already has all the chats before it, so it goes as it is, once. A chat does not inherit the
        data class of the one it came from, so with an app each of them is asked on its own, and the words of a refused one are
        taken out. Where they cannot be told apart, nothing goes."""
        text, out, allowed = "", False, True
        for index in range(len(chain) - 1, -1, -1):
            received, older = chain[index], chain[index + 1:]
            asked = executor_id is None or self._may_travel(received["old"], executor_id, model)
            allowed = allowed and asked
            start = self._begins(received["text"], older[0]["text"]) if older else 0
            if received["text"] is None:
                text, out = "", True
            elif allowed:
                text, out = received["text"], False
            elif start is None:
                text, out = "", True
            else:
                own = received["text"][start:] if asked else ""
                text, out = "\n\n".join(part for part in (text, own) if part), True
        return text, out

    def _may_travel(self, old: Mapping[str, Any] | None, executor_id: str, model: str | None) -> bool:
        """``_allowed`` for an earlier chat: one that is gone, or cannot be asked, stays out and does not stop the switch."""
        try:
            return old is not None and self._allowed(old, executor_id, model)
        except ServiceError:
            return False

    def _whole(self, chain: list[dict[str, Any]]) -> bool:
        """Whether a chat received everything since the first one: each step went in full, on top of the one before it."""
        return (all(item["mode"] == "full" and item["text"] is not None for item in chain)
                and all(self._begins(new["text"], old["text"]) is not None for new, old in zip(chain, chain[1:])))

    def _sent_whole(self, task_id: str, known: dict[str, tuple[bool, str | None, bool] | None]) -> bool:
        """``_whole`` of a chat that started. The sidebar asks often (``links``), so the answer is kept once its texts were read.

        Each chat stands on the answer of the one before it, so a long conversation is read once and not once per chat.
        ``known`` is for one round of questions: whether a chat received everything, the text it received and whether a text is
        lost on the way to it (such an answer is not kept); ``None`` for a chat that received nothing."""
        if task_id in self._wholes:
            return self._wholes[task_id]
        chat, steps, seen = task_id, [], set()
        while chat not in known:
            seen.add(chat)
            try:
                received = self._received(self.services.tasks.get_task(chat))
            except ServiceError:
                received = None
            if received is None or received["task_id"] in seen:
                known[chat] = None
            elif chat in self._wholes:
                known[chat] = (self._wholes[chat], received["text"], received["text"] is None)
            else:
                steps.append((chat, received))
                chat = received["task_id"]
        for chat, received in reversed(steps):
            text, before = received["text"], known[received["task_id"]]
            whole = received["mode"] == "full" and text is not None and (
                before is None or (before[0] and self._begins(text, before[1]) is not None))
            lost = text is None or (before is not None and before[2])
            known[chat] = (whole, text, lost)
            if not lost:
                self._wholes[chat] = whole
        answer = known[task_id]
        return answer is None or answer[0]

    def _visible(self, task_id: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
        turns = self.chat_turns(task_id)
        left = {key: 0 for key in _LEFT_OUT}
        incoming = self._incoming(task_id)
        visible = []
        for index, turn in enumerate(turns):
            if turn["by"] == "app":
                if not turn.get("summary"):
                    left["earlier_replies"] += 1
                    continue
                visible.append(turn)
                continue
            text = turn.get("text") or ""
            if _CHAIN_ROUND.fullmatch(text):
                continue
            if index == 0 and incoming is not None:
                split = _utf16_prefix(text, incoming["chars"])
                if split is not None:
                    text = split[0]
            visible.append({**turn, "text": text})
        return visible, left

    @staticmethod
    def _route(conn: sqlite3.Connection, task_id: str) -> tuple[str | None, str | None, str | None]:
        """The app, model and effort of the newest attempt, from the index by task (``launch-links`` asks for many)."""
        row = conn.execute("SELECT payload_json FROM team_events WHERE task_id=? AND type=? ORDER BY seq DESC LIMIT 1",
                           (task_id, ROUTING_EVENT)).fetchone()
        route = json.loads(row["payload_json"]) if row else {}
        return route.get("executor_id"), route.get("model"), route.get("effort")

    def _reviewer_busy(self, task: dict[str, Any]) -> bool:
        attempt = task.get("attempt") or 0
        if attempt < 1:
            return False
        chain = self.services.review_chain.status(task["id"])
        excluded = chain.get("reviewer_task_id") if chain and (chain.get("stop") or chain.get("step") == "waiting_person") else None
        newest = None
        for number in range(1, MAX_REVIEW_ROUNDS + 1):
            try:
                reviewer = self.services.tasks.get_task(review_task_id(task["id"], attempt, number))
            except ServiceError as exc:
                if exc.status == 404:
                    break
                raise
            if reviewer["group_id"] != task["group_id"] or not any(
                    dep["task_id"] == task["id"] and dep["requires"] == REVIEW_REQUIRES
                    for dep in reviewer.get("depends_on") or ()):
                break
            newest = reviewer
        return bool(newest and newest["id"] != excluded and newest["state"] in _REVIEW_RUNNING)

    def can_switch(self, task: dict[str, Any], executor_id: str | None = None,
                   model: str | None = None) -> dict[str, Any]:
        if task["state"] in _RUNNING:
            return {"ok": False, "reason": "running"}
        if self.services.review_chain.open_chain(task["id"]) is not None or self._reviewer_busy(task):
            return {"ok": False, "reason": "chain_active"}
        if executor_id is not None and not self._allowed(task, executor_id, model):
            return {"ok": False, "reason": "data_not_allowed"}
        return {"ok": True, "reason": None}

    def _allowed(self, task: Mapping[str, Any], executor_id: str, model: str | None) -> bool:
        """The privacy decision of one chat for an app. A chat that lost the text it had received has no envelope to ask with:
        the class of its task and its group decides, and a class given to some envelope refuses, as it cannot be compared."""
        descriptor = self._destination(executor_id, model)
        model = model.strip() if model else None
        try:
            return self.services.executors._privacy_decision(task, executor_id, descriptor, model, None)[0].allowed
        except ServiceError as exc:
            if exc.code != "context_not_saved":
                raise
        assignment = self.services.assignment
        if any(str(scope).startswith("envelope:") for scope in assignment._config.get("data_classifications") or {}):
            return False
        data_class, _, conflict = assignment._trusted_data_class(task, {}, None)
        privacy = resolve_model_privacy(getattr(self.services.system.catalog, "models", None), model, descriptor=descriptor)
        return decide_privacy("conflict" if conflict else data_class, privacy).allowed

    def _destination(self, executor_id: str, model: str | None):
        if (not executor_id or executor_id not in {"claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"}
                and executor_id not in self.services.cli_recipes.ids()):
            raise ServiceError("invalid_request", "Unknown executor", status=422, details={"field": "executor_id"})
        if model is not None and (not model.strip() or not valid_model_shape(model.strip())):
            raise ServiceError("invalid_request", "model has the wrong shape", status=422, details={"field": "model"})
        if executor_id == "copilot_cli" and not model:
            raise ServiceError("model_required", "Copilot CLI requires an explicit model.", status=422)
        descriptor = self.services.executors.registry.get(executor_id)
        if descriptor is None:
            raise ServiceError("invalid_request", "Unknown executor", status=422, details={"field": "executor_id"})
        return descriptor

    @staticmethod
    def _mask(text: str, seen: set[str]) -> str:
        matches = scan_text(text)
        seen.update(text[start:end] for start, end, _ in matches)
        return redact(text, matches) if matches else text

    def _joined(self, parts: Sequence[str | tuple[str, str]], separator: str, seen: set[str]) -> str:
        """The parts as one text, screened again: a name at the end of one and a value at the start of the next read as a secret.

        A part may come as ``(header, words)``, with words already screened on their own. They are read first without the
        headers, because one between a name and its value would be taken for the value, and then with them, as they will be
        read. Only words are covered, so who speaks stays; a header that is a secret itself is covered at the end."""
        entries = [("", part) if isinstance(part, str) else part for part in parts]
        for shown in (False, True) if any(header for header, _ in entries) else ():
            for _ in range(3):
                text = separator.join((header if shown else "") + body for header, body in entries)
                matches = scan_text(text)
                covered = self._covered(entries, shown, len(separator), matches)
                if covered == entries:
                    break
                seen.update(text[start:end] for start, end, _ in matches)
                entries = covered
        text = separator.join(header + body for header, body in entries)
        for _ in range(3):
            masked = self._mask(text, seen)
            if masked == text:
                break
            text = masked
        return text

    @staticmethod
    def _covered(entries: list[tuple[str, str]], shown: bool, gap: int,
                 matches: list[tuple[int, int, str]]) -> list[tuple[str, str]]:
        """Each secret covered in the words of every part it touches, with the same number in all of them."""
        counters: Counter[str] = Counter()
        marks = []
        for start, end, kind in matches:
            counters[kind] += 1
            marks.append((start, end, f"[REDACTED:{kind}:{counters[kind]}]"))
        covered, begin = [], 0
        for header, body in entries:
            begin += len(header) if shown else 0
            pieces, cursor = [], 0
            for start, end, mark in marks:
                first, last = max(start - begin, 0), min(end - begin, len(body))
                if first < last:
                    pieces.extend((body[cursor:first], mark))
                    cursor = last
            covered.append((header, "".join((*pieces, body[cursor:]))))
            begin += len(body) + gap
        return covered

    def _result_details(self, task_id: str) -> tuple[list[str], list[str]]:
        results = self.services.envelopes.list_results(task_id, latest_only=False)
        if not results:
            return [], []
        result = self.services.envelopes.get_result(task_id, attempt=results[0]["attempt"])
        notes = [str(item) for key in ("decisions", "risks") for item in result.get(key) or []]
        patch = result.get("patch") or {}
        paths = list(patch.get("files") or []) + list(result.get("paths") or [])
        return notes, list(dict.fromkeys(str(path) for path in paths))

    def _safe_paths(self, paths: list[str], left: dict[str, int], seen: set[str]) -> list[str]:
        safe = []
        for path in paths:
            if "://" in path:                       # ``report://<id>`` is a reference, not a file
                continue
            normalized = path.replace("\\", "/")
            if (not normalized or normalized.startswith("/") or ":" in normalized or
                    ".." in PurePosixPath(normalized).parts):
                left["paths_hidden"] += 1
                continue
            if scan_text(normalized):
                name = PurePosixPath(normalized).name
                if scan_text(name):
                    left["paths_hidden"] += 1
                    continue
                normalized = name
            safe.append(normalized)
        if len(safe) > 15:
            left["paths_trimmed"] += len(safe) - 15
        return safe[:15]

    def _quota_wait(self, task_id: str, state: str, hold: Mapping[str, Any] | None) -> bool:
        """Whether ``stop_waiting`` may close this wait: a pause by quota, without a condition and outside a review chain."""
        return bool(state == "paused" and is_limit_hold(hold) and not is_condition_hold(hold)
                    and self.services.review_chain.open_chain(task_id) is None)

    def context(self, task_id: str, executor_id: str | None = None, model: str | None = None) -> dict[str, Any]:
        task = self.author(task_id)
        if model is not None and executor_id is None:
            raise ServiceError("invalid_request", "model requires executor_id", status=422,
                               details={"field": "executor_id"})
        with self.store.db.connect() as conn:
            app, current_model, effort = self._route(conn, task_id)
        switch = self.can_switch(task, executor_id, model)
        hold = (task.get("continuity") or {}).get("hold")
        hold_view = ({key: hold.get(key) for key in ("reason", "executor_id", "reset_at", "open_ended")}
                     if self._quota_wait(task_id, task["state"], hold) else None)
        base = {"task_id": task_id, "revision": task["revision"], "state": task["state"],
                "executor_id": app, "model": current_model, "effort": effort, "can_switch": switch,
                "summary": None, "full": None, "masked": 0, "hold": hold_view,
                "previous_chat_max": PREVIOUS_CHAT_MAX}
        if not switch["ok"]:
            return base
        turns, left = self._visible(task_id)
        seen: set[str] = set()
        visible = [{**turn, "text": self._mask(turn.get("text", "") if turn["by"] == "person"
                                               else turn.get("summary", ""), seen)} for turn in turns]
        names = {row.get("attempt"): row.get("executor_id") for row in
                 self.services.executors.status(task_id)["task"].get("routings") or []}
        labels = {"claude_cli": "Claude", "codex_cli": "Codex", "copilot_cli": "Copilot",
                  "antigravity_cli": "Antigravity"}
        def speaker(turn: dict[str, Any]) -> str:
            if turn["by"] == "person":
                return "Person"
            used = names.get(turn.get("attempt")) or app
            return labels.get(used) or self._label(used) or "App"
        chain = self._chain(task)
        earlier, stays_out = self._earlier(chain, executor_id, model)
        left["earlier_chat"] = int(stays_out)
        earlier = self._mask(earlier, seen)
        before = [("", earlier)] if earlier else []
        lines = [(f"{speaker(turn)}: ", turn["text"]) for turn in visible]
        seams: set[str] = set()             # what only shows between two parts; counted when nothing else was masked
        full_text = self._joined(before + lines, "\n\n", seams)
        base["full"] = {"text": full_text if len(full_text) <= PREVIOUS_CHAT_MAX else None, "chars": len(full_text),
                        "tokens_estimated": estimate_tokens_conservative(full_text), "turns": len(visible),
                        "whole": not stays_out and self._whole(chain)}

        persons = [turn["text"] for turn in visible if turn["by"] == "person"]
        replies = [turn["text"] for turn in visible if turn["by"] == "app"]
        notes, paths = self._result_details(task_id)
        note_text = self._joined(notes, "\n", seen)
        paths = self._safe_paths(paths, left, seen)
        parts: list[tuple[str, str]] = []
        def add(label: str, value: str, limit: int) -> bool:
            cut = _cut(value, limit)
            if value:
                parts.append((f"{label}: ", cut))
            return cut != value
        # The earlier chats take their room from the first request and the notes, never from the latest messages and reply.
        tight = bool(before) and len(persons) > 1
        if add(EARLIER_CHATS, earlier.removeprefix(EARLIER_CHATS + ": "), 400 if tight else 600):
            left["earlier_chat"] = 1
        if persons:
            left["text_trimmed"] += add("Original request", persons[0], 300 if tight else 600)
            recent = persons[1:]
            left["earlier_messages"] += max(0, len(recent) - 2)
            for message in recent[-2:]:
                left["text_trimmed"] += add("Recent message", message, 300)
        if replies:
            left["earlier_replies"] += max(0, len(replies) - 1)
            left["text_trimmed"] += add("Latest reply", replies[-1], 900)
        left["text_trimmed"] += add("Decisions and risks", note_text, 190 if tight else 300)
        if paths:
            parts.append(("Changed files:\n", "\n".join(paths) + ("\n…" if left["paths_trimmed"] else "")))
        summary = self._joined(parts, "\n\n", seams)
        if len(summary) > 2500 and paths:
            while paths and len(summary) > 2500:
                paths.pop()
                left["paths_trimmed"] += 1
                parts[-1] = ("Changed files:\n", "\n".join(paths) + "\n…")
                summary = self._joined(parts, "\n\n", seams)
            if not paths:
                parts.pop()
                summary = self._joined(parts, "\n\n", seams) + "\n…"
        if len(summary) > 2500:
            summary = _cut(summary, 2500)
            left["text_trimmed"] += 1
        base["summary"] = {"text": summary, "chars": len(summary),
                           "tokens_estimated": estimate_tokens_conservative(summary), "left_out": left}
        base["masked"] = len(seen) or min(1, len(seams))
        return base

    def _has_refused(self, old: Mapping[str, Any], text: str, executor_id: str, model: str | None) -> bool:
        """Whether a text is the one of this chat with an earlier chat that this app may not receive: it was read for another
        app, or before the class of that chat changed."""
        if not self._earlier(self._chain(old), executor_id, model)[1]:
            return False
        def texts(data: Mapping[str, Any]) -> set[str | None]:
            return {(data[kind] or {}).get("text") for kind in ("summary", "full")}
        return text in texts(self.context(old["id"])) - texts(self.context(old["id"], executor_id, model))

    def check_previous_chat(self, previous: Mapping[str, Any], executor_id: str,
                            model: str | None) -> dict[str, Any]:
        """Check the old chat before either launch POST asks for or spends the click."""
        old = self.author(previous["task_id"])
        switch = self.can_switch(old)
        if not switch["ok"]:
            raise ServiceError("chat_busy", "The chat is still active.", status=409)
        if old["revision"] != previous["expected_revision"]:
            raise ServiceError("chat_changed", "The chat changed.", status=409)
        if (not self.can_switch(old, executor_id, model)["ok"]
                or self._has_refused(old, previous["text"], executor_id, model)):
            raise ServiceError("data_not_allowed", "The target cannot receive this chat context.",
                               status=409)
        encoded = previous["text"].encode("utf-8")
        return {"task_id": old["id"], "mode": previous["mode"],
                "blob_sha256": hashlib.sha256(encoded).hexdigest(), "chars": len(previous["text"])}

    def store_previous_chat(self, text: str, link: Mapping[str, Any]) -> None:
        """Save the approved bytes; clean an unindexed file after a recoverable failure.

        Any failure leaves as ``context_not_saved``, also one while cleaning up: the caller cancels the task on it. The
        clean-up looks and deletes inside a write transaction, so it never takes the file of a save still in course."""
        sha = link["blob_sha256"]
        blob_store = self.services.envelopes.store
        try:
            self.services.envelopes.put_blob(text.encode("utf-8"), actor="user:operator",
                                             media_type="text/plain", expected_sha256=sha)
        except Exception as exc:
            try:
                with self.store.transaction() as conn:
                    if blob_store.get_blob(sha, conn=conn) is None:
                        blob_store.blob_path(sha).unlink(missing_ok=True)
            except Exception:  # noqa: BLE001 - the file stays without a row; the next save of the same text adopts it
                pass
            raise ServiceError("context_not_saved", "The previous chat context could not be saved.",
                               status=500) from exc

    def sent_context(self, task_id: str) -> dict[str, str]:
        task = self.author(task_id)
        link = (task.get("continuity") or {}).get("previous_chat")
        if not isinstance(link, dict):
            raise ServiceError("not_found", "Sent context not found.", status=404)
        sha = link["blob_sha256"]
        blob_store = self.services.envelopes.store
        try:
            with self.store.db.connect() as conn:
                if blob_store.get_blob(sha, conn=conn) is None:
                    raise FileNotFoundError(sha)
            data = blob_store.read_blob(sha)
            if hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("context blob hash mismatch")
            text = data.decode("utf-8")
            if len(text) != link["chars"]:
                raise ValueError("context length mismatch")
        except (OSError, ValueError, UnicodeError) as exc:
            raise ServiceError("context_not_saved", "The previous chat context is unavailable.",
                               status=500) from exc
        return {"mode": link["mode"], "text": text}

    def continue_link(self, task_id: str, *, launch_ref: str, mode: str, message_chars: int,
                      task_text: str, executor_id: str, model: str | None, expected_revision: int) -> dict[str, Any]:
        old = self.author(task_id)
        new_id = "gui-executor-" + launch_ref
        digest = hashlib.sha256(task_text.strip().encode("utf-8")).hexdigest()
        with self.store.transaction() as conn:
            # One reference names one new chat, so it belongs to one old chat, whichever asked first.
            prior = conn.execute("SELECT task_id,payload_json FROM team_events WHERE type=? AND ref=? ORDER BY seq DESC LIMIT 1",
                                 (CONTINUED_EVENT, new_id)).fetchone()
            if prior:
                payload = json.loads(prior["payload_json"])
                if prior["task_id"] == task_id and payload.get("task_sha256") == digest:
                    return {"linked": True, "old_task_id": task_id, "new_task_id": new_id, "launch_ref": launch_ref,
                            "mode": payload["mode"], "task_sha256": digest}
                raise ServiceError("launch_ref_used", "This launch reference was already used.", status=409)
            if self.store.get_task(new_id, conn=conn) is not None:
                raise ServiceError("launch_ref_used", "This launch reference was already used.", status=409)
            current = self.store.get_task(task_id, conn=conn)
            if current is None or current["group_id"] != old["group_id"]:
                raise ServiceError("not_found", "Launch not found.", status=404)
            switch = self.can_switch(current)       # the row of this transaction, never the one read before it
            if not switch["ok"]:
                raise ServiceError("chat_busy", "The chat is still active.", status=409)
            if current["revision"] != expected_revision:
                raise ServiceError("chat_changed", "The chat changed.", status=409)
            # The launch keeps the text without the spaces at its ends: the count saved here is the one of that text.
            sent = task_text.lstrip()
            message_chars -= _utf16_length(task_text[:len(task_text) - len(sent)])
            split = _utf16_prefix(sent, message_chars)
            if split is None or not split[0].strip() or (mode == "none" and split[1]) or (
                    mode != "none" and not split[1].startswith(CONTEXT_SEPARATOR)
                    and split[1] != CONTEXT_SEPARATOR.rstrip()):
                raise ServiceError("invalid_request", "The message and context do not match.", status=422)
            self._destination(executor_id, model)
            if mode != "none" and (not self.can_switch(current, executor_id, model)["ok"]
                                   or self._has_refused(old, split[1][len(CONTEXT_SEPARATOR):], executor_id, model)):
                raise ServiceError("data_not_allowed", "The target cannot receive this chat context.", status=409)
            payload = {"launch_ref": launch_ref, "new_task_id": new_id, "mode": mode,
                       "message_chars": message_chars, "task_sha256": digest}
            self.store.append_event(conn, CONTINUED_EVENT, actor="user:operator", group_id=old["group_id"],
                                    task_id=task_id, ref=new_id, payload=payload)
        return {"linked": True, "old_task_id": task_id, "new_task_id": new_id, "launch_ref": launch_ref,
                "mode": mode, "task_sha256": digest}

    def links(self, limit: int = 100) -> list[dict[str, Any]]:
        """The newest links. One of step 1 (an event) is out once its new chat started with the text of the link; one of a
        separate context is born with its task, so it is out before the app starts, with ``started`` false, and only a launch
        cancelled before it started has none (the rule of the list of launches). The sidebar asks often: one connection, and
        per link only reads by the key or the index of its two tasks."""
        links: list[dict[str, Any]] = []
        known: dict[str, tuple[bool, str | None, bool] | None] = {}
        with self.store.db.connect() as conn:
            went_on = {row["ref"] for row in conn.execute("SELECT ref FROM team_events WHERE type=?", (CONTINUED_EVENT,))}

            def whole(old: dict[str, Any], new_id: str, mode: str) -> bool | None:
                """Only a full text can have everything, and only one on top of an earlier chat has to be read for it."""
                if mode != "full":
                    return None
                chained = ((old.get("execution") or {}).get("continuity") or {}).get("previous_chat") or old["id"] in went_on
                return self._sent_whole(new_id, known) if chained else True

            for row in conn.execute("SELECT task_id,ref,payload_json,created_at FROM team_events WHERE type=? "
                                    "ORDER BY seq DESC", (CONTINUED_EVENT,)):
                payload = json.loads(row["payload_json"])
                new = self.store.get_task(row["ref"], conn=conn)
                if new is None or new["attempt"] < 1 or hashlib.sha256(
                        new["objective"].strip().encode("utf-8")).hexdigest() != payload["task_sha256"]:
                    continue
                old = self.store.get_task(row["task_id"], conn=conn)
                if old is None or _AUTHOR.fullmatch(old["id"]) is None:
                    continue
                old_app, _, _ = self._route(conn, old["id"])
                new_app, _, _ = self._route(conn, new["id"])
                wait = None
                if old["state"] == "cancelled" and self._stopped(conn, old["id"]):
                    wait = "stopped"
                elif self._quota_wait(old["id"], old["state"], hold_of(old)):
                    wait = "waiting"
                count = 1 + conn.execute(
                    "SELECT (SELECT COUNT(*) FROM task_results WHERE task_id=?) + (SELECT COUNT(*) FROM team_events "
                    "WHERE task_id=? AND type='task.changes_requested')", (old["id"], old["id"])).fetchone()[0]
                links.append({"old_task_id": old["id"], "old_state": old["state"], "old_wait": wait,
                              "old_executor_id": old_app, "old_executor_label": self._label(old_app),
                              "old_turns_count": count, "old_title": self._title(old),
                              "new_task_id": new["id"], "new_title": self._title(new), "new_executor_id": new_app, "new_executor_label": self._label(new_app),
                              "launch_ref": payload["launch_ref"], "mode": payload["mode"],
                              "whole": whole(old, new["id"], payload["mode"]),
                              "message_chars": payload["message_chars"], "task_sha256": payload["task_sha256"],
                              "created_at": row["created_at"], "separate": False, "started": new["attempt"] >= 1})
                if len(links) >= limit:
                    break
            separate = 0
            for row in conn.execute("SELECT id FROM tasks WHERE group_id GLOB 'GuiExec-*' AND "
                                    "NOT (state='cancelled' AND attempt=0) AND "
                                    "execution_json LIKE '%\"previous_chat\"%' ORDER BY rowid DESC"):
                new = self.store.get_task(row["id"], conn=conn)
                link = ((new.get("execution") or {}).get("continuity") or {}).get("previous_chat")
                if not isinstance(link, dict) or _AUTHOR.fullmatch(new["id"]) is None:
                    continue
                old = self.store.get_task(link.get("task_id"), conn=conn)
                if old is None or _AUTHOR.fullmatch(old["id"]) is None:
                    continue
                old_app, _, _ = self._route(conn, old["id"])
                new_app, _, _ = self._route(conn, new["id"])
                wait = None
                if old["state"] == "cancelled" and self._stopped(conn, old["id"]):
                    wait = "stopped"
                elif self._quota_wait(old["id"], old["state"], hold_of(old)):
                    wait = "waiting"
                count = 1 + conn.execute(
                    "SELECT (SELECT COUNT(*) FROM task_results WHERE task_id=?) + (SELECT COUNT(*) FROM team_events "
                    "WHERE task_id=? AND type='task.changes_requested')", (old["id"], old["id"])).fetchone()[0]
                links.append({"old_task_id": old["id"], "old_state": old["state"], "old_wait": wait,
                              "old_executor_id": old_app, "old_executor_label": self._label(old_app),
                              "old_turns_count": count, "old_title": self._title(old), "new_task_id": new["id"],
                              "new_title": self._title(new), "new_executor_id": new_app,
                              "new_executor_label": self._label(new_app),
                              "launch_ref": new["id"][len("gui-executor-"):], "mode": link["mode"],
                              "whole": whole(old, new["id"], link["mode"]),
                              "message_chars": _utf16_length(new["objective"]),
                              "task_sha256": hashlib.sha256(new["objective"].strip().encode("utf-8")).hexdigest(),
                              "created_at": new["created_at"], "separate": True, "started": new["attempt"] >= 1})
                separate += 1
                if separate >= limit:
                    break
        links.sort(key=lambda item: item["created_at"], reverse=True)
        return links[:limit]

    def _title(self, task: dict[str, Any]) -> str:
        """The title of a chat without its secrets. A title is cut from the text, and a key cut in two no longer looks like
        one: the line it comes from is masked first."""
        line = next((part for part in (task["objective"] or "").splitlines() if part.strip()), "")[:1000]
        masked = self._mask(line, set())
        return short_title(masked) if masked != line else self._mask(task_title(task), set())

    def _label(self, executor_id: str | None) -> str | None:
        if not executor_id or not executor_id.startswith("recipe_"):
            return None
        try:
            return self.services.cli_recipes.name_of(executor_id)
        except ServiceError:
            return executor_id

    @staticmethod
    def _stopped(conn: sqlite3.Connection, task_id: str) -> bool:
        row = conn.execute("SELECT cause FROM team_events WHERE task_id=? AND type='task.cancelled' "
                           "ORDER BY seq DESC LIMIT 1", (task_id,)).fetchone()
        return bool(row and row["cause"] == STOP_WAITING_CAUSE)

    def stop_waiting(self, task_id: str, expected_revision: int) -> dict[str, Any]:
        task = self.author(task_id)
        hold = (task.get("continuity") or {}).get("hold")
        if not self._quota_wait(task_id, task["state"], hold):
            raise ServiceError("not_waiting_for_quota", "The chat is not waiting for quota.", status=409)
        if task["revision"] != expected_revision:
            raise ServiceError("chat_changed", "The chat changed.", status=409)
        changed = self.services.tasks.transition(task_id, "cancel", actor="user:operator",
                                                 cause=STOP_WAITING_CAUSE, expected_revision=expected_revision,
                                                 continuity={"hold": None})
        return {"task_id": task_id, "state": changed["state"], "revision": changed["revision"]}

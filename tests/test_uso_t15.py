# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T15: incremental Claude limits and honest usage pace, using synthetic files only."""
from __future__ import annotations

import builtins
import json
import os
import shutil
import subprocess
import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest

from multiagent.sessions import usage_sources as sources
from multiagent.gui import STATIC_DIR


def at(day: int) -> datetime:
    return datetime(2026, 10, day, tzinfo=timezone.utc)


def line(day: int, kind: str = "five_hour") -> bytes:
    record = {"timestamp": f"2026-10-{day:02d}T12:00:00Z", "quotaLimits": {
        "status": "rejected", "rateLimitType": kind, "resetsAt": 1792000000}}
    return (json.dumps(record) + "\n").encode()


def file_at(home: Path) -> Path:
    path = home / "projects" / "p" / "chat.jsonl"
    path.parent.mkdir(parents=True)
    return path


def fresh(home: Path, since: datetime, tmp_path: Path):
    other = tmp_path / "fresh" / uuid.uuid4().hex
    other.parent.mkdir(exist_ok=True)
    shutil.copytree(home, other)
    return sources.read_claude_limit_hits(other, since)


def test_second_call_opens_no_transcript_and_since_is_independent(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    path = file_at(home)
    path.write_bytes(line(10) + line(11, "seven_day"))
    opened = []
    real_open = builtins.open

    def counted(file, *args, **kwargs):
        if str(file) == str(path):
            opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", counted)
    assert len(sources.read_claude_limit_hits(home, at(9))[0]) == 2
    assert len(sources.read_claude_limit_hits(home, at(11))[0]) == 1
    assert len(sources.read_claude_limit_hits(home, at(9))[0]) == 2
    assert opened == [str(path)]


def test_growth_partial_truncate_replace_and_delete_match_fresh_scan(tmp_path):
    home = tmp_path / "claude"
    path = file_at(home)
    part = line(12, "seven_day")
    path.write_bytes(line(10) + part[: len(part) // 2])
    since = at(9)

    def same():
        assert sources.read_claude_limit_hits(home, since) == fresh(home, since, tmp_path)

    same()
    with path.open("ab") as handle:
        handle.write(part[len(part) // 2:])
    same()
    path.write_bytes(line(11))
    same()
    before = path.stat()
    replacement = line(13)
    replacement = replacement.ljust(before.st_size, b" ") if len(replacement) <= before.st_size else replacement
    path.unlink()
    path.write_bytes(replacement)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    same()
    path.unlink()
    assert sources.read_claude_limit_hits(home, since) == ([], [])


def test_concurrent_calls_share_one_scan(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    path = file_at(home)
    path.write_bytes(line(10))
    opened = 0
    real_open = builtins.open
    barrier = threading.Barrier(3)

    def slow_open(file, *args, **kwargs):
        nonlocal opened
        if str(file) == str(path):
            opened += 1
            time.sleep(0.05)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", slow_open)
    def read():
        barrier.wait()
        return sources.read_claude_limit_hits(home, at(9))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(read), pool.submit(read)
        barrier.wait()
        assert first.result() == second.result()
    assert opened == 1


def test_valid_final_line_and_bounded_file_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "_CLAUDE_LIMIT_CACHE_MAX", 2)
    sources._claude_limit_files.clear()
    home = tmp_path / "claude"
    for number in range(3):
        path = home / "projects" / f"p{number}" / "chat.jsonl"
        path.parent.mkdir(parents=True)
        path.write_bytes(line(10).rstrip(b"\n"))
        assert sources.read_claude_limit_hits(home, at(9))[0]
        assert len(sources._claude_limit_files) <= 2
    with path.open("ab") as handle:
        handle.write(b"\n" + line(11, "seven_day"))
    assert sources.read_claude_limit_hits(home, at(9)) == fresh(home, at(9), tmp_path)


def test_a_chat_written_during_the_read_continues_where_it_stopped(tmp_path, monkeypatch):
    home = tmp_path / "claude"
    path = file_at(home)
    path.write_bytes(line(10) * 50)
    real_stat, writes = Path.stat, []

    def stat_then_append(self, *args, **kwargs):
        info = real_stat(self, *args, **kwargs)
        if self == path and not writes and any(frame.name == "_claude_file_hits" for frame in traceback.extract_stack()):
            writes.append(1)
            with open(path, "ab") as handle:
                handle.write(line(11, "seven_day"))
        return info

    monkeypatch.setattr(Path, "stat", stat_then_append)
    sources.read_claude_limit_hits(home, at(9))
    assert writes
    start = sources._claude_limit_files[str(path)].offset
    assert start == real_stat(path).st_size
    with path.open("ab") as handle:
        handle.write(line(12))
    assert sources.read_claude_limit_hits(home, at(9)) == fresh(home, at(9), tmp_path)
    path.write_bytes(b"x" * (start - 1) + b"\n" + line(13) * 60)   # rewritten in place and larger: not an append
    assert sources.read_claude_limit_hits(home, at(9)) == fresh(home, at(9), tmp_path)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_pace_model_and_translations(tmp_path):
    root = tmp_path / "static"
    shutil.copytree(STATIC_DIR / "js", root / "js")
    shutil.copytree(STATIC_DIR / "i18n", root / "i18n")
    shutil.copytree(STATIC_DIR / "vendor", root / "vendor")
    (root / "package.json").write_text('{"type":"module"}', encoding="utf-8")
    script = root / "pace.mjs"
    script.write_text('''
import { paceEstimate } from "./js/usage-model.js";
import { PlanCard } from "./js/usage.js";
import { setLanguage, t } from "./js/i18n.js";
const cases = [paceEstimate(16, 1, "current"), paceEstimate(40, 50, "current"),
  paceEstimate(70, 50, "current"), paceEstimate(null, 50, "current"),
  paceEstimate(100, 50, "limit_reached")];
const langs = {};
for (const lang of ["en", "es"]) {
  setLanguage(lang);
  langs[lang] = ["usage.pace_early", "usage.pace_over", "usage.loading"].map(t);
}
setLanguage("es");
const text = (v) => v == null || typeof v === "boolean" ? "" : Array.isArray(v) ? v.map(text).join("")
  : typeof v === "object" ? v.type?.name === "Help" ? "" : typeof v.type === "function"
    ? text(v.type(v.props || {})) : text(v.props?.children) : String(v);
const card = (used, elapsed, state) => text(PlanCard({ app: { app: "codex", status: "ok",
  source: { kind: "codex_rollout" }, windows: [{ window: "weekly", used_percent: used,
    elapsed_percent: elapsed, state }] } }));
console.log(JSON.stringify({ cases, langs, earlyCard: card(16, 1, "current"),
  overCard: card(70, 50, "current"), reachedCard: card(100, 50, "limit_reached") }));
''', encoding="utf-8")
    run = subprocess.run([shutil.which("node"), str(script)], capture_output=True, text=True,
                         encoding="utf-8", timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert result["cases"] == [
        {"kind": "early"}, {"kind": "estimate", "percent": 80}, {"kind": "over"},
        {"kind": "unavailable"}, {"kind": "reached"}]
    assert result["langs"]["es"] == ["Aún es pronto para calcular el ritmo.",
                                   "A este ritmo llegarías al límite antes del reinicio.",
                                   "Leyendo el uso de tus apps…"]
    assert result["langs"]["en"] == ["It is too early to calculate your pace.",
                                   "At this pace you would reach the limit before it resets.",
                                   "Reading usage from your apps…"]
    assert "Aún es pronto para calcular el ritmo." in result["earlyCard"]
    assert "1,600" not in result["earlyCard"]
    assert "A este ritmo llegarías al límite antes del reinicio." in result["overCard"]
    assert "Ritmo estimado al reinicio" not in result["overCard"]
    assert "Ritmo" not in result["reachedCard"] and "ritmo" not in result["reachedCard"]

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Smoke checks for the benchmark command-line contract."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from multiagent.config import Settings
from multiagent.db.database import Database
from multiagent.run_request import RunRequest
from multiagent.services import ApplicationServices
from scripts.bench import common
from scripts.bench.b3_concurrency import MeasuredLock

ROOT = Path(__file__).resolve().parents[1]


def assert_connection_count(summary: dict, expected: int) -> None:
    assert (summary["min"], summary["max"]) == (expected, expected)


def test_quick_benchmarks(tmp_path: Path):
    expected = {
        "b1_engine_events": ("db_connection_overhead", "list_runs_500", "runs_get_by_bundle_count"),
        "b2_task_graph": ("task_graph_scaling", "envelopes_and_blobs", "security_guards_cpu"),
        "b3_concurrency": ("polling_vs_push", "local_worker_commit_to_pickup_ms", "events_stream_commit_to_line_ms"),
    }
    before = subprocess.check_output(["git", "status", "--short", "--untracked-files=all"], cwd=ROOT)
    for name, keys in expected.items():
        output = tmp_path / f"{name}.json"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "bench" / f"{name}.py"),
                        "--quick", "--work-dir", str(tmp_path), "--out", str(output)],
                       cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, check=True, timeout=90)
        report = json.loads(output.read_text(encoding="utf-8"))
        assert all(key in report for key in keys)
        assert report["work_dir"] == "custom"
        if name == "b1_engine_events":
            assert report["list_runs_500"]["runs"] > 0
            assert report["runs_get_by_bundle_count"][-1]["bundles"] == 20
            backend = report["mock_backend_25_runs"]
            for operation, leases in (("create_run", 3), ("service_get", 1), ("store_list_runs", 1)):
                assert_connection_count(backend["sqlite_connections_per_operation"][operation], 0)
                assert_connection_count(backend["db_leases_per_operation"][operation], leases)
            assert_connection_count(report["list_runs_500"]["sqlite_connections"], 0)
            assert_connection_count(report["list_runs_500"]["db_leases"], 1)
            for row, leases in zip(report["runs_get_by_bundle_count"], (3, 4, 4), strict=True):
                assert_connection_count(row["sqlite_connections"], 0)
                assert_connection_count(row["db_leases"], leases)
        elif name == "b2_task_graph":
            for row in report["task_graph_scaling"]:
                assert_connection_count(row["sqlite_connections_per_operation"]["create_task"], 0)
                assert_connection_count(row["db_leases_per_operation"]["create_task"], 1)
                assert row["sqlite_connections_per_operation"]["list_tasks"] == 0
                assert row["db_leases_per_operation"]["list_tasks"] == 1
            envelopes = report["envelopes_and_blobs"]
            assert_connection_count(envelopes["sqlite_connections_per_operation"]["transition"], 0)
            assert_connection_count(envelopes["db_leases_per_operation"]["transition"], 1)
        else:
            assert report["local_worker_commit_to_pickup_ms"]["count"] > 0
            assert report["events_stream_commit_to_line_ms"]["count"] > 0
            assert "expected_mean_delay_sse_0_50s_ms" in report["derived"]
            assert report["fair_turn_480"]["tasks_completed"] == 4
            assert report["fair_turn_single_480"]["tasks_completed"] == 4
            assert report["fair_turn_480"]["per_task_4_transitions_ms"]["count"] == 4
            assert report["fair_turn_480"]["lock_wait_ms"]["count"] == 16
            assert isinstance(report["fair_turn_480"]["lock_order_inversions"], int)
            assert report["fair_turn_480"]["error_count"] == 0
            assert report["fair_turn_480"]["fair_turn_p95_over_8x_single_median"] > 0
            assert report["mixed_writers"]["tx_transition_ms"]["count"] == 16
            assert report["mixed_writers"]["manual_commit_ms"]["count"] == 16
            assert report["mixed_writers"]["error_count"] == 0
    after = subprocess.check_output(["git", "status", "--short", "--untracked-files=all"], cwd=ROOT)
    assert after == before
    old_file, new_file = tmp_path / "before.json", tmp_path / "after.json"
    old_file.write_text('{"timing_ms": 2}', encoding="utf-8")
    new_file.write_text('{"timing_ms": 4}', encoding="utf-8")
    comparison = subprocess.check_output([sys.executable, str(ROOT / "scripts" / "bench" / "compare.py"),
                                          str(old_file), str(new_file)], cwd=ROOT, text=True)
    assert "| timing_ms | 2 | 4 | 2.00x |" in comparison
    assert "Warning" not in comparison


def test_measured_lock_counts_known_inversions():
    class ControlledLock:
        def __init__(self):
            self.entered = [threading.Event(), threading.Event()]
            self.grants = [threading.Event(), threading.Event()]
            self.calls = 0
            self.guard = threading.Lock()

        def acquire(self):
            with self.guard:
                index = self.calls
                self.calls += 1
            self.entered[index].set()
            if not self.grants[index].wait(timeout=5):
                raise TimeoutError("Controlled lock grant timed out")
            return True

        def release(self):
            pass

    for grant_order, expected in (((1, 0), 1), ((0, 1), 0)):
        controlled = ControlledLock()
        measured = MeasuredLock(controlled)
        threads = [threading.Thread(target=lambda: (measured.acquire(), measured.release()))
                   for _ in range(2)]
        threads[0].start()
        assert controlled.entered[0].wait(timeout=5)
        threads[1].start()
        assert controlled.entered[1].wait(timeout=5)
        for index in grant_order:
            controlled.grants[index].set()
            threads[index].join(timeout=5)
            assert not threads[index].is_alive()
        assert measured.inversions() == expected
        assert len(measured.wait_ms) == 2
        assert all(wait >= 0 for wait in measured.wait_ms)


def test_count_leases_distinguishes_physical_opens(tmp_path: Path):
    for reuse in (True, False):
        settings = Settings(_env_file=None, local_dir=tmp_path / str(reuse),
                            db_reuse_connections=reuse, worker_enabled=False,
                            gemini_api_key="", openai_api_key="", openai_enabled=False)
        db = Database(settings)
        db.migrate()
        with common.count_connections() as opened, common.count_leases() as leased:
            with db.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            with db.connect() as conn:
                conn.execute("SELECT 1").fetchone()
        assert leased[0] == 2
        assert opened[0] == (0 if reuse else 2)
        db.close()


def test_payload_sizes_reads_mock_database_without_payload_text(tmp_path: Path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "mock" / "local",
                        worker_enabled=False, gemini_api_key="", openai_api_key="", openai_enabled=False)
    app = ApplicationServices.create(settings, dry_run=True)
    try:
        store = app.system.store
        run = store.create_run(RunRequest(workflow_id="two_steps", project_name="Size sample",
                                          inputs={"topic": "sample"}), 10, 3600)
        for index, size in enumerate((1, 11 * 1024, 51 * 1024, 101 * 1024)):
            store.record_step(run_id=run["id"], step_id=f"size_{index}", attempt=1,
                              status="completed", input_data={"text": "é" * size},
                              output_data={"text": "x" * size}, model_id="mock",
                              prompt_id="", prompt_version=1)
        output = subprocess.check_output(
            [sys.executable, str(ROOT / "scripts" / "bench" / "payload_sizes.py"),
             "--db", str(app.system.db.path)], cwd=ROOT, text=True)
        report = json.loads(output)
        assert report["steps"] == 4
        assert report["input_json"]["over_10_kb"] == 3
        assert report["input_json"]["over_50_kb"] == 2
        assert report["input_json"]["over_100_kb"] == 2
        assert report["output_json"]["over_10_kb"] == 3
        assert report["output_json"]["over_50_kb"] == 2
        assert report["output_json"]["over_100_kb"] == 1
        assert report["input_json"]["max_bytes"] > report["output_json"]["max_bytes"]
        assert report["input_json"]["p50_bytes"] < report["input_json"]["p95_bytes"]
        assert report["input_json"]["p99_bytes"] == report["input_json"]["p95_bytes"]
    finally:
        app.runs.close()


def test_payload_sizes_missing_database_does_not_create_file(tmp_path: Path):
    missing = tmp_path / "absent.db"
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / "bench" / "payload_sizes.py"),
                             "--db", str(missing)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 2
    assert "Database file does not exist" in result.stderr
    assert not missing.exists()

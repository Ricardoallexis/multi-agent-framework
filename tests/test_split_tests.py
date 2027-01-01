"""Coverage for the CI test-file partitioner and its workflow wiring."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "split_tests.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _module():
    spec = importlib.util.spec_from_file_location("split_tests", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(part: int, total: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(part), str(total)],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def test_real_tree_is_partitioned_once_for_several_totals():
    expected = {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("test_*.py")
        if path.is_file()
    }
    assert expected
    for total in (1, 2, 3, 5):
        parts = []
        for part in range(1, total + 1):
            result = _run(part, total)
            assert result.returncode == 0, result.stderr
            paths = result.stdout.splitlines()
            assert paths
            assert all(path.startswith("tests/") for path in paths)
            parts.extend(paths)
        assert len(parts) == len(set(parts))
        assert set(parts) == expected


def test_repeated_calls_and_discovery_order_are_stable(tmp_path):
    files = []
    for name, size in (("z.py", 12), ("a.py", 12), ("b.py", 8), ("c.py", 3)):
        path = tmp_path / name
        path.write_bytes(b"x" * size)
        files.append(path)
    assign = _module().assign_test_files
    assert assign(files, 2) == assign(list(reversed(files)), 2)
    assert _run(1, 2).stdout == _run(1, 2).stdout


def test_no_part_of_the_workflow_is_10_percent_above_an_even_share_of_bytes():
    parts = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["tests"]["strategy"]["matrix"]["part"]
    weights = []
    for part in parts:
        result = _run(part, len(parts))
        assert result.returncode == 0, result.stderr
        weights.append(sum((ROOT / name).stat().st_size for name in result.stdout.splitlines()))
    assert max(weights) <= 1.1 * sum(weights) / len(parts)


def test_bad_arguments_exit_two():
    for args in (("0", "2"), ("3", "2"), ("1", "0"), ("a", "2")):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 2


def test_workflow_uses_matrix_total_and_guards_empty_selection():
    workflow = WORKFLOW.read_text(encoding="utf-8")
    match = re.search(r"^\s*part:\s*\[([^]]+)\]", workflow, re.MULTILINE)
    assert match is not None
    parts = [int(value.strip()) for value in match.group(1).split(",")]
    assert parts == list(range(1, len(parts) + 1))
    assert f"scripts/split_tests.py ${{{{ matrix.part }}}} {len(parts)}" in workflow
    assert "${#test_files[@]}" in workflow
    assert '"${test_files[@]}"' in workflow
    assert "python -m pytest -q --durations=30" in workflow
    assert "timeout-minutes: 60" in workflow
    assert "fail-fast: false" in workflow
    assert workflow.count("if: matrix.part == 1") == 5


def test_the_run_ends_red_unless_every_part_passed():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert workflow["permissions"] == {"contents": "read"}
    *_, (name, job) = workflow["jobs"].items()
    assert (name, job["needs"], job["if"]) == ("all-parts-passed", "tests", "always()")
    (step,) = job["steps"]
    assert step["env"] == {"RESULT": "${{ needs.tests.result }}"}
    assert step["run"].startswith('if [[ "$RESULT" != "success" ]]; then\n') and step["run"].endswith("  exit 1\nfi\n")
    assert "continue-on-error" not in {*job, *step}

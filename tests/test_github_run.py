# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CI-T22: a run on GitHub stops when a tool is missing and names the tests that fail; elsewhere nothing changes."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _github_escape

TESTS = Path(__file__).resolve().parent
TINY = '''
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("no fixture\\nsecond line")

def test_good():
    pass

def test_setup(broken):
    pass

@pytest.mark.parametrize("value", ["50%,a:b"])
def test_bad(value):
    raise ValueError("100% wrong: a, b " + "x" * 300 + "\\nsecond line")

@pytest.mark.parametrize("number", range(20))
def test_many(number):
    assert number < 0
'''


def tiny_run(folder: Path, source: str, *options: str, missing: str = "", **env: str) -> subprocess.CompletedProcess[str]:
    """Run ``source`` with this suite's conftest; node, git and mcp are empty stand-ins, and one of them can be missing."""
    tools = folder / "tools"
    tools.mkdir()
    for name in {"node", "git"} - {missing}:
        tool = tools / (name + (".exe" if sys.platform == "win32" else ""))
        tool.write_text("", encoding="utf-8")
        tool.chmod(0o755)
    (tools / "mcp.py").write_text("", encoding="utf-8")
    (tools / "stand_in.py").write_text("import sys; sys.modules['mcp'] = None" if missing == "mcp" else "", encoding="utf-8")
    (folder / "test_tiny.py").write_text(source, encoding="utf-8")
    (folder / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    inherited = {key: value for key, value in os.environ.items()
                 if key not in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY", "PYTEST_CURRENT_TEST", "PYTEST_ADDOPTS", "MAF_EDGE")}
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "stand_in", "-p", "conftest",
         f"--basetemp={folder / 'temp'}", *options, "test_tiny.py"],
        cwd=folder, text=True, encoding="utf-8", capture_output=True, timeout=120, check=False,
        env={**inherited, "PATH": str(tools), "PYTHONPATH": os.pathsep.join(map(str, (tools, TESTS, TESTS.parent))),
             "GITHUB_STEP_SUMMARY": str(folder / "summary.md"), **env})


def errors(done: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in done.stdout.splitlines() if line.startswith("::error")]


def test_failing_tests_become_annotations_and_a_summary(tmp_path):
    done = tiny_run(tmp_path, TINY, GITHUB_ACTIONS="true")
    assert done.returncode == 1 and "21 failed, 1 passed, 1 error" in done.stdout, done.stdout + done.stderr
    found = errors(done)
    assert len(found) == 20 and "\nand 2 more, in the log of this step\n" in done.stdout
    assert found[0] == "::error title=test_tiny.py%3A%3Atest_setup::RuntimeError: no fixture"
    reason = ("ValueError: 100% wrong: a, b " + "x" * 300)[:200]
    assert found[1] == "::error title=test_tiny.py%3A%3Atest_bad[50%25%2Ca%3Ab]::" + reason.replace("%", "%25")
    summary = (tmp_path / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[:4] == ["### Failing tests", "~~~text", "test_tiny.py::test_setup: RuntimeError: no fixture",
                           "test_tiny.py::test_bad[50%,a:b]: " + reason]
    assert len(summary) == 24 and summary[-2:] == ["and 2 more, in the log of this step", "~~~"]


def test_a_file_that_cannot_be_imported_is_named_too(tmp_path):
    done = tiny_run(tmp_path, "import no_such_module\n", GITHUB_ACTIONS="true")
    (found,) = errors(done)
    assert done.returncode == 2 and found.startswith("::error title=test_tiny.py::ImportError while importing test module")


@pytest.mark.parametrize("env", [{}, {"GITHUB_ACTIONS": "true", "PYTEST_CURRENT_TEST": "outer"}],
                         ids=["not on GitHub", "started by a test"])
def test_nothing_is_printed_or_required_elsewhere(tmp_path, env):
    done = tiny_run(tmp_path, TINY, "-k", "good or setup or bad", missing="node", **env)
    assert done.returncode == 1 and "1 failed, 1 passed" in done.stdout, done.stdout + done.stderr
    assert errors(done) == [] and not (tmp_path / "summary.md").exists()


@pytest.mark.parametrize("tool", ["node", "git", "mcp"])
def test_a_missing_tool_stops_the_run_on_github(tmp_path, tool):
    done = tiny_run(tmp_path, TINY, "-k", "good", missing=tool, GITHUB_ACTIONS="true")
    assert done.returncode == pytest.ExitCode.USAGE_ERROR and "passed" not in done.stdout
    (line,) = [line for line in done.stderr.splitlines() if "Missing: " in line]
    assert [name for name in ("node", "git", "mcp") if name in line.partition("Missing: ")[2]] == [tool]


def test_line_breaks_are_escaped():
    assert _github_escape("a\r\n%0A:,") == "a%0D%0A%250A:,"
    assert _github_escape("a\r\n%0A:,", is_property=True) == "a%0D%0A%250A%3A%2C"

from pathlib import Path
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# The GUI tests assert Spanish UI text. Node takes navigator.language from the OS locale (Node 21+)
# or has no navigator (Node 20), so pin it: the suite gives the same result on every machine.
NODE_LANGUAGE = Path(__file__).with_name("node_language.mjs").as_uri()
os.environ["NODE_OPTIONS"] = f'{os.environ.get("NODE_OPTIONS", "")} --import={NODE_LANGUAGE}'.strip()

import pytest


@pytest.fixture(autouse=True)
def _close_database_handles():
    """Release cached SQLite handles before pytest removes temporary folders on Windows."""
    yield
    from multiagent.db.database import Database

    Database.close_all()


@pytest.fixture(autouse=True)
def _fresh_gemini_verification(monkeypatch):
    """CUO-T02: the Gemini check lives in process memory; every test starts «Sin comprobar»."""
    from multiagent import model_checks
    monkeypatch.setattr(model_checks, "_gemini", {"verification": "unverified", "verified_at": None, "resets_at": None})


@pytest.fixture(autouse=True)
def _no_real_skillspector(monkeypatch):
    """SKL-T02: no test looks for the user's SkillSpector; a test passes its own path or env."""
    from multiagent import bundle_scan
    real = bundle_scan.default_python
    monkeypatch.setattr(bundle_scan, "default_python", lambda env=None: None if env is None else real(env))


@pytest.fixture(autouse=True)
def _no_real_live_quota(monkeypatch):
    """USO-T14 / USO-T17: no test asks the installed Claude, Codex or Copilot for the person's quota; a test sets its own runners."""
    from types import SimpleNamespace
    from multiagent.services import usage

    def unread(_executable, _now, **_kwargs):
        return None, "source_unavailable: not read in tests"
    monkeypatch.setattr(usage, "live_quota", SimpleNamespace(
        read_claude_live=unread, read_codex_live=unread, read_copilot_live=unread))


@pytest.fixture(scope="session")
def _gui_token_folder(tmp_path_factory):
    return tmp_path_factory.mktemp("gui-token-home")


@pytest.fixture(autouse=True)
def _no_real_gui_token(monkeypatch, _gui_token_folder):
    """No test reads or writes the person's GUI token (~/.multiagent/gui-token): settings without a token file
    take a throwaway one. A test that needs its own file, or the default path, sets or removes GUI_TOKEN_FILE."""
    monkeypatch.setenv("GUI_TOKEN_FILE", str(_gui_token_folder / "gui-token"))


# ---- CI-T05: headless Edge never outlives its test or its session (MAF_EDGE=1 on Windows only) ---------------------------


def pytest_sessionstart(session):
    from edge_sweep import active, sweep_orphans, write_owner

    if not active():
        return
    sweep_orphans()  # Edge left by a run that was stopped; first, because the basetemp below may be wiped
    write_owner(session.config._tmp_path_factory.getbasetemp())


def pytest_sessionfinish(session, exitstatus):
    from edge_sweep import active, kill_tree, list_edge_processes, select_in_folder

    if not active():
        return
    base = session.config._tmp_path_factory.getbasetemp()
    kill_tree(select_in_folder(list_edge_processes(), base))


@pytest.fixture(autouse=True)
def _edge_sweep(request):
    """CI-T05: after an Edge test, close the headless Edge left inside its tmp_path (failed or timed-out test).

    It runs before pytest removes the folder (an open profile cannot be removed). It costs nothing when Edge closed itself."""
    from edge_gate import EDGE_ACTIVE_REASON
    from edge_sweep import active, sweep_folder

    if not active() or not any(m.kwargs.get("reason") == EDGE_ACTIVE_REASON for m in request.node.iter_markers("skipif")):
        yield
        return
    folder = request.getfixturevalue("tmp_path")
    yield
    sweep_folder(folder)

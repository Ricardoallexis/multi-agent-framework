"""ARR3-T09: ``Iniciar.cmd`` asks once whether to install the window of its own, and remembers a «no».

Nothing here installs, downloads or reads the person's settings: the console, the install call and the settings
folder are fakes.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import desktop, desktop_offer
from multiagent.gui import __main__ as gui_main
from multiagent.services import ApplicationServices
from multiagent.services.gui_settings import GUI_SETTINGS_FILE, GuiSettingsServices, load_file

MISSING = desktop.WindowSupport(None, "pywebview_missing")
REQUIREMENT = "pywebview==6.2.1"


class Console:
    """A fake ``ask`` and a fake ``run`` that record what happened."""

    def __init__(self, answer="n", returncode=0):
        self.answer, self.returncode = answer, returncode
        self.questions: list[str] = []
        self.commands: list[list[str]] = []

    def ask(self, question: str) -> str:
        self.questions.append(question)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    def run(self, command):
        self.commands.append(list(command))
        return SimpleNamespace(returncode=self.returncode)


def offer(tmp_path, console, support=MISSING, **options):
    options.setdefault("interactive", True)
    return desktop_offer.offer_window_install(tmp_path, support, ask=console.ask, run=console.run, **options)


def test_asks_once_when_pywebview_missing_on_windows(tmp_path):
    console = Console("n")
    assert offer(tmp_path, console) is False
    assert len(console.questions) == 1
    question = console.questions[0]
    assert REQUIREMENT in question and "PyPI" in question and "[y/N]" in question
    assert console.commands == []


def test_no_saves_browser_and_never_asks_again(tmp_path):
    first = Console("n")
    offer(tmp_path, first)
    assert load_file(tmp_path)["desktop_window"] == "browser"
    second = Console("y")
    assert offer(tmp_path, second) is False
    assert second.questions == [] and second.commands == []


def test_yes_runs_pip_with_this_python_and_exact_requirement(tmp_path):
    console = Console("y")
    assert offer(tmp_path, console) is True
    assert console.commands == [[sys.executable, "-m", "pip", "install", "pywebview==6.2.1"]]
    assert desktop_offer.INSTALL_COMMAND == (sys.executable, "-m", "pip", "install", desktop.PYWEBVIEW_REQUIREMENT)
    assert not (tmp_path / GUI_SETTINGS_FILE).exists()


def test_pip_failure_saves_nothing_and_opens_browser(tmp_path, capsys):
    console = Console("y", returncode=1)
    assert offer(tmp_path, console) is False
    assert not (tmp_path / GUI_SETTINGS_FILE).exists()
    assert "browser" in capsys.readouterr().out.lower()


def test_pip_that_cannot_start_saves_nothing(tmp_path):
    def broken(command):
        raise OSError("no python")

    assert desktop_offer.offer_window_install(tmp_path, MISSING, ask=lambda q: "y", run=broken, interactive=True) is False
    assert not (tmp_path / GUI_SETTINGS_FILE).exists()


@pytest.mark.parametrize("answer", ["", "  ", "maybe", "yes please", EOFError(), KeyboardInterrupt()])
def test_eof_or_enter_is_no_without_saving(tmp_path, answer):
    console = Console(answer)
    assert offer(tmp_path, console) is False
    assert console.commands == []
    assert not (tmp_path / GUI_SETTINGS_FILE).exists()


@pytest.mark.parametrize("answer", ["y", "Y", "yes", " YES "])
def test_only_a_typed_yes_installs(tmp_path, answer):
    console = Console(answer)
    assert offer(tmp_path, console) is True and len(console.commands) == 1


def test_no_question_without_tty(tmp_path):
    console = Console("y")
    assert offer(tmp_path, console, interactive=False) is False
    assert console.questions == [] and console.commands == []


@pytest.mark.parametrize("options", [{"open_with": "browser"}, {"open_with": "window"}, {"launcher": False}])
def test_no_question_with_browser_or_window_flags(tmp_path, options):
    console = Console("y")
    assert offer(tmp_path, console, **options) is False
    assert console.questions == [] and console.commands == []


def test_no_question_when_webview2_missing(tmp_path):
    console = Console("y")
    assert offer(tmp_path, console, support=desktop.WindowSupport(None, "webview2_missing")) is False
    assert console.questions == [] and console.commands == []


def test_no_question_off_windows(tmp_path):
    console = Console("y")
    assert offer(tmp_path, console, support=desktop.WindowSupport(None, "not_windows")) is False
    assert console.questions == []


def test_no_question_when_the_window_is_available(tmp_path):
    console = Console("y")
    assert offer(tmp_path, console, support=desktop.WindowSupport(object(), "")) is False
    assert console.questions == []


def test_env_variable_asks_again_after_a_no(tmp_path):
    offer(tmp_path, Console("n"))
    again = Console("n")
    offer(tmp_path, again, environ={"MAF_ASK_WINDOW": "1"})
    assert len(again.questions) == 1
    quiet = Console("n")
    offer(tmp_path, quiet, environ={"MAF_ASK_WINDOW": "0"})
    assert quiet.questions == []


def test_env_variable_yes_replaces_the_saved_no(tmp_path):
    offer(tmp_path, Console("n"))
    assert load_file(tmp_path)["desktop_window"] == "browser"
    console = Console("y")
    assert offer(tmp_path, console, environ={"MAF_ASK_WINDOW": "1"}) is True
    assert len(console.commands) == 1
    assert "desktop_window" not in load_file(tmp_path)


def test_env_variable_no_again_keeps_the_saved_no(tmp_path):
    offer(tmp_path, Console("n"))
    assert offer(tmp_path, Console("n"), environ={"MAF_ASK_WINDOW": "1"}) is False
    assert load_file(tmp_path)["desktop_window"] == "browser"


def test_hint_names_the_variable_and_the_manual_command():
    hint = desktop_offer.declined_hint()
    assert "MAF_ASK_WINDOW=1" in hint and REQUIREMENT in hint


def test_answer_survives_other_settings_writes(tmp_path):
    offer(tmp_path, Console("n"))
    services = SimpleNamespace(settings=SimpleNamespace(local_dir=tmp_path))
    GuiSettingsServices(services).set_mode("advanced")
    data = load_file(tmp_path)
    assert data["desktop_window"] == "browser" and data["mode"] == "advanced"


def test_answer_key_not_writable_by_generic_setting(tmp_path, monkeypatch):
    from multiagent.services.errors import ServiceError

    services = SimpleNamespace(settings=SimpleNamespace(local_dir=tmp_path))
    with pytest.raises(ServiceError) as caught:
        GuiSettingsServices(services).set_value("desktop_window", "browser")
    assert caught.value.status == 422
    assert not (tmp_path / GUI_SETTINGS_FILE).exists()


def test_settings_api_rejects_desktop_window(tmp_path):
    from multiagent.gui.token import ensure_token

    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    auth = {"Authorization": f"Bearer {ensure_token(settings.gui_token_file)}"}
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        for method in ("put", "post"):
            answer = getattr(client, method)("/gui/api/settings/desktop_window",
                                             json={"desktop_window": "browser", "value": "browser"}, headers=auth)
            assert answer.status_code in (404, 405, 422)
        bad = client.post("/gui/api/settings/models", json={"models": "desktop_window"}, headers=auth)
        assert bad.status_code == 422
    services.runs.close()
    assert "desktop_window" not in load_file(settings.local_dir)


def test_run_helper_returns_fresh_support_after_an_install(monkeypatch, tmp_path):
    fresh = desktop.WindowSupport(object(), "")
    monkeypatch.setattr(desktop_offer, "offer_window_install", lambda *a, **k: True)
    monkeypatch.setattr(desktop, "window_support", lambda: fresh)
    assert gui_main._offer_window_install(tmp_path, MISSING, launcher=True, open_with="auto") is fresh


def test_run_helper_keeps_support_without_an_install(monkeypatch, tmp_path):
    monkeypatch.setattr(desktop_offer, "offer_window_install", lambda *a, **k: False)
    assert gui_main._offer_window_install(tmp_path, MISSING, launcher=True, open_with="auto") is MISSING

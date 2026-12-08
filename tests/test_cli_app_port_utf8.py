"""ARR3-T08: the CLI follows APP_HOST/APP_PORT when API_BASE_URL is not set, and writes UTF-8 when redirected.

No test opens a real connection: the address the CLI would use is read from the request an ``httpx.MockTransport``
receives, so a server that happens to listen on the same port changes nothing.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from multiagent import cli
from multiagent.config import Settings

ROOT = Path(cli.__file__).resolve().parents[1]
UNICODE = "Año del ñandú — «árbol» → listo"


@pytest.fixture(autouse=True)
def no_address_in_the_environment(monkeypatch):
    for name in ("API_BASE_URL", "APP_HOST", "APP_PORT"):
        monkeypatch.delenv(name, raising=False)


def make_settings(tmp_path: Path, **values) -> Settings:
    return Settings(_env_file=None, local_dir=tmp_path / "local", **values)


# --------------------------------------------------------------------------- the address (friction 6)

def test_app_port_without_api_base_url_moves_the_cli_address(tmp_path, monkeypatch):
    assert make_settings(tmp_path).api_base_url == "http://127.0.0.1:8000"         # the default is unchanged
    monkeypatch.setenv("APP_PORT", "8790")
    assert make_settings(tmp_path).api_base_url == "http://127.0.0.1:8790"
    monkeypatch.setenv("APP_HOST", "localhost")
    assert make_settings(tmp_path).api_base_url == "http://localhost:8790"
    assert make_settings(tmp_path, app_port=8791).api_base_url == "http://localhost:8791"


def test_an_explicit_api_base_url_wins_over_app_port(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PORT", "8790")
    monkeypatch.setenv("API_BASE_URL", "http://127.0.0.1:9001")
    assert make_settings(tmp_path).api_base_url == "http://127.0.0.1:9001"
    monkeypatch.delenv("API_BASE_URL")
    assert make_settings(tmp_path, api_base_url="http://localhost:9002").api_base_url == "http://localhost:9002"
    monkeypatch.setenv("API_BASE_URL", "  ")                                       # an empty variable is "not set"
    assert make_settings(tmp_path).api_base_url == "http://127.0.0.1:8790"


@pytest.mark.parametrize(("host", "url"), [
    ("0.0.0.0", "http://127.0.0.1:8790"), ("", "http://127.0.0.1:8790"),
    ("::", "http://[::1]:8790"), ("::1", "http://[::1]:8790"), ("[::1]", "http://[::1]:8790"),
])
def test_a_wildcard_or_ipv6_app_host_gives_an_address_the_cli_can_reach(tmp_path, monkeypatch, host, url):
    monkeypatch.setenv("APP_HOST", host)
    monkeypatch.setenv("APP_PORT", "8790")
    settings = make_settings(tmp_path)
    assert settings.app_host == host                                               # the server setting is untouched
    assert settings.api_base_url == url and httpx.URL(url).port == 8790


def test_cli_requests_and_the_connection_error_use_the_derived_address(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("APP_PORT", "8790")
    settings = make_settings(tmp_path)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    seen = []

    def refuse(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        raise httpx.ConnectError("connection refused", request=request)

    real_client, transport = httpx.Client, httpx.MockTransport(refuse)
    monkeypatch.setattr(httpx, "Client", lambda **options: real_client(transport=transport, **options))
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["workflows"])
    assert exit_info.value.code == 1
    assert seen == ["http://127.0.0.1:8790/api/v1/workflows"]
    error = capsys.readouterr().err
    assert "Backend unavailable at http://127.0.0.1:8790" in error and "8000" not in error


# --------------------------------------------------------------------------- UTF-8 when redirected (friction 13)

def test_redirected_cli_output_is_utf8_json_without_pythonioencoding(tmp_path):
    # A real child process with both streams sent to pipes, as `multiagent ... > out.json` in PowerShell does. The
    # command is replaced by one that prints JSON and then fails, so stdout and stderr both carry the text.
    script = "\n".join((
        "from multiagent import cli",
        f"TEXT = {json.dumps(UNICODE)}",
        "def show(args):",
        "    cli.pretty({'text': TEXT})",
        "    raise RuntimeError(TEXT)",
        "cli.cmd_workflows = show",
        "cli.main(['workflows'])",
    ))
    env = {name: value for name, value in os.environ.items() if name not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(ROOT), os.environ.get("PYTHONPATH"))))
    env["LOCAL_DIR"] = str(tmp_path / "local")
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, env=env, cwd=tmp_path, timeout=120)
    assert done.returncode == 1, done.stderr
    assert json.loads(done.stdout.decode("utf-8")) == {"text": UNICODE}
    assert done.stderr.decode("utf-8").strip() == f"ERROR: {UNICODE}"


def test_the_utf8_switch_changes_a_text_stream_and_skips_missing_or_stand_in_streams(monkeypatch):
    redirected = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", redirected)
    monkeypatch.setattr(sys, "stderr", None)                                       # pythonw.exe: no console
    cli._write_utf8()
    assert (redirected.encoding, redirected.errors) == ("utf-8", "replace")
    redirected.write(UNICODE)
    redirected.flush()
    assert redirected.buffer.getvalue().decode("utf-8") == UNICODE

    class Refuses(io.StringIO):
        encoding = "cp1252"

        def reconfigure(self, **options):
            raise io.UnsupportedOperation("not now")

    for stand_in in (None, io.StringIO(), Refuses()):                             # no reconfigure, no text encoding
        monkeypatch.setattr(sys, "stdout", stand_in)
        monkeypatch.setattr(sys, "stderr", stand_in)
        cli._write_utf8()


def test_the_cli_runs_with_no_standard_streams(monkeypatch):
    shown = []
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(cli, "cmd_workflows", lambda args: shown.append(cli.pretty({"text": UNICODE})))
    cli.main(["workflows"])
    assert shown == [None]

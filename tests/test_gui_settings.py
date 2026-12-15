# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The simple or advanced mode on the server: gui-settings.json, ``mode`` in the session and advanced_mode_required (SIM-T01)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.errors import ServiceError
from multiagent.services.gui_settings import GUI_SETTINGS_FILE, GUI_SETTINGS_SCHEMA, GuiSettingsServices, load_file


def make_settings(tmp_path):
    return Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                    gemini_api_key="", openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")


@pytest.fixture
def env(tmp_path):
    settings = make_settings(tmp_path)
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, token=token, settings=settings,
                              auth={"Authorization": f"Bearer {token}"}, file=settings.local_dir / GUI_SETTINGS_FILE)
    services.runs.close()


@pytest.fixture
def service(tmp_path):
    return GuiSettingsServices(SimpleNamespace(settings=make_settings(tmp_path)))


def test_missing_file_reads_simple(service):
    assert service.read()["mode"] == "simple" and service.read()["schema"] == GUI_SETTINGS_SCHEMA
    assert not (service.services.settings.local_dir / GUI_SETTINGS_FILE).exists()
    assert load_file(service.services.settings.local_dir) == {}


def test_corrupt_file_reads_simple(service):
    folder = service.services.settings.local_dir
    folder.mkdir(parents=True)
    (folder / GUI_SETTINGS_FILE).write_text("{no json", encoding="utf-8")
    assert service.mode() == "simple" and load_file(folder) == {}
    assert (folder / GUI_SETTINGS_FILE).read_text(encoding="utf-8") == "{no json"  # not rewritten by a read
    (folder / GUI_SETTINGS_FILE).write_text(json.dumps({"mode": "expert", "color": "x"}), encoding="utf-8")
    assert service.mode() == "simple" and "color" not in service.read()


def test_set_mode_persists_atomically(service):
    folder = service.services.settings.local_dir
    answer = service.set_mode("advanced", actor="user:ana", channel="gui")
    assert answer["mode"] == "advanced" and answer["updated_by"] == "user:ana@gui" and answer["updated_at"]
    other = GuiSettingsServices(service.services)
    assert other.mode() == "advanced" and other.value("mode") == "advanced"
    assert json.loads((folder / GUI_SETTINGS_FILE).read_text(encoding="utf-8"))["schema"] == GUI_SETTINGS_SCHEMA
    assert [path.name for path in folder.iterdir()] == [GUI_SETTINGS_FILE]  # no .tmp left behind
    assert service.set_mode("simple")["mode"] == "simple"


def test_unknown_key_or_value_rejected(service):
    for call in (lambda: service.set_value("color", "x"), lambda: service.set_mode("expert")):
        with pytest.raises(ServiceError) as caught:
            call()
        assert caught.value.code == "invalid_request" and caught.value.status == 422
    assert not (service.services.settings.local_dir / GUI_SETTINGS_FILE).exists()


def test_closed_list_grows_with_one_entry(service, monkeypatch):
    from multiagent.services import gui_settings
    monkeypatch.setitem(gui_settings.ALLOWED_VALUES, "models", ("mock", "real"))
    assert "models" not in service.read()  # an unwritten key does not appear
    service.set_value("models", "real")
    assert service.read()["models"] == "real" and service.value("models") == "real" and service.mode() == "simple"
    assert load_file(service.services.settings.local_dir)["models"] == "real"


def test_session_reports_mode(env):
    assert env.client.get("/gui/api/session", headers=env.auth).json()["mode"] == "simple"
    answer = env.client.post("/gui/api/settings/mode", json={"mode": "advanced"}, headers=env.auth)
    assert answer.status_code == 200 and answer.json()["mode"] == "advanced"
    session = env.client.get("/gui/api/session", headers=env.auth).json()
    assert session["mode"] == "advanced" and set(session) == {"mock", "version", "mode", "instance_label"}
    assert env.client.get("/gui/api/settings", headers=env.auth).json()["mode"] == "advanced"
    bad = env.client.post("/gui/api/settings/mode", json={"mode": "expert"}, headers=env.auth)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_request"


def test_mode_route_needs_token_and_json(env):
    assert env.client.post("/gui/api/settings/mode", json={"mode": "advanced"}).status_code == 401
    assert env.client.get("/gui/api/settings").status_code == 401
    plain = env.client.post("/gui/api/settings/mode", content='{"mode": "advanced"}',
                            headers={**env.auth, "Content-Type": "text/plain"})
    assert plain.status_code == 415
    assert not env.file.exists()


def test_require_advanced_mode(env):
    gui = env.services.gui_settings
    with pytest.raises(ServiceError) as caught:
        gui.require_advanced_mode("install_code")
    assert caught.value.code == "invalid_state" and caught.value.status == 409
    assert caught.value.details == {"reason": "advanced_mode_required", "action": "install_code"}
    gui.set_mode("advanced")
    assert gui.require_advanced_mode("install_code") is None


def test_api_v1_unchanged_by_mode(env):
    v1 = {"Host": "localhost"}
    simple = env.client.get("/api/v1/workflows", headers=v1)
    env.services.gui_settings.set_mode("advanced")
    advanced = env.client.get("/api/v1/workflows", headers=v1)
    assert simple.status_code == advanced.status_code == 200 and simple.json() == advanced.json()


def test_provider_tls_trust_is_one_more_entry_of_the_closed_list(service):
    """ARR3-T07: no logic of its own; ``file:<path>`` is not a value of the GUI (it goes through ``.local/.env``)."""
    assert service.value("provider_tls_trust") is None
    assert service.set_value("provider_tls_trust", "system")["provider_tls_trust"] == "system"
    assert service.mode() == "simple"                                    # the other keys are untouched
    with pytest.raises(ServiceError) as error:
        service.set_value("provider_tls_trust", "file:C:/x.pem")
    assert error.value.status == 422 and service.value("provider_tls_trust") == "system"
    assert service.set_value("provider_tls_trust", "certifi")["provider_tls_trust"] == "certifi"


def test_the_history_choice_of_an_area_is_saved_apart_from_its_consent(service):
    """ACP-T07: saving only the choice never makes an entry of ``acp_consents``, and an older file without the section reads as before."""
    assert service.acp_history_preference("office/area") is None
    assert service.set_acp_history_preference("office/area", True) == {"scope": "office/area", "keep_history": True}
    assert service.acp_history_preference("office/area") is True and service.acp_history_preference("office/other") is None
    assert service.acp_consent("office/area") is None and "acp_consents" not in service.read()
    assert service.set_acp_history_preference("office/area", False)["keep_history"] is False
    assert service.acp_history_preference("office/area") is False
    for bad in ("area", "Office/Area", "../x/y"):
        with pytest.raises(ServiceError) as error:
            service.set_acp_history_preference(bad, True)
        assert error.value.status == 422
    with pytest.raises(ServiceError):
        service.set_acp_history_preference("office/area", "yes")
    with pytest.raises(ServiceError):
        service.set_acp_history_preference("office/area", True, actor="agent:x")


def test_a_settings_file_without_the_history_section_reads_the_same(service):
    service.set_acp_consent("office/area", allow_write=True, keep_history=True)
    assert service.acp_history_preference("office/area") is None
    assert service.acp_consent("office/area") == {"allow_write": True, "keep_history": True}
    service.set_acp_history_preference("office/area", False)
    content = service.read()
    assert content["acp_history"] == {"office/area": False} and content["acp_consents"]["office/area"]["allow_write"] is True


def test_saving_a_consent_with_a_history_value_replaces_an_older_separate_choice(service):
    service.set_acp_history_preference("office/area", False)
    service.set_acp_consent("office/area", allow_write=False)                  # no history value: the separate choice stays
    assert service.acp_history_preference("office/area") is False
    service.set_acp_consent("office/area", allow_write=False, keep_history=True)
    assert service.acp_history_preference("office/area") is None
    assert service.acp_consent("office/area")["keep_history"] is True
    assert "acp_history" not in service.read()                                    # the emptied section is dropped


# -------- ORQ-T73a: what a confirmed review chain does with an agy quota warning --------

CHAIN_QUOTA_WARNING = "/gui/api/settings/chain-quota-warning"


def test_the_chain_quota_warning_reads_ask_without_writing_the_file(service):
    assert service.chain_quota_warning() == {"mode": "ask", "source": "default"}
    assert not (service.services.settings.local_dir / GUI_SETTINGS_FILE).exists()


def test_only_the_gui_person_changes_the_chain_quota_warning(service):
    folder = service.services.settings.local_dir
    for actor, channel in (("user:ana", "gui"), ("user:gui", "api"), ("system:review_chain", "gui")):
        with pytest.raises(ServiceError) as caught:
            service.set_chain_quota_warning("accept_on_confirm", actor=actor, channel=channel)
        assert caught.value.status == 422 and caught.value.code == "invalid_request"
    for value in ("accept", "", None, True, "ASK"):
        with pytest.raises(ServiceError) as caught:
            service.set_chain_quota_warning(value)
        assert caught.value.status == 422
    with pytest.raises(ServiceError) as caught:
        service.set_value("chain_quota_warning", "accept_on_confirm")       # the generic setter can never write it
    assert caught.value.status == 422
    assert not (folder / GUI_SETTINGS_FILE).exists()
    answer = service.set_chain_quota_warning("accept_on_confirm")
    assert answer["mode"] == "accept_on_confirm" and answer["source"] == "gui"
    assert answer["by"] == "user:gui@gui" and answer["at"]
    assert GuiSettingsServices(service.services).chain_quota_warning()["mode"] == "accept_on_confirm"
    assert load_file(folder)["chain_quota_warning"]["mode"] == "accept_on_confirm"
    assert [path.name for path in folder.iterdir()] == [GUI_SETTINGS_FILE]  # no .tmp left behind
    assert service.mode() == "simple"                                          # nothing else changed
    assert service.set_chain_quota_warning("ask")["mode"] == "ask"
    assert service.chain_quota_warning()["source"] == "gui"


def test_a_broken_chain_quota_warning_in_the_file_reads_as_ask(service):
    folder = service.services.settings.local_dir
    folder.mkdir(parents=True)
    for broken in ({"mode": "always", "at": "x", "by": "y"}, {"mode": "accept_on_confirm"}, "accept_on_confirm"):
        (folder / GUI_SETTINGS_FILE).write_text(json.dumps({"chain_quota_warning": broken}), encoding="utf-8")
        assert service.chain_quota_warning() == {"mode": "ask", "source": "default"}


def test_the_chain_quota_warning_route_needs_the_token_and_json(env):
    assert env.client.get(CHAIN_QUOTA_WARNING).status_code == 401
    assert env.client.put(CHAIN_QUOTA_WARNING, json={"mode": "accept_on_confirm"}).status_code == 401
    plain = env.client.put(CHAIN_QUOTA_WARNING, content='{"mode": "accept_on_confirm"}',
                           headers={**env.auth, "Content-Type": "text/plain"})
    assert plain.status_code == 415
    for body in ({"mode": "maybe"}, {"mode": 1}, {}, {"mode": "ask", "actor": "system:review_chain"}):
        assert env.client.put(CHAIN_QUOTA_WARNING, json=body, headers=env.auth).status_code == 422
    assert not env.file.exists()
    assert env.client.get(CHAIN_QUOTA_WARNING, headers=env.auth).json() == {"mode": "ask", "source": "default"}
    saved = env.client.put(CHAIN_QUOTA_WARNING, json={"mode": "accept_on_confirm"}, headers=env.auth)
    assert saved.status_code == 200, saved.text
    assert saved.json()["mode"] == "accept_on_confirm" and saved.json()["by"] == "user:gui@gui"
    assert env.client.get(CHAIN_QUOTA_WARNING, headers=env.auth).json()["mode"] == "accept_on_confirm"


# -------- ORQ-T73b: how far one acceptance under agy's pause floor reaches in a confirmed review chain --------

CHAIN_QUOTA_ACCEPT_SCOPE = "/gui/api/settings/chain-quota-accept-scope"


def test_the_accept_scope_reads_one_step_without_writing_the_file(service):
    assert service.chain_quota_accept_scope() == {"mode": "one_step", "source": "default"}
    assert not (service.services.settings.local_dir / GUI_SETTINGS_FILE).exists()


def test_only_the_gui_person_changes_the_accept_scope(service):
    folder = service.services.settings.local_dir
    for actor, channel in (("user:ana", "gui"), ("user:gui", "api"), ("system:review_chain", "gui")):
        with pytest.raises(ServiceError) as caught:
            service.set_chain_quota_accept_scope("whole_chain", actor=actor, channel=channel)
        assert caught.value.status == 422 and caught.value.code == "invalid_request"
    for value in ("chain", "", None, True, "ONE_STEP", "accept_on_confirm"):
        with pytest.raises(ServiceError) as caught:
            service.set_chain_quota_accept_scope(value)
        assert caught.value.status == 422
    with pytest.raises(ServiceError) as caught:
        service.set_value("chain_quota_accept_scope", "whole_chain")         # the generic setter can never write it
    assert caught.value.status == 422
    assert not (folder / GUI_SETTINGS_FILE).exists()
    answer = service.set_chain_quota_accept_scope("whole_chain")
    assert answer["mode"] == "whole_chain" and answer["source"] == "gui"
    assert answer["by"] == "user:gui@gui" and answer["at"]
    assert GuiSettingsServices(service.services).chain_quota_accept_scope()["mode"] == "whole_chain"
    assert load_file(folder)["chain_quota_accept_scope"]["mode"] == "whole_chain"
    assert [path.name for path in folder.iterdir()] == [GUI_SETTINGS_FILE]  # no .tmp left behind
    assert service.chain_quota_warning() == {"mode": "ask", "source": "default"}   # the other setting is its own
    service.set_chain_quota_warning("accept_on_confirm")
    assert service.chain_quota_accept_scope()["mode"] == "whole_chain"           # and keeps this one
    assert service.set_chain_quota_accept_scope("one_step")["mode"] == "one_step"
    assert service.chain_quota_accept_scope()["source"] == "gui"
    assert service.chain_quota_warning()["mode"] == "accept_on_confirm"


def test_a_broken_accept_scope_in_the_file_reads_as_one_step(service):
    folder = service.services.settings.local_dir
    folder.mkdir(parents=True)
    for broken in ({"mode": "always", "at": "x", "by": "y"}, {"mode": "whole_chain"}, "whole_chain"):
        (folder / GUI_SETTINGS_FILE).write_text(json.dumps({"chain_quota_accept_scope": broken}), encoding="utf-8")
        assert service.chain_quota_accept_scope() == {"mode": "one_step", "source": "default"}


def test_the_accept_scope_route_needs_the_token_and_json(env):
    assert env.client.get(CHAIN_QUOTA_ACCEPT_SCOPE).status_code == 401
    assert env.client.put(CHAIN_QUOTA_ACCEPT_SCOPE, json={"mode": "whole_chain"}).status_code == 401
    plain = env.client.put(CHAIN_QUOTA_ACCEPT_SCOPE, content='{"mode": "whole_chain"}',
                           headers={**env.auth, "Content-Type": "text/plain"})
    assert plain.status_code == 415
    for body in ({"mode": "maybe"}, {"mode": 1}, {}, {"mode": "one_step", "actor": "system:review_chain"}):
        assert env.client.put(CHAIN_QUOTA_ACCEPT_SCOPE, json=body, headers=env.auth).status_code == 422
    assert not env.file.exists()
    assert env.client.get(CHAIN_QUOTA_ACCEPT_SCOPE, headers=env.auth).json() == {"mode": "one_step",
                                                                                 "source": "default"}
    saved = env.client.put(CHAIN_QUOTA_ACCEPT_SCOPE, json={"mode": "whole_chain"}, headers=env.auth)
    assert saved.status_code == 200, saved.text
    assert saved.json()["mode"] == "whole_chain" and saved.json()["by"] == "user:gui@gui"
    assert env.client.get(CHAIN_QUOTA_ACCEPT_SCOPE, headers=env.auth).json()["mode"] == "whole_chain"
    assert env.client.get(CHAIN_QUOTA_WARNING, headers=env.auth).json() == {"mode": "ask", "source": "default"}

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The interactive service preserves ACP mode outcomes for the conversation."""
from __future__ import annotations

import time

import pytest

from multiagent.config import Settings
from multiagent.executors.acp import AcpModeRejected
from multiagent.executors.transport import AgentEvent
from multiagent.services import ApplicationServices
from multiagent.services.errors import ServiceError


@pytest.fixture
def acp_service(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        mock_mode=True, gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "token")
    services = ApplicationServices.create(settings, dry_run=True)
    folder = tmp_path / "area"
    folder.mkdir()
    services.register_bundle("office-area", folder)
    services.offices.office_of = lambda bundle: ("office", "area") if bundle == "office-area" else None
    connections = services.connections
    connections._acp_resolver = lambda cwd: "synthetic-acp"
    connections._acp_probe_result = {"status": "compatible", "protocol_version": 1}
    connections._acp_probe_path = "synthetic-acp"
    asked = services.executor_activations.request("codex_acp")
    services.user_approvals.decide(asked["approval_id"], "approve")
    services.executor_activations.activate("codex_acp", asked["approval_id"])
    try:
        yield services.runs.acp
    finally:
        services.runs.close()


@pytest.mark.parametrize("allow_write,reason", [(False, "acp_mode_rejected_read"),
                                                 (True, "acp_mode_rejected_write")])
def test_rejected_mode_keeps_its_reason_and_authenticated_state(acp_service, allow_write, reason):
    class RejectTransport:
        def __init__(self, executable):
            pass

        def open_session(self, request, sink):
            raise AcpModeRejected("synthetic mode failure")

    acp_service.transport_factory = RejectTransport
    acp_service.services.gui_settings.set_acp_consent("office/area", allow_write=allow_write)
    acp_service.services.connections._acp_authenticated = None
    with pytest.raises(ServiceError) as caught:
        acp_service.start("office-area", "hello")
    assert caught.value.status == 409
    assert caught.value.details == {"reason": reason}
    assert acp_service._sessions == {}
    assert acp_service.services.connections._acp_authenticated is True


def test_page_accepts_an_older_session_item_without_mode_warning(acp_service):
    class Sink:
        history_warning = None

        def page(self, after):
            return []

    identifier = "a" * 32
    acp_service._sessions[identifier] = {"sink": Sink(), "active": False, "consent_configured": False}
    assert acp_service.page(identifier)["mode_warning"] is False


def test_missing_mode_is_reported_on_the_live_page(acp_service):
    class Session:
        mode_guaranteed = False

        def __init__(self, sink):
            self.sink = sink

        def prompt(self, text):
            self.sink.on_event(AgentEvent("end_turn", data={"stop_reason": "end_turn"}))

        def close(self):
            pass

    class NoModeTransport:
        def __init__(self, executable):
            pass

        def open_session(self, request, sink):
            return Session(sink)

    acp_service.transport_factory = NoModeTransport
    started = acp_service.start("office-area", "hello")
    for _ in range(3000):
        page = acp_service.page(started["id"])
        if not page["active"]:
            break
        time.sleep(0.01)
    assert page["mode_warning"] is True

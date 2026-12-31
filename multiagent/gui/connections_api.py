# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected connection checks, and the program file the person chooses for a CLI (EXA-T17)."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.routing import APIRoute
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr, ValidationError, model_validator
from starlette.exceptions import HTTPException

from ..services.connections import APPS, ConnectionServices
from ..services.errors import NOT_FOUND, ServiceError
from ..services.provider_credentials import save_key
from ..setup.detect import detect


class ProviderKeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: StrictStr
    enable_openai: StrictBool | None = None


class _NoStoreRoute(APIRoute):
    """Keep token and content-type errors for this credential route out of caches too."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def no_store(request: Request):
            try:
                response = await handler(request)
            except HTTPException as error:
                response = JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=error.headers)
            response.headers["Cache-Control"] = "no-store"
            return response

        return no_store


class TlsTrustBody(BaseModel):
    """ARR3-T07: ``system`` or ``certifi``. A ``file:`` value is only for ``.local/.env`` and gets a 422."""
    model_config = ConfigDict(extra="forbid")
    trust: str


class AcpConsentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    bundle: str = Field(min_length=1, max_length=128)
    allow_write: bool = False
    keep_history: bool | None = None


class AcpHistoryBody(BaseModel):
    """ACP-T07: only the history choice of an area; it is not a consent."""
    model_config = ConfigDict(extra="forbid")
    bundle: str = Field(min_length=1, max_length=128)
    keep_history: StrictBool


class DiscoveryBody(BaseModel):
    """EXA-T05: the person's answer. ``declined`` is also how the consent is withdrawn.

    EXA-T20a: ``help_read`` is the separate answer to reading the apps' ``--help``. A body carries exactly one answer.
    UX-T23: with ``measure: false`` the search answer comes back at once, and the page checks each app itself, one by one.
    """
    model_config = ConfigDict(extra="forbid")
    answer: Literal["accepted", "declined"] | None = None
    help_read: Literal["accepted", "declined"] | None = None
    measure: bool = True

    @model_validator(mode="after")
    def _one_answer(self):
        if (self.answer is None) == (self.help_read is None):
            raise ValueError("send exactly one of answer and help_read")
        return self


class RefreshModelsBody(BaseModel):
    """MOD-T10: the app to ask for its models, or nothing for every app that can say them."""
    model_config = ConfigDict(extra="forbid")
    app: StrictStr | None = Field(default=None, max_length=64)


class AcpAgentBody(BaseModel):
    """EXA-T06: the declaration of one of the person's own ACP agents. Every rule is checked on the server."""
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=200)
    executable: str = Field(max_length=2000)
    args: list[str] = Field(default_factory=list, max_length=64)
    id: str | None = Field(default=None, max_length=64)


class AcpAgentEditBody(BaseModel):
    """Only what changes. A new ``executable`` or ``args`` pauses the activation and clears the probe."""
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, max_length=200)
    executable: str | None = Field(default=None, max_length=2000)
    args: list[str] | None = Field(default=None, max_length=64)


class EmptyAgentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyExecutableBody(BaseModel):
    """EXA-T17: nothing. The program file comes only from the native dialog the person answers, never from a request."""
    model_config = ConfigDict(extra="forbid")


class LiftPauseBody(BaseModel):
    """USO-T21: a short note of the person who lifts the pause; who it is never comes from the browser."""
    model_config = ConfigDict(extra="forbid")
    reason: StrictStr = Field(default="", max_length=200)


def add_connection_routes(api: APIRouter, services) -> None:
    connections = getattr(services, "connections", None) or ConnectionServices(services)
    connections.renews_models = True             # MOD-T10: opening the page also reads the models of the apps

    # GUI5-T54b: at server start the apps are measured once in the background (it does not delay the start), so the page finds
    # them measured or half way. FastAPI joins the lifespan of this router with the one of the app; it runs only when the
    # server runs (``with TestClient(app)`` too), never for an app that is only built.
    previous = api.lifespan_context

    @asynccontextmanager
    async def measure_apps_at_start(app):
        async with previous(app) as state:
            if getattr(connections, "background_check_wanted", lambda: False)():
                activations = getattr(services, "executor_activations", None)
                if activations is not None and activations.detector is detect:
                    # the activation asks for the same measurement: it takes the one made here, with its raw facts (no second run)
                    activations.detector = connections.shared_detector(detect)
                connections.start_background_check()
            try:
                yield state
            finally:
                # the server ends: the measurement is marked cancelled (its result is dropped) and waited for at most 1 s
                cancel = getattr(connections, "cancel_background_check", None)
                if cancel is not None:
                    await asyncio.to_thread(cancel, 1.0)

    api.lifespan_context = measure_apps_at_start

    key_api = APIRouter(route_class=_NoStoreRoute)

    @key_api.put("/connections/{connection_id}/key")
    async def save_provider_key(connection_id: str, request: Request):
        headers = {"Cache-Control": "no-store"}
        try:
            raw = await request.json()
            body = ProviderKeyBody.model_validate(raw)
            if connection_id != "openai" and isinstance(raw, dict) and "enable_openai" in raw:
                raise ServiceError("invalid_request", "OpenAI activation is only available for OpenAI", status=422)
            result = save_key(connection_id, body.key, enable_openai=body.enable_openai)
            return JSONResponse(result, headers=headers)
        except (ValueError, ValidationError):
            return JSONResponse({"detail": {"code": "invalid_request", "message": "Invalid provider key request", "details": {}}},
                                status_code=422, headers=headers)
        except ServiceError as error:
            return JSONResponse({"detail": error.to_payload()}, status_code=error.status, headers=headers)

    api.include_router(key_api)

    @api.get("/connections")
    def list_connections(cached: int = Query(0, ge=0, le=1)):
        # GUI5-T35: ``cached=1`` is what is known now (no detection, no quota read); the page then checks each row itself.
        return connections.snapshot() if cached else connections.list()

    @api.get("/connections/discovery")
    def get_discovery():
        return connections.discovery()

    @api.put("/connections/discovery")
    def set_discovery(body: DiscoveryBody):    # only this GUI route writes the answers; no /api/v1 or CLI route does
        if body.help_read is not None:
            return connections.set_help_read(body.help_read)
        return connections.set_discovery(body.answer, measure=body.measure)

    @api.post("/connections/models/refresh")
    def refresh_app_models(body: RefreshModelsBody):    # MOD-T10: the person pressed «Update»; it spends no quota
        return connections.refresh_models(body.app)

    @api.post("/connections/{connection_id}/check")
    def check_connection(connection_id: str, retry: bool = Query(False)):
        return connections.check(connection_id, retry=True) if retry else connections.check(connection_id)

    @api.post("/connections/{connection_id}/probe")
    def probe_connection(connection_id: str):    # explicit provider probe; the person requested it
        return connections.probe(connection_id)

    @api.post("/connections/{connection_id}/acp-probe")
    def probe_acp_connection(connection_id: str):
        return connections.probe_acp(connection_id)

    @api.get("/connections/codex_acp/consent")
    def get_acp_consent(bundle: str = Query(min_length=1, max_length=128)):
        return connections.acp_consent(bundle)

    @api.put("/connections/codex_acp/consent")
    def set_acp_consent(body: AcpConsentBody):
        return connections.set_acp_consent(body.bundle, body.allow_write, body.keep_history)

    @api.put("/connections/codex_acp/history")
    def set_acp_history(body: AcpHistoryBody):
        return connections.set_acp_history(body.bundle, body.keep_history)

    # EXA-T06: the person's own ACP agents. Browser only, and the actor is always the person: no /api/v1, CLI or MCP route.
    @api.get("/acp-agents")
    def list_acp_agents():
        return services.acp_agents.list()

    @api.post("/acp-agents")
    def add_acp_agent(body: AcpAgentBody):
        return services.acp_agents.add(body.name, body.executable, body.args, agent_id=body.id, actor="user:gui")

    @api.put("/acp-agents/{agent_id}")
    def edit_acp_agent(agent_id: str, body: AcpAgentEditBody):
        return services.acp_agents.edit(agent_id, name=body.name, executable=body.executable, args=body.args,
                                        actor="user:gui")

    @api.post("/acp-agents/{agent_id}/remove")
    def remove_acp_agent(agent_id: str, body: EmptyAgentBody):
        return services.acp_agents.remove(agent_id, actor="user:gui")

    @api.post("/acp-agents/{agent_id}/probe")
    def probe_acp_agent(agent_id: str, body: EmptyAgentBody):    # the person's click; never on its own
        return connections.probe_acp_agent(agent_id, actor="user:gui")

    # EXA-T17: the program file of a CLI, chosen by the person in the native dialog. Browser only: no /api/v1, CLI or MCP.
    @api.post("/connections/{connection_id}/executable/pick")
    def pick_executable(connection_id: str, body: EmptyExecutableBody, request: Request):
        picker = getattr(request.app.state, "file_picker", None)
        return connections.pick_executable(connection_id, picker=picker, actor="user:gui")

    @api.post("/connections/{connection_id}/executable/clear")
    def clear_executable(connection_id: str, body: EmptyExecutableBody):
        return connections.clear_executable(connection_id, actor="user:gui")

    @api.post("/connections/{connection_id}/tls-trust")
    def set_tls_trust(connection_id: str, body: TlsTrustBody):
        return connections.set_tls_trust(connection_id, body.trust)

    # USO-T21: the person lifts the saved pause of one of the four apps. Browser only: no new /api/v1, CLI or MCP route.
    @api.post("/connections/{connection_id}/lift-pause")
    def lift_pause(connection_id: str, body: LiftPauseBody):
        if connection_id not in APPS:
            raise ServiceError(NOT_FOUND, "App not found", status=404)
        outcome = services.executors.lift_pause(connection_id, actor="user:gui", reason=body.reason)
        try:
            connection = connections.check(connection_id, retry=True)      # what «Check again» does: no model runs
        except Exception:  # noqa: BLE001
            connection = None              # the pause is already lifted: a failed reading is not a failed lift
        return {**outcome, "held_tasks": len(outcome["held_tasks"]), "connection": connection}      # how many, never which

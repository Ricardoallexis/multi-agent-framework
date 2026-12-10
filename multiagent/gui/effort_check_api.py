# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected routes of «Check efforts» (EXA-T20c). Browser only: no ``/api/v1`` route, no CLI command, no MCP tool.

``GET`` shows the plan and launches nothing. ``POST .../approval`` makes the (hidden) ``effort_check`` approval, a person
decides it on the Apps card with the approvals' own challenge, and ``POST .../run`` spends it and runs the levels. This
module is the only importer of the service: nothing else can start a check.
"""
from __future__ import annotations

from typing import Any

import anyio
from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ..services.effort_check import EffortCheckServices


class ApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str | None = Field(default=None, min_length=1, max_length=128)


class RunBody(ApprovalBody):
    approval_id: str | None = Field(default=None, max_length=256)


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


def add_effort_check_routes(api: APIRouter, services: Any) -> None:
    check = EffortCheckServices(services)

    @api.get("/executors/{executor_id}/effort-check")
    async def plan(executor_id: str, model: str | None = Query(default=None, min_length=1, max_length=128)):
        return await anyio.to_thread.run_sync(check.plan, executor_id, model)

    @api.post("/executors/{executor_id}/effort-check/approval")
    async def request_approval(executor_id: str, body: ApprovalBody):
        return await anyio.to_thread.run_sync(check.request_approval, executor_id, body.model)

    @api.post("/executors/{executor_id}/effort-check/run")
    async def run(executor_id: str, body: RunBody):
        return await anyio.to_thread.run_sync(check.run, executor_id, body.model, body.approval_id)

    @api.post("/executors/{executor_id}/effort-check/stop")
    async def stop(executor_id: str, body: EmptyBody):
        return await anyio.to_thread.run_sync(check.stop, executor_id)

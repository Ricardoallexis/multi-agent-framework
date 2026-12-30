# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected context and links for GUI executor chats."""
from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from ..services.chat_context import ChatContextServices


class ContinueLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    launch_ref: StrictStr = Field(pattern=r"^[0-9a-f]{32}$")
    mode: StrictStr = Field(pattern=r"^(summary|full|none)$")
    message_chars: StrictInt = Field(ge=1, le=8000)
    task: StrictStr = Field(min_length=1, max_length=4000)
    executor_id: StrictStr = Field(min_length=1, max_length=64)
    model: StrictStr | None = Field(default=None, max_length=128)
    expected_revision: StrictInt = Field(ge=1)


class StopWaitingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: StrictInt = Field(ge=1)


def add_chat_context_routes(api: APIRouter, services) -> None:
    chat = ChatContextServices(services)

    @api.get("/executors/launch/{task_id}/context")
    def context(task_id: str, executor_id: str | None = Query(None, max_length=64),
                model: str | None = Query(None, max_length=128)):
        return chat.context(task_id, executor_id, model)

    @api.get("/executors/launch/{task_id}/sent-context")
    def sent_context(task_id: str):
        return chat.sent_context(task_id)

    @api.post("/executors/launch/{task_id}/continue-link")
    def continue_link(task_id: str, body: ContinueLinkBody):
        return chat.continue_link(task_id, launch_ref=body.launch_ref, mode=body.mode,
                                  message_chars=body.message_chars, task_text=body.task,
                                  executor_id=body.executor_id, model=body.model,
                                  expected_revision=body.expected_revision)

    @api.get("/executors/launch-links")
    def launch_links(limit: int = Query(200, ge=1, le=200)):          # the lists and the page read the same links
        return {"links": chat.links(limit)}

    @api.post("/executors/launch/{task_id}/stop-waiting")
    def stop_waiting(task_id: str, body: StopWaitingBody):
        return chat.stop_waiting(task_id, body.expected_revision)

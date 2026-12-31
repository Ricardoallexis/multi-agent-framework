# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T26: reads one file that a person adds to a request for an office area and gives its text back to the page.

``POST /gui/api/office-texts`` stores and sends nothing: the texts go with the start of the job (``POST /gui/api/runs``)."""
from __future__ import annotations

import base64
import binascii
from typing import Any

import anyio
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..services.errors import INVALID_REQUEST, ServiceError
from ..services.office_texts import FILE_MAX_BYTES

BODY_MAX_BYTES = FILE_MAX_BYTES * 4 // 3 + 64 * 1024     # the file in base64 plus the other fields of the JSON


class TextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    office: str = Field(min_length=1, max_length=120)
    area: str | None = Field(default=None, min_length=1, max_length=120)
    name: str = Field(max_length=1000)
    content_base64: str


def _refused(reason: str, **more: Any) -> ServiceError:
    return ServiceError(INVALID_REQUEST, "The file cannot be read", status=422, details={"reason": reason, **more})


async def _read_body(request: Request) -> TextBody:
    """The JSON body, never reading more than ``BODY_MAX_BYTES``. No refusal repeats what the file says."""
    raw = bytearray()
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > BODY_MAX_BYTES:
        raise _refused("text_too_large")
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_MAX_BYTES:
            raise _refused("text_too_large")
    try:
        return TextBody.model_validate_json(bytes(raw))
    except ValidationError as exc:
        raise _refused("text_unreadable", field=".".join(str(part) for part in exc.errors()[0]["loc"])) from None


def add_office_text_routes(api: APIRouter, services: Any) -> None:
    @api.post("/office-texts")
    async def read_office_text(request: Request) -> dict[str, Any]:
        body = await _read_body(request)
        try:
            raw = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError):
            raise _refused("text_unreadable") from None
        # In a thread: a Word file is opened and read there, and the window has to answer meanwhile.
        return await anyio.to_thread.run_sync(lambda: services.office_texts.read(body.office, body.area, body.name, raw))

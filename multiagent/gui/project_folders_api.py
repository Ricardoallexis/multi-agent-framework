# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Token-protected GUI routes for local project folders (CAR-T01).

Browser only: no ``/api/v1`` route, no CLI command, no MCP tool. Folders are
registered exclusively from the native desktop dialog result; no path or actor
field is accepted in request bodies.
"""
from __future__ import annotations

from typing import Any, Literal

import anyio
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool


class EmptyPickBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PickFolderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["en", "es"] | None = None


class FolderContextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    office_id: str | None = Field(default=None, max_length=128)
    area_id: str | None = Field(default=None, max_length=128)
    project_name: str | None = Field(default=None, max_length=200)
    mode: str | None = Field(default=None, max_length=64)
    touch: StrictBool = False


class FolderPermissionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission: Literal["read", "write"] = "write"
    approval_id: str | None = Field(default=None, min_length=1, max_length=256)


def add_project_folder_routes(api: APIRouter, services: Any) -> None:
    """Mount ``/gui/api/project-folders*`` routes (Bearer token and JSON required by ``api``)."""

    def folders() -> Any:
        return services.project_folders

    @api.get("/project-folders")
    async def list_project_folders() -> dict[str, Any]:
        return {"folders": await anyio.to_thread.run_sync(folders().list)}

    @api.post("/project-folders/pick")
    async def pick_project_folder(body: PickFolderBody, request: Request) -> dict[str, Any]:
        picker = getattr(request.app.state, "folder_picker", None)
        return await anyio.to_thread.run_sync(lambda: folders().pick(picker=picker, language=body.language))

    @api.patch("/project-folders/{folder_id}")
    async def update_project_folder(folder_id: str, body: FolderContextBody) -> dict[str, Any]:
        updated = await anyio.to_thread.run_sync(
            lambda: folders().update_context(
                folder_id,
                office_id=body.office_id,
                area_id=body.area_id,
                project_name=body.project_name,
                mode=body.mode,
                touch=body.touch,
                fields_set=set(body.model_fields_set),
            )
        )
        return {"folder": updated}

    @api.post("/project-folders/{folder_id}/permission/request")
    async def request_write_permission(folder_id: str, body: EmptyPickBody) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(folders().request_write_permission, folder_id)

    @api.patch("/project-folders/{folder_id}/permission")
    async def set_folder_permission(folder_id: str, body: FolderPermissionBody) -> dict[str, Any]:
        """``{folder}``; back to read only it also gives ``running_jobs``, the jobs that may keep editing until they end
        (``jobs_that_may_write``; null when they cannot be read). They are read after the change is saved."""
        updated = await anyio.to_thread.run_sync(
            lambda: folders().set_permission(
                folder_id,
                body.permission,
                approval_id=body.approval_id,
            )
        )
        if body.permission != "read":
            return {"folder": updated}
        return {"folder": updated, "running_jobs": await anyio.to_thread.run_sync(folders().jobs_that_may_write, folder_id)}

    @api.post("/project-folders/{folder_id}/remove")
    async def remove_project_folder(folder_id: str, body: EmptyPickBody) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(folders().remove, folder_id)

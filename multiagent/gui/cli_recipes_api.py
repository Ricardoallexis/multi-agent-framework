# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""Browser-only routes for the person's CLI recipes."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field


class ClosedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NameBody(ClosedBody):
    name: str = Field(min_length=1, max_length=60)


class EditBody(ClosedBody):
    name: str | None = None
    argv: list[Any] | None = None
    prompt: str | None = None
    permission_args: dict[str, list[str]] | None = None
    success: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    usage: dict[str, Any] | None = None
    models: dict[str, Any] | None = None
    efforts: dict[str, Any] | None = None


class HelpBody(ClosedBody):
    args: str = "--help"
    subcommand: str | None = None


class DraftBody(ClosedBody):
    previous: dict[str, Any] | None = None
    correction: str = ""
    confirm_cloud: bool = False
    cloud_model: str | None = None
    approval_id: str | None = None


def add_cli_recipe_routes(api: APIRouter, services) -> None:
    recipes = services.cli_recipes

    @api.get("/cli-recipes")
    def list_recipes():
        return recipes.list()

    @api.post("/cli-recipes")
    def add_recipe(body: NameBody):
        return recipes.add(body.name, actor="user:gui")

    @api.put("/cli-recipes/{identifier}")
    def edit_recipe(identifier: str, body: EditBody):
        return recipes.edit(identifier, body.model_dump(exclude_unset=True), actor="user:gui")

    @api.post("/cli-recipes/{identifier}/remove")
    def remove_recipe(identifier: str, body: ClosedBody):
        return recipes.remove(identifier, actor="user:gui")

    @api.post("/cli-recipes/{identifier}/program/pick")
    def pick_program(identifier: str, body: ClosedBody, request: Request):
        return recipes.pick(identifier, picker=getattr(request.app.state, "file_picker", None), actor="user:gui")

    @api.post("/cli-recipes/{identifier}/help")
    def read_help(identifier: str, body: HelpBody):
        return recipes.read_help(identifier, args=body.args, subcommand=body.subcommand, actor="user:gui")

    @api.post("/cli-recipes/{identifier}/check")
    def check_recipe(identifier: str, body: ClosedBody):
        return recipes.check(identifier, actor="user:gui")

    @api.post("/cli-recipes/{identifier}/draft")
    def draft_recipe(identifier: str, body: DraftBody):
        return recipes.draft(identifier, **body.model_dump(), actor="user:gui")

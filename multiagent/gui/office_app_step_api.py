# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI door for a person's one-use approval of an office area app step."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..executors.effort_levels import LEVEL_PATTERN
from .launch_click import launch_click
from .runs import run_view


class AppStepBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executor_id: str = Field(min_length=1, max_length=120)
    model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=20, pattern=LEVEL_PATTERN)
    approval_id: str | None = Field(default=None, max_length=256)
    accept_quota_warning: StrictBool = False         # the person read how little quota is left and starts it anyway, this once


def add_office_app_step_routes(api: APIRouter, services: Any) -> None:
    @api.get("/runs/{run_id}/app-step")
    def app_step_status(run_id: str) -> dict[str, Any]:
        return services.office_app_step.status(run_id)

    @api.get("/app-step/support")
    def app_step_support(bundle: str, workflow_id: str, executor_id: str | None = None) -> dict[str, Any]:
        return services.office_app_step.support(bundle, workflow_id, executor_id)

    @api.post("/runs/{run_id}/app-step")
    async def app_step(run_id: str, body: AppStepBody) -> dict[str, Any]:
        result = await services.office_app_step.run(
            run_id, executor_id=body.executor_id, model=body.model, effort=body.effort,
            accept_quota_warning=body.accept_quota_warning,
            click=lambda fields: launch_click(services, body.approval_id,
                                              operation="office_app_step", task_id=run_id, fields=fields))
        if result["reason"] == "":
            return {**result, "run": run_view(services, result["run"])}
        return result

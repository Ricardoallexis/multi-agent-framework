# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""An office asks Antigravity for a text with little quota left, through the real launch and a simulated program."""
from __future__ import annotations

from contextlib import asynccontextmanager

import anyio
import pytest

from multiagent.services.app_draft import AppDraftServices
from test_executor_antigravity import MODEL, service_run
from test_orq_t71b import world  # noqa: F401 - the shared world of the fixture below
from test_orq_t73a_backend import agy, pause_of, result  # noqa: F401
from test_orq_t79 import two_quotas


@pytest.mark.parametrize("left,accepted,reason,floor,starts", [
    (12, False, "low_quota", "quota_below_launch_floor", 0),
    (12, True, "", None, 1),
    (8, False, "low_quota", "quota_below_pause_floor", 0),
    (0, True, "limit_reached", None, 0),
    (40, False, "", None, 1),
])
def test_the_reason_is_true_and_only_the_person_starts_it_with_little_quota(agy, left, accepted, reason, floor, starts):
    agy.fake_agy.set(usage={"stdout": two_quotas(left, 100)}, run=service_run(result()))
    runner, clicks, before = AppDraftServices(agy.services), [], len(agy.fake_agy.runs())

    @asynccontextmanager
    async def click(fields):
        clicks.append(fields)
        yield

    async def go():
        return await runner.run(click=click, executor_id="antigravity_cli", model=MODEL, fingerprint="f" * 64, payload="PERSON_INPUTS: hi",
                                objective="Write", title="Office area draft", group_prefix="OfficeStep-", timeout_seconds=30,
                                accept_quota_warning=accepted)

    answer = anyio.run(go)
    assert answer["reason"] == reason and (answer.get("limit") or {}).get("reason") == floor
    assert len(agy.fake_agy.runs()) - before == starts
    assert clicks[0].get("accept_quota_warning", False) is accepted           # the click covers it, and only then says it
    if left == 12:
        assert pause_of(agy) is None                                        # with 10 to 15 % left nothing is paused

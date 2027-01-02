# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""How both backends save a finished attempt of a step, and how a resumed run finds it saved (ORQ-T82).

The attempt is saved whole first; then the run leaves the step: the feedback it answered is cleared, the context may be
compacted, a person may have to review it, the cursor moves. That cannot be one transaction (a compaction calls a model),
so the process may die in between with the cursor still on the finished step. A resumed run therefore looks at the step
its cursor is on before running it, and if it is already finished it only leaves it.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


def save_finished_step(store, artifacts, *, run_id: str, index: int, step, attempt: int,
                       context: dict[str, Any], data: dict[str, Any], model_id: str,
                       completed: Mapping[str, Any] | None = None,
                       events: Iterable[tuple[str, dict[str, Any]]] = ()) -> None:
    """Save the attempt, its artifact, ``events`` and ``step_completed`` (with the ``completed`` fields) in one commit.

    The file goes first: a saved artifact always has it. One left by an attempt that died before the commit is replaced,
    because the next try has the same number and may answer something else. The file and the output of an attempt that is
    already finished, or of a run this process does not have any more, are never replaced (``RunMovedOn``).
    """
    store.check_attempt_open(run_id, step.id, attempt)
    path = artifacts.write(run_id=run_id, step_index=index, step_id=step.id, attempt=attempt, data=data, replace=True)
    shown = artifacts.shown(path)
    store.save_finished_step(
        run_id=run_id, step_id=step.id, attempt=attempt, input_data=context, output_data=data, model_id=model_id,
        prompt_id=step.prompt_id or "", prompt_version=step.prompt_version or 0, kind=step.contract, path=shown,
        events=[*events, ("step_completed", {"step_id": step.id, "attempt": attempt, "artifact_path": shown,
                                             **(completed or {})})],
    )


def resume_finished_step(store, artifacts, *, run_id: str, index: int, step) -> int | None:
    """The attempt of the step at the cursor that is already finished, so the run only has to leave it; else None.

    An earlier version saved the output, the file, the artifact and the event one by one, in that order: what is missing
    after the output is rebuilt from it.
    """
    finished = store.finished_attempt(run_id, step.id)
    if finished is None:
        return None
    attempt, data = finished["attempt"], finished["output"]
    path = artifacts.write(run_id=run_id, step_index=index, step_id=step.id, attempt=attempt, data=data, replace=True)
    shown = artifacts.shown(path)
    store.add_artifact(run_id=run_id, step_id=step.id, attempt=attempt, kind=step.contract, path=shown, data=data)
    if not finished["announced"]:
        store.db.log_event(run_id, "step_completed", {
            "step_id": step.id, "attempt": attempt, "artifact_path": shown,
            **({"function": step.function} if step.function is not None else {})})
    return attempt

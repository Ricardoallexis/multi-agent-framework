# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""USO-T20: which quota windows count for each model of an app, and what that leaves. Pure: nothing is measured here.

An app may have one quota for all its models, one for each group of them, and a week of its own for some model. This is the one
place that tells them apart: the screens read its result, and no page has a list of groups or of models.

* A window without a group counts for every model.
* A window of a group counts for the models of that group, and the week of a model for that model alone.
* A model that cannot be placed counts with every window, and so does the app's own model, whose name is not known here.

``antigravity_cli`` checks its quota before each launch, and stops the whole app when the model it was asked for has none left. Its
models are placed by the rule of that adapter, so a page never offers what the launch would refuse. In any other app a model belongs
to the group whose name has the first word of the model («beta-2» in «Beta and Delta models»).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Iterable, Mapping, NamedTuple, Sequence

from ..executors.antigravity import applicable_limits
from ..sessions.usage_sources import parse_instant

MODEL_WEEKLY = "model_weekly"
LIMIT_REACHED = "limit_reached"
_CLAUDE_MODEL_WEEK = re.compile(r"seven_day_([a-z0-9_]{1,40})")          # the type Claude gives to the week of one model


class _Line(NamedTuple):
    window: Any
    name: str
    index: int


def _percent(window: Mapping[str, Any]) -> float | None:
    value = window.get("used_percent")
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def used_up(window: Mapping[str, Any]) -> bool:
    percent = _percent(window)
    return window.get("state") == LIMIT_REACHED or percent is not None and percent >= 100


def _group(window: Mapping[str, Any]) -> str:
    group = window.get("group")
    return group if isinstance(group, str) else ""


def row_windows(items: Iterable[Any] | None) -> list[dict[str, Any]]:
    """The windows of a usage reading as a connection row keeps them.

    The week of one model carries the name of the model as its group. A limit that the app told without a figure keeps its state:
    without it nothing in the row would say that the window ran out."""
    windows = []
    for item in items or ():
        if not isinstance(item, Mapping):
            continue
        window = {"window": item.get("window"), "group": item.get("group"),
                  "used_percent": item.get("used_percent"), "resets_at": item.get("resets_at")}
        if window["window"] == MODEL_WEEKLY and not window["group"]:
            named = _CLAUDE_MODEL_WEEK.fullmatch(str(item.get("detail") or ""))
            window["group"] = named.group(1).replace("_", " ").title() if named else None
        if item.get("state") == LIMIT_REACHED and not used_up(window):
            window["state"] = LIMIT_REACHED
        windows.append(window)
    return windows


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z]+|[0-9]+", text.lower())


def _by_name(lines: Sequence[_Line], model: str) -> list[_Line]:
    asked = _words(model)
    if not asked:
        return list(lines)
    groups = [line for line in lines if line.window != MODEL_WEEKLY]
    mine = [line for line in groups if asked[0] in _words(line.name)]
    if groups and not mine:
        return list(lines)

    def own(line: _Line) -> bool:
        name = _words(line.name)
        return bool(name) and any(asked[at:at + len(name)] == name for at in range(len(asked)))

    return [line for line in lines if line in mine or line.window == MODEL_WEEKLY and own(line)]


_ADAPTER_RULES = {"antigravity_cli": applicable_limits}


def windows_of(app_id: str, windows: Sequence[Mapping[str, Any]], model: str) -> list[Mapping[str, Any]]:
    """The windows that count for ``model``, in their order."""
    lines = [_Line(window.get("window"), _group(window), index) for index, window in enumerate(windows) if _group(window)]
    if not model or not lines:
        return list(windows)
    chosen = {line.index for line in _ADAPTER_RULES.get(app_id, _by_name)(lines, model)}
    return [window for index, window in enumerate(windows) if not _group(window) or index in chosen]


def _all_back(windows: Sequence[Mapping[str, Any]]) -> tuple[datetime, str] | None:
    """When the last of these windows comes back, or ``None`` when one of them does not say it."""
    times = [(parse_instant(window.get("resets_at")), window.get("resets_at")) for window in windows]
    return max(times) if times and all(moment is not None for moment, _ in times) else None


def _groups(windows: Iterable[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    """The windows of each group of models. The week of one model is not a group."""
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for window in windows:
        if _group(window) and window.get("window") != MODEL_WEEKLY:
            groups.setdefault(_group(window), []).append(window)
    return groups


def app_limit(windows: Sequence[Mapping[str, Any]] | None) -> dict[str, Any] | None:
    """``{"resets_at": ...}`` when no model of the app has quota, else ``None``.

    That is when a window of all of them ran out, or every group has one that did. The app comes back with its first group, and
    never before the windows that count for everything. The week of one model stops that model, never the app."""
    windows = list(windows or ())
    common = [window for window in windows if not _group(window) and used_up(window)]
    ended = [[window for window in group if used_up(window)] for group in _groups(windows).values()]
    every = bool(ended) and all(ended)
    if not common and not every:
        return None
    first = min((back for back in map(_all_back, ended) if back is not None), default=None) if every else None
    whole = _all_back(common) if common else None
    if common and whole is None or every and first is None:
        return {"resets_at": None}
    return {"resets_at": max(back for back in (first, whole) if back is not None)[1]}


def _fullest(windows: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    measured = [window for window in windows if _percent(window) is not None]
    return max(measured, key=lambda window: window["used_percent"]) if measured else None


def app_binding(windows: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The window that says how much the app as a whole has left: the fullest one of the group with the most room."""
    common = [window for window in windows if not _group(window)]
    fullest = [_fullest([*common, *group]) for group in _groups(windows).values() or [[]]]
    measured = [window for window in fullest if window is not None]
    return min(measured, key=lambda window: window["used_percent"]) if measured else None


def _entry(app_id: str, windows: Sequence[Mapping[str, Any]], model: str, floors: tuple[Any, Any]) -> dict[str, Any]:
    mine = windows_of(app_id, windows, model)
    ended, fullest = [window for window in mine if used_up(window)], _fullest(mine)
    apart = [{"window": window.get("window"), "group": window.get("group")} for window in mine] if len(mine) < len(windows) else None
    if ended:
        back = _all_back(ended)
        return {"state": "spent", "remaining_percent": 0, "resets_at": back[1] if back else None, "windows": apart}
    left = None if fullest is None else 100 - fullest["used_percent"]
    ask, least = floors
    state = ("ok" if left is None or ask is None or left >= ask else "least" if least is not None and left < least else "low")
    return {"state": state, "remaining_percent": left, "resets_at": fullest.get("resets_at") if fullest else None, "windows": apart}


def models_quota(row: Mapping[str, Any] | None, models: Iterable[str]) -> dict[str, dict[str, Any]]:
    """What the quota of a connection row leaves to each model: ``{model: {state, remaining_percent, resets_at, windows}}``.

    ``""`` is the app's own model. ``state`` is ``ok``, ``low`` or ``least`` (under the floors of an app that asks before starting),
    or ``spent``. ``windows`` names the ones that count for the model, or is ``None`` when all of them do. ``{}`` when the app has one
    quota for all its models, which the row itself already tells, or when it was not measured."""
    quota = (row or {}).get("quota") or {}
    windows = [window for window in quota.get("windows") or () if isinstance(window, Mapping)]
    if not any(_group(window) for window in windows) or not any(used_up(window) or _percent(window) is not None for window in windows):
        return {}
    floors = quota.get("launch_floor_remaining_percent"), quota.get("pause_floor_remaining_percent")
    names = dict.fromkeys(["", *(name for name in models if isinstance(name, str))])
    return {name: _entry(str((row or {}).get("id") or ""), windows, name, floors) for name in names}

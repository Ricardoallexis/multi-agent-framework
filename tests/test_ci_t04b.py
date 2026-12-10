# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""CI-T04b: ``create_app(gui=False)`` builds the API without mounting the operator GUI; the default still mounts it."""
from __future__ import annotations

import pytest

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.services import ApplicationServices


@pytest.fixture
def services(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False,
                        execution_backend="mock", mock_mode=True, gemini_api_key="",
                        openai_api_key="", openai_enabled=False)
    built = ApplicationServices.create(settings)
    yield built
    built.runs.close()


def _paths(app):
    return [getattr(route, "path", "") for route in app.routes]


def _api_routes(app):
    return sorted((route.path, tuple(sorted(getattr(route, "methods", None) or ())))
                  for route in app.routes if getattr(route, "path", "").startswith("/api/v1"))


def test_gui_false_has_no_gui_routes(services):
    app = create_app(services=services, gui=False)
    assert [path for path in _paths(app) if path == "/gui" or path.startswith("/gui/")] == []
    assert not hasattr(app.state, "approval_sessions")


def test_gui_false_keeps_every_api_route(services):
    with_gui = create_app(services=services)
    without_gui = create_app(services=services, gui=False)
    assert _api_routes(without_gui) == _api_routes(with_gui)
    assert _api_routes(without_gui)


def test_default_still_mounts_gui(services):
    app = create_app(services=services)
    paths = _paths(app)
    assert "/gui/" in paths
    assert "/gui/static" in paths
    assert any(path.startswith("/gui/api/") for path in paths)
    assert hasattr(app.state, "approval_sessions")

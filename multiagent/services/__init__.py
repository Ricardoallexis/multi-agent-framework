# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Application services: the public Python API of the framework.

One facade used by every interface (HTTP API, CLI and later UI, MCP server and
notebooks), so they all behave the same way::

    services = ApplicationServices.create(bundles={"my_team": "path/to/bundle"})
    services.definitions.list_workflows()
    run = services.runs.create(RunRequest(workflow_id="...", project_name="demo"))
    services.runs.approve(run["id"])
    services.tasks.ready_tasks(group_id="ORQ")
    services.envelopes.get_envelope("ORQ-T25")
    services.review_requests.request_review("ORQ-T25", actor="user:ana")
    services.executors.run_task("ORQ-T25", "codex_cli", actor="executor:codex_cli")
    services.sessions.list_sessions(source="codex")
    services.projects.get("mkt")
    services.activities.start("mkt", "Review the brief", actor="user:ana")
    services.usage.plans()
    services.inbox.post("run", run["id"], message_id="m1", kind="note", text="Prefer short titles", actor="user:ana")

Methods return JSON-ready data and report known failures as ``ServiceError``
(``code``, ``message``, ``status``, ``details``; see ``errors``).

Bundles are registered by name, in Python only. A bundle may ship a
``contracts.py`` that is imported, so register trusted folders only; remote
interfaces refer to bundles by name and never by path.
"""
from __future__ import annotations

import re
from pathlib import Path
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Mapping

from .acp_agents import AcpAgentServices
from .cli_recipes import CliRecipeServices
from .activities import ActivityServices
from .assignment import AssignmentServices
from .bundle_scans import BundleScanServices
from .definitions import DefinitionServices
from .decisions import DecisionServices
from .connections import ConnectionServices
from .concurrency import ConcurrencyServices
from .envelopes import EnvelopeServices
from .evaluation import EvaluationServices
from .errors import NOT_FOUND, ServiceError, service_errors, translate
from .executors import ExecutorServices
from .executor_activations import ExecutorActivationServices
from .first_run import FirstRunServices
from .gates import GateServices
from .gui_settings import GuiSettingsServices
from .inbox import InboxServices
from .memory import MemoryServices
from .new_session import NewSessionServices
from .offices import OfficeServices
from .office_app_step import OfficeAppStepServices
from .office_texts import OfficeTextsServices
from .office_package_chat import OfficePackageChatServices
from .office_rehearsal import OfficeRehearsalServices
from .plans import PlanServices
from .installed import InstalledServices
from .plan_autoadvance import PlanAutoAdvance
from .plan_proposals import PlanProposalServices
from ..planning import PlanningServices
from .project_folders import ProjectFolderServices
from .projects import ProjectServices
from .reports import build_run_report, render_run_report_markdown
from .review_requests import ReviewRequestServices
from .review_chain import ReviewChainServices
from .runs import RunServices
from .sessions import SessionServices
from .tasks import TaskServices
from .teams import TeamServices
from .usage import UsageServices
from .user_approvals import UserApprovalServices

if TYPE_CHECKING:
    from ..bootstrap import System
    from ..config import Settings

__all__ = [
    "ActivityServices",
    "ApplicationServices",
    "BundleScanServices",
    "ConnectionServices",
    "DefinitionServices",
    "DecisionServices",
    "EnvelopeServices",
    "EvaluationServices",
    "ExecutorServices",
    "GateServices",
    "InboxServices",
    "InstalledServices",
    "MemoryServices",
    "NewSessionServices",
    "OfficeServices",
    "OfficeAppStepServices",
    "PlanServices",
    "PlanProposalServices",
    "PlanningServices",
    "ProjectFolderServices",
    "ProjectServices",
    "build_run_report",
    "render_run_report_markdown",
    "ReviewRequestServices",
    "RunServices",
    "ServiceError",
    "SessionServices",
    "TaskServices",
    "TeamServices",
    "UsageServices",
    "UserApprovalServices",
    "service_errors",
    "translate",
]

_BUNDLE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,119}$")


class ApplicationServices:
    """Facade over one ``System``: ``definitions``, ``runs``, ``tasks``, ``gates``, ``envelopes``, ``assignment``,
    ``executors``, ``sessions``, ``projects``, ``activities``, ``usage``, ``inbox``, ``memory`` and ``new_session``."""

    def __init__(self, system: System, *, bundles: Mapping[str, str | Path] | None = None,
                 trust_functions: Iterable[str] = ()):
        self.system = system
        self._trust_functions = frozenset(trust_functions)  # PAQ-T03: names whose functions.py may load, this start only
        self._bundles: dict[str, Path] = {}
        for name, path in (bundles or {}).items():
            if not _BUNDLE_NAME.fullmatch(name):
                raise ValueError(f"Invalid bundle name: {name!r}")
            self._bundles[name] = Path(path).resolve()
        # PAQ-T01: what was installed starts by itself, after the --bundle options (a repeated name stops the start).
        self.installed = InstalledServices(self)
        self.installed.load_registry()
        self.installed.check_trusted_names()
        self.offices = OfficeServices(self)   # OFI-T03: the areas are packages above; this reads offices.json only
        self.offices.load_registry()
        self.office_app_step = OfficeAppStepServices(self)
        self.office_texts = OfficeTextsServices(self)   # OFA-T26: the texts a person adds to a request
        self.definitions = DefinitionServices(self)
        self.runs = RunServices(self)
        self.tasks = TaskServices(self)
        self.plans = PlanServices(self)
        self.plan_proposals = PlanProposalServices(self)
        self.plan_autoadvance = PlanAutoAdvance(self)
        self.planning = PlanningServices(self)
        self.gates = GateServices(self)
        self.envelopes = EnvelopeServices(self)
        self.review_requests = ReviewRequestServices(self)   # ORQ-T71a: creates a reviewer task, launches nothing
        self.review_chain = ReviewChainServices(self)
        self.evaluation = EvaluationServices(self)
        # The executor service goes first: its adapters (with its session guard) are what the assignment registry loads.
        self.executors = ExecutorServices(self)
        # EXA-T21c: the adapters of the CLI recipes the person saved join the four apps' (read when the registry loads;
        # ``cli_recipes`` exists by then, and an invalid recipe has no adapter).
        self.assignment = AssignmentServices(
            self, adapters=lambda: [*self.executors.build_adapters(), *self.cli_recipes.adapters()])
        self.sessions = SessionServices(self)
        self.project_folders = ProjectFolderServices(self)
        self.projects = ProjectServices(self)
        self.activities = ActivityServices(self)
        self.usage = UsageServices(self)
        self.connections = ConnectionServices(self)
        self.inbox = InboxServices(self)
        self.memory = MemoryServices(self)
        self.decisions = DecisionServices(self)
        self.teams = TeamServices(self)
        self.new_session = NewSessionServices(self)
        self.office_package_chat = OfficePackageChatServices(self)
        self.office_rehearsal = OfficeRehearsalServices(self)
        self.user_approvals = UserApprovalServices(self)
        self.bundle_scans = BundleScanServices(self)
        self.gui_settings = GuiSettingsServices(self)
        self.concurrency = ConcurrencyServices(self)
        self.acp_agents = AcpAgentServices(self)
        self.cli_recipes = CliRecipeServices(self)
        self.executor_activations = ExecutorActivationServices(self)
        self.first_run = FirstRunServices(self)
        # The engine of the system reads the availability policy from the inbox, the same place that accepts the messages.
        engine = getattr(system, "engine", None)
        if engine is not None:
            engine.availability_source = self.inbox.policy
            engine.concurrency_source = self.concurrency      # PAR-T05: the saved mode reaches native steps
            self.usage.attach(engine)      # USO-T04: the budget guard and the alerts after each recorded call
        backend = getattr(system, "backend", None)
        if backend is not None and backend is not engine and "inbox" in backend.capabilities:
            backend.availability_source = self.inbox.policy

    @classmethod
    def create(cls, settings: Settings | None = None, *,
               bundles: Mapping[str, str | Path] | None = None, trust_functions: Iterable[str] = (),
               **system_options: Any) -> ApplicationServices:
        """Build the runtime (``build_system``) and wrap it."""
        from ..bootstrap import build_system

        return cls(build_system(settings, **system_options), bundles=bundles, trust_functions=trust_functions)

    @property
    def settings(self) -> Settings:
        return self.system.settings

    def bundle_names(self) -> list[str]:
        return sorted(self._bundles)

    def register_bundle(self, name: str, folder: Path) -> None:
        """Register a bundle in the running process and drop its cached runtime, so the next run reads ``folder``."""
        if not _BUNDLE_NAME.fullmatch(name):
            raise ValueError(f"Invalid bundle name: {name!r}")
        self._bundles[name] = Path(folder).resolve()
        self.runs.release_bundle(name)

    def unregister_bundle(self, name: str) -> None:
        """Take a bundle out of the running process and stop its worker; its stored runs are kept."""
        self._bundles.pop(name, None)
        self.runs.release_bundle(name)

    def bundle_path(self, name: str) -> Path:
        """Folder of a registered bundle; ``ServiceError(not_found)`` otherwise.

        For service implementations only: paths are never returned to callers.
        """
        try:
            return self._bundles[name]
        except KeyError:
            installed = getattr(self, "installed", None)
            if installed is not None:
                installed.raise_if_unloadable(name)  # a changed or missing copy: 409 installed_bundle_changed
            raise ServiceError(NOT_FOUND, f"Bundle not found: {name}", status=404) from None

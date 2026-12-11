# Roadmap

This roadmap captures the capabilities and directions discussed for Multi-Agent Framework. It is intentionally not tied to delivery dates, milestones, or commitments. Priorities may change as the architecture, model ecosystem, hardware requirements, and contributor feedback evolve.

This roadmap is a **living document**: it is updated whenever priorities, findings, or architecture decisions change, and each release lists the roadmap changes it publishes in the [changelog](CHANGELOG.md).

**How to read it:** checked items (`[x]`) work today; unchecked items are planned and not implemented. The long-term direction is described by the principles below. [`docs/COMPARISON.md`](docs/COMPARISON.md) gives the status of each capability in one table, and the current release is shown at the top of [`README.md`](README.md).

**Domain neutrality:** the core stays domain-neutral. Software development, architecture and engineering, research, design, finance, operations, or media production are implemented through configuration, presets, plugins, adapters, workflows, or projects built on the framework, without domain-specific logic in the core.

**Guiding principle:** reuse mature, stable components behind adapters instead of rebuilding them. [Microsoft Agent Framework](https://github.com/microsoft/agent-framework) (the successor of AutoGen) is the main candidate for graph execution, MCP, A2A, AG-UI, and OpenTelemetry. It is planned as an **optional** execution backend: the framework's configuration, runs, contracts, Human Bridge, and artifacts stay independent of any backend, and the default backend keeps working without it.

**Autonomy principle:** today the runtime executes declared workflows. Steps, order, and main conditions are defined before a run starts, and models produce each step's content.

The target is governed autonomy, reached through the team, planning, and routing areas below. A planner or orchestrator will decompose objectives, assign and delegate tasks, consult specialists, request reviews, replan, and choose routes dynamically. It will act within the organization, roles, capabilities, permissions, contracts, budgets, gates, scoped workspaces, and policies the user declares, and escalate to a human when needed.

The declarative structure stays, but it defines limits and relationships instead of every transition. The goal is autonomous orchestration within declared organizational constraints, not unrestricted conversation between agents.

## Development order

The order follows technical dependencies and changes as the project learns (see the changelog). The [stage plan](docs/ROADMAP_STAGES.md) breaks each stage into sub-stages and tasks with their dependencies, and shows which work can run in parallel.

1. **S0–S3 ✅** Stable core; application services and HTTP parity; operator UI stage 0; local usage telemetry.
2. **S4** Execution backend abstraction (native, mock, and optional Microsoft Agent Framework), in parallel with **S5** tool and capability contracts. Delivered: the backend interface, the native and Mock backends with a conformance suite, provider-level concurrency limits, and the S5 contracts, registry, permissions, and capability ids. Still open: the optional Microsoft Agent Framework backend and the CPU, RAM, and GPU part of the scheduler.
3. **S6** Team definitions and team design from a prompt, then **S7** collaborative team primitives. Delivered: team definitions, validation, the organization chart, role-bound steps, and the supervised and autonomous modes. Still open: generating a team from a prompt and most of the S7 primitives (change-proposal queue, result visibility, workspace sync, per-member budgets).
4. **S8** Planning and delegation: manual first, then semi-automatic and automatic. Delivered: plans as data on the existing engine, named pluggable planners, and saved proposals that wait for a person's decision. Still open: automatic planning, replanning, temporary teams, and the full plan schema.
5. **S9** Interoperability. The MCP server can start at any time; channels and clients follow the tool contracts. Delivered in part: the MCP server, a Python-only MCP client, confirmation-gated open-in-app actions, and the four executor adapters plus ACP. Still open: the shared-folder channel, A2A, and a client that is configurable from settings.
6. **S10–S13** Observability and evaluation, routing and local AI, memory and context, and human-in-the-loop improvements. They advance in parallel lanes when their dependencies are met.
   The disabled-by-default economic routing profile uses classified model levels and current price evidence, with bounded quality-failure escalation and cost telemetry. Claude, Codex, Copilot, and supervised Antigravity (`agy`) executor adapters and their task launch path are implemented but disabled by default (`antigravity_cli` also requires accepting a third-party notice and applies `/usage` quota floors before launch: under 15 % a person can accept the warning for one launch, and 0 % always stops it); their CI coverage uses synthetic executables. The real test of 2026-11-24 ran a local Ollama model and Copilot from the GUI; Codex ran real tasks of the private pilot from the command line on 2026-12-07 and Copilot ran one from the GUI on 2026-12-09, but no executor has been measured with the benchmark yet. Real adoption measurements require user authorization and budget.
7. **S14–S15** S14 includes the three-zone operator GUI at `/gui/` (the one local interface for 1.0), the guided workflow chat, session panels and agent tree, the usage view, and a project work map. It also ships work that has no checkbox of its own: the office layer (installable, exportable offices with per-area privacy), ACP conversations with executors, project folders registered from the native dialog, an optional desktop window, the Tasks view, and the GUI in English and Spanish. It remains a partial delivery: the remaining UI stages continue in S14. The advanced operator interface follows once OpenTelemetry, MCP, and concurrent planning exist.
8. **S16** Presets, examples, and catalog, including reference tool stacks. The research and examples can start early because they do not block the core.
9. **S17** Security, developer experience, and releases, continuously; **S18** a future M2 generation only if compatibility cannot be kept.

## First public baseline — `M1-B01-F00-alpha`

**Progress:** `██████████` 15/15 · 100% <!-- progress -->

The first public baseline is backend-first and provides the foundation for the rest of the project:

- [x] Deterministic multi-agent workflow engine.
- [x] Declarative YAML workflows.
- [x] Specialized agents for research, strategy, content creation, branding, and visual pre-production.
- [x] Model routing with preferred models and fallbacks.
- [x] Ollama support for local inference.
- [x] Gemini and OpenAI adapters for optional cloud execution.
- [x] `auto`, `local`, `cloud`, and `human_guided` execution modes.
- [x] Human-in-the-loop review, approval, revision, rejection, and externally executed steps.
- [x] Structured Pydantic contracts between workflow steps.
- [x] SQLite persistence for projects, runs, artifacts, assets, publications, telemetry, and brand profiles.
- [x] CLI and FastAPI API.
- [x] Cancellation, checkpoints, worker recovery, and execution budgets.
- [x] Private `.local/` workspace for secrets and runtime data.
- [x] Public code, documentation, prompts, examples, fixtures, and identifiers standardized in English.
- [x] Automated tests and GitHub Actions CI.

## Orchestration and agent runtime

**Progress:** `████░░░░░░` 6/14 · 43% <!-- progress -->

- [ ] Expand the workflow engine so new agents and workflows can be added with minimal changes to the core runtime.
  - [x] Load definition bundles (workflows, agents, prompts, and contracts) from outside the package, validate them, and run them through a generic request from Python, the HTTP API, and the CLI.
- [x] Provide one public application-services layer in Python, used by the CLI, the HTTP API, a future UI, and an MCP server, including generic run requests and structured validation errors over HTTP.
- [ ] Introduce an execution backend abstraction: native (default), mock, and an optional Microsoft Agent Framework backend.
- [ ] Support richer conditional routing, branching, retries, dependencies, and reusable workflow fragments by compiling workflow definitions to the optional Microsoft Agent Framework backend instead of building a separate graph engine.
- [ ] Improve agent-to-agent context management while preserving explicit contracts and traceability.
  - [x] Assemble each step's context as ordered, hashed parts and, when a catalog context profile is enabled, replace older step outputs with validated summaries while inputs, the output contract, and the latest outputs stay literal (opt-in).
- [x] Add stronger validation for workflow definitions before execution.
- [ ] Improve cancellation, pause/resume, recovery, idempotency, and long-running execution behavior. A single inline run launched from the GUI can be stopped through a token-protected server route that keeps the usual cancelled outcome (EXA-T22), and the executor chat has a Stop button for it.
  - [x] Hold a task that reached a usage limit until the limit resets, or until a declared condition holds (dependency, integration window, or approval), then resume the same session; every hold and resumption is recorded as an event.
- [x] Support multiple workers and controlled concurrency.
- [ ] Bound them with a resource-aware scheduler (CPU, RAM, GPU/VRAM, and provider limits) that works with any backend.
- [ ] Formalize compatibility rules for workflows, contracts, prompts, migrations, and provider adapters.
- [ ] Provide a clearer plugin/extension model for custom agents, tools, skills, providers, and workflows.

## Intelligent model routing

**Progress:** `████░░░░░░` 6/14 · 43% <!-- progress -->

The framework is intended to use the orchestrator to choose the most appropriate model for each task rather than relying on one model for every capability.

**Implemented in part:** T14 adds opt-in routing profiles, candidate filters, routing evidence, and observable run-scoped usage summaries; T15 adds descriptor-based assignment preview and a guarded task claim. ORQ-6 adds task launch, resume, and open operations through Claude, Codex, and Copilot adapters, and GEM-T03 adds the supervised Antigravity (`agy`) adapter for task launch (requiring third-party notice acceptance and `/usage` quota floors that a person can accept for one launch, except at 0 %; resume and app-open are unsupported); all remain disabled by default. An opt-in availability policy (off by default) adds background task launch with a heartbeat, an inbox for the person's messages read at step or attempt boundaries without approving anything, and a hand-off to a new session at an attempt boundary; it is tested only with fake executors ([architecture](docs/ARCHITECTURE.md#availability-opt-in)). CI exercises these paths with synthetic executables. Real runs exist (Copilot and a local model on 2026-11-24, Codex on 2026-12-07, Copilot from the GUI on 2026-12-09), and EXA-T18 accepts the effort levels Codex and Copilot document, but the installed CLIs are not measured systematically, and account authentication, live session behavior, and app visibility have not been verified. Routing and assignment remain opt-in, current executor capability evidence can remain unknown, and actual served-model and cost outcomes are not measured. The checklist below tracks full roadmap items, so these partial implementations do not count as completed items. See [model routing and task assignment](docs/model-routing.md) and [executor applications](docs/EXECUTORS.md).

- [ ] Expand routing based on task type, model strengths, latency, context size, privacy, availability, and cost.
  - [x] Select a model through opt-in routing profiles that filter candidates by step kind, declared capabilities, permissions, privacy class, execution mode, health evidence, and current price evidence, and record the decision with its reasons.
- [ ] Allow explicit priority rules so text, research, image, and video tasks are routed only to suitable models.
- [ ] Add model health checks, capability discovery, and automatic fallback policies.
  - [x] Let a routing profile require fresh, provenance-checked provider health evidence before a candidate is eligible, and escalate at most one model level after an output-quality failure (opt-in).
- [ ] Track per-model quality, latency, failures, and usage to inform future routing decisions.
  - [x] Summarize attempts, successes, failures, and durations per model for one run from its recorded attempt events, and report token usage per model and level.
- [ ] Support configurable local-first, cloud-first, offline-only, and hybrid execution policies.
- [ ] Evaluate optional external structured-decision providers (for example Jev, a commercial service) behind a provider-neutral interface. The native implementation stays the default, any external provider requires an explicit opt-in, and no provider becomes a required dependency. This is a possible evaluation, not an adoption decision.
- [ ] Improve token/context budgeting and prevent avoidable context overflow.
  - [x] Estimate each prompt against the model's context window before every call, warn at a configured level, compact older context after the step, and hold paid calls that would pass a configured budget (all opt-in).
- [x] Stable prompt prefix: put the parts that do not change between calls (system text, skills, output contract) first and the variable input last, so providers' prompt caching can apply, and record cached tokens where the provider reports them.
  - [x] Local usage reports show cache-read and cache-write tokens per app, model, and level where the application reports them.
- [ ] *(proposed)* Opt-in cache of step results keyed by prompt hash, input, model, and contract version. It is disabled for human steps and non-deterministic steps, and a cache hit is recorded as an event and never as a provider call.

## Local and offline AI

**Progress:** `░░░░░░░░░░` 0/9 · 0% <!-- progress -->

Reducing dependence on paid cloud inference is a core direction of the project.

- [ ] Evaluate and integrate additional downloadable local language models.
- [ ] Start with a small set of complementary local models and expand gradually as their roles become clear.
- [ ] Assign local models according to their strengths instead of using one model indiscriminately.
- [ ] Support local research/synthesis models where practical.
- [ ] Evaluate local image-generation models and providers.
- [ ] Evaluate local video-generation models and providers as the ecosystem matures.
- [ ] Add local embedding and retrieval options for private knowledge workflows.
- [ ] Improve GPU/VRAM-aware model selection and runtime diagnostics.
- [ ] Make offline workflows usable without cloud credentials when all required capabilities are available locally.

## Research and knowledge workflows

**Progress:** `█░░░░░░░░░` 1/7 · 14% <!-- progress -->

- [ ] Expand research workflows beyond social-content use cases.
  - [x] Ship a general example bundle with a research workflow that gathers findings from a question and the user's own background and compares options (Mock-compatible).
- [ ] Add stronger source tracking, evidence normalization, contradiction handling, and freshness metadata.
- [ ] Support human-supplied research as a first-class input when automated web access is unavailable or undesirable.
- [ ] Add retrieval over project files and private knowledge sources.
- [ ] Build reusable research outputs that can feed multiple downstream agents without repeating the same work.
- [ ] Improve separation between verified facts, inference, uncertainty, and editorial interpretation.

## Content, branding, and production

**Progress:** `░░░░░░░░░░` 0/8 · 0% <!-- progress -->

- [ ] Expand content workflows for additional formats and channels.
- [ ] Improve reusable brand profiles, brand assets, tone constraints, and project-level context.
- [ ] Add richer strategy, editorial planning, SEO, and campaign workflows.
- [ ] Connect visual briefs to image-generation providers while preserving human approval points.
- [ ] Add video pre-production workflows such as concepts, scripts, shot lists, storyboards, and generation prompts.
- [ ] Support iterative review loops between strategy, copy, design, and human reviewers.
- [ ] Keep factual research, brand guidance, and generated creative content clearly separated in the data model.
- [ ] *(proposed)* Move the branding and asset domain out of the core package into a preset, so the core stays domain-neutral.

## Human-in-the-loop

**Progress:** `████████░░` 9/11 · 82% <!-- progress -->

Human control is intended to remain a first-class part of the architecture rather than an exception path.

- [x] Allow a human review after any step and resume from the next step without repeating approved work.
- [x] Improve review queues and actionable human-step requests: a task group that arrives through the API or the CLI waits for the person's click in «Aprobaciones» (ORQ-T70), a held tool call names its targets and whether it is destructive (GUI5-T33), and in simple mode «Pendientes» is one list ordered by urgency (UX-T03).
  - [x] Surface pending decisions (a task held at a limit, a step paused for escalation, a content review, or a budget cut) as actionable cards in the operator GUI and settle them through the existing approve and reject operations. Approvals for secret sends and external security queries are reserved for a click in the GUI: the CLI, the API and MCP cannot give them.
- [x] Improve the human-guided external model flow (copy the prompt, use any external chat or application, import the response, and validate it against the contract) across the CLI, the API, and the UI, as a feature for human control, interoperability, provider independence, and transparency: a read-only check reports field-level problems before submitting, and the three doors share the same validation and the same error for a stale wait (see [`docs/HUMAN_GUIDED.md`](docs/HUMAN_GUIDED.md)).
- [ ] Support approval policies per workflow, step, risk level, or project.
  - [x] Configure supervised or automatic escalation per workflow step, a budget that cuts or only warns, and a content-review policy, each pausing for a human when it applies.
- [x] Allow humans to replace an agent step with externally produced output while preserving validation and traceability: a preview validates the output and its evidence without changing the run, and a single `user:` confirmation stores the evidence, a manifest with SHA-256 hashes and a receipt as run artifacts, in Python, HTTP, the CLI and the GUI (see [`docs/HUMAN_GUIDED.md`](docs/HUMAN_GUIDED.md)). Reuse the pattern of the external-delivery importer in `tools/seguimiento/importar-paquete-nube.ps1` (manifest, integrity hashes, allowlisted paths, preview, explicit human confirmation, and an auditable receipt) as a design reference only; that tool is specific to this project's workflow and is not part of the runtime. A hash proves integrity, not authorship: a human confirms who produced the output.
- [x] Add clearer revision history and comparisons between attempts: the completed attempts of a step with who produced each one, the feedback it received, its output and its review, and a field-by-field comparison of two attempts in the API, CLI and GUI (see [`docs/API.md`](docs/API.md)).
- [x] Add comments, reviewer notes, and structured feedback that can be passed safely into subsequent attempts: a change request carries comments on a part of the output, with a kind, a text and an optional quote that reaches the next attempt as untrusted data (see [`docs/API.md`](docs/API.md)).
- [ ] Improve audit trails showing what was produced by a model, a deterministic tool, or a human.
- [x] A register of proposals and decisions with their state and validity.

## Collaborative agent teams

**Progress:** `████░░░░░░` 11/26 · 42% <!-- progress -->

A domain-neutral core for coordinating two or more agents, and the humans who supervise them, on shared work. Software development is one application; the same primitives should serve design, finance, research, operations, or any other domain. Domain-specific behavior lives in team presets and examples that users can extend, and agents can help a user design their own team setup. The protocol is the framework's own and runs on its runs, events, and Human Bridge; A2A or Microsoft Agent Framework may carry messages, but they do not define it.

- [ ] Teams: roles, capabilities, members (framework agents, external agents, or humans), and an entrypoint (an agent or a workflow).
  - [x] Team definitions (`team.yaml` with roles, members, assignments, and relationships), bundle and least-privilege validation, human-approved versions with structural diffs and decision-register records, JSON/Mermaid organization charts across Python, HTTP, CLI, and the operator GUI, and runtime role switching per model step (`S6.C1`; see [`docs/TEAMS.md`](docs/TEAMS.md)). Team entrypoints remain open; permission validation for a role-bound step with `agent: null` remains open.
- [ ] Scoped workspaces: each member changes only the resources assigned to it (for example folders, documents, datasets, or records); shared resources need a proposal and an approval.
  - [x] Declare a file scope per task: a claim locks it and is refused on overlap, and a write needs approval for every path of the scope.
- [ ] A team log and member inboxes: an append-only log plus a per-member inbox where reading a message acknowledges it, so members process only unread messages and never poll.
  - [x] Keep an append-only team event log with a per-consumer cursor that moves only on explicit acknowledgement (at-least-once delivery).
- [ ] Structured messages and handoffs (delivery, proposal, question, answer, decision, result) that state the baseline, what changed, what was not verified, and what is requested from whom.
  - [x] Hand a task over as a computed envelope and a bounded result (decisions, contract changes, tests not run, requests, and a patch stored once by hash).
- [ ] Change proposals: members deliver reviewable change sets in an ordered queue, with dependencies and held drafts, and a supervisor applies them rather than their authors.
- [x] Task reservation with declared resources: claiming a task locks the files it declares and rejects overlapping work by another assignee (see [`docs/TASKS.md`](docs/TASKS.md)).
- [x] Task gates: a submitted task is accepted only after an ordered list of checks passes (project commands configured in a local file and run without a shell, and a review by an actor other than the assignee); a failing check stops its branch, and every result is stored per attempt (see [`docs/TASKS.md`](docs/TASKS.md#gates)).
- [x] Task envelopes and results by reference: an agent starts a task from a small computed envelope (objective, dependencies with references to their results, file scope, gate, base commit), delivers a bounded result whose patch is stored once by sha256 and read by ranges, and resumes from its own acknowledged event cursor, through Python, HTTP, and the CLI (see [`docs/TASKS.md`](docs/TASKS.md#envelopes-and-results)).
- [ ] *(proposed)* A dependency-aware integration gate: a change waits until its task is finished and its dependencies are applied and verified.
  - [x] Release a dependent task only when each prerequisite reports a delivery with a patch hash, a passing test on that same patch, or a verified integration, according to the group's release mode.
- [ ] Review and gates: cross-review between members, and stages that close only when shared checks pass and a supervisor approves. Partly delivered: a person can ask another model for a read-only review of a submitted task (ORQ-T71a), the GUI server launches that reviewer on another app and model and records the person's decision (ORQ-T71b), the executor chat asks another app to review the finished task and shows its decision (GUI5-T40), and the executor chat accepts the finished task (GUI5-T41).
  - [x] Accept a submitted task only after an ordered list of checks passes, including a review by an actor other than its assignee, and close a project stage only when its tasks are delivered.
- [ ] Check results with visibility rules: a member's own checks stay private to it, shared checks are visible to the team, and one designated reader summarizes each report.
- [ ] Workspace synchronization after each approved stage, only with each member's confirmation and without losing unfinished work.
- [ ] Operating modes: supervised (a human approves applying, checking, approving, and publishing; members act only when asked) and autonomous (policy-driven gates, budgets, and sandboxing, escalating to a human on failures, shared resources, or external actions).
  - [x] Optional `supervised` and `autonomous` modes (`S7.D1`) on approved teams (`team.yaml` `mode`) and runs (`operating_mode` across Python, HTTP, CLI, and the operator GUI, bound at creation in `operating_mode_set`), pausing supervised role handoffs and write calls while letting autonomous runs run role-permitted ordinary writes (`approval_cause: autonomous`); destructive and external calls and plan approval still wait for a person, and `S7.C1` remains partial (see [`docs/PERMISSIONS.md`](docs/PERMISSIONS.md#run-operating-modes)).
- [ ] Per-member token and cost budgets and minimal-reading rules.
- [ ] A resumable status snapshot (stage, milestones, and next action for each member) and human-readable views of communication, progress, and pending decisions. Partly delivered: segmented work shows read-only progress data (PRY-T16a) and a view with the goal, one piece per task, what runs now, what waits for the person and what is next (PRY-T16b).
- [ ] Team presets as examples: a software development team (resources are files, change sets are patches, checks are test suites, and stages end in a commit), plus examples for other domains such as design reviews or financial reporting.
  - [x] Ship a software development example as a definition bundle (seven roles, one contract per step, two human reviews) that runs in Mock mode.
- [ ] Let users extend presets or create their own (roles, resources, message types, checks, gates, and modes) without changing the core.
- [ ] A guided setup in which agents help a user design their team, scopes, rules, and mode, and adjust them as the work evolves (built on [team design from a prompt](#team-design-from-a-prompt)).

## Planning, delegation, and team orchestration

**Progress:** `█████░░░░░` 10/22 · 45% <!-- progress -->

Turn a high-level objective into an executable plan for a team the user has defined: understand the objective, decompose the work, find the required capabilities, assign specialists, coordinate execution, request revisions, and integrate the final result. Planners and orchestrators act only within the limits the user declares (roles, capabilities, permissions, contracts, budgets, gates, and policies) and escalate to a human when needed; every decision stays traceable. The core stays domain-neutral; industries appear only in presets and examples.

**Implemented in part:** A task plan advances through ordinary runs on the existing engine; manual, deterministic, and model-backed planners can propose it, and saved proposals wait for human approval. T15 can preview policy-constrained assignment from explicit executor descriptors and claim a ready task after revalidation. Its bundled surfaces remain manual/unknown, and nonempty unmapped envelope constraints block assignment. See [planning](docs/PLANNING.md) and [model routing and task assignment](docs/model-routing.md).

- [x] Represent tasks, task groups, and dependencies as data in the core: `blocked` and `ready` are computed from native dependencies, every state change goes through one transition function, and a team event log records each change. Available through Python, HTTP, and the CLI with the same results. Source-aware current-state snapshots support preview, atomic import, durable receipts, and guarded rollback; legacy release dependencies/facts remain distinct from native lifecycle and gates, and API v2 provides a release-aware context with fingerprint/unchanged support. These capabilities do not claim a real migration or bulk snapshot facility (see [`docs/TASKS.md`](docs/TASKS.md) and [`docs/API.md`](docs/API.md)).
- [ ] Represent a plan as data (tasks, subtasks, dependencies, required capabilities, expected outputs and contracts, assignments, parallel groups, review and integration steps) and execute it through the existing workflow engine and backends instead of a second engine.
  - [x] Validate a project plan as strict data (stages, tasks, dependencies, assignees) and create it atomically only if it still matches the confirmed hash; nothing in a plan is executed.
  - [x] Advance a task-group plan through ordinary runs on the existing engine and backends, with task status and dependency blockers; the full S8.A1 schema remains partial.
- [ ] Make planners pluggable: manual, deterministic, LLM-based, a custom plugin, or an external planner.
  - [x] Register and select manual, deterministic, and model-backed planners; trusted code can register another. External integration and automatic planning remain open; S8.B1 is partial.
- [ ] Support manual, semi-automatic, and automatic planning on the same core; semi-automatic plans wait for approval through the existing human-in-the-loop mechanism, where users can edit, reassign, or reject them.
  - [x] Save proposals for human review, edit and reassign them before approval, and approve or reject them through Python, API, CLI, or the Planes GUI. Approval starts ready runs once each bundle with `role:` steps has an approved team, and an approved proposal can be advanced by its id; group and task creation is not atomic, and S13.B1 remains partial.
- [ ] Assign tasks by capabilities, roles, tools, provider or model, permissions, availability, relationships, and budget, starting with deterministic rules and reusing the model router.
  - [x] Preview a policy-constrained assignment from declared executor descriptors (capabilities, roles, permissions, modes, privacy) and claim a ready task only after revalidating the preview.
- [ ] Describe organizations as data (members, teams, and relationships such as reporting, supervision, delegation, review, consultation, and approval), supporting hierarchical, flat, matrix, peer-to-peer, and temporary structures.
  - [x] Describe an office as data: areas as bundles, relations, a default plan and per-area sensitivity (`office.yaml`)
- [ ] Express sequential, parallel, dependent, optional, conditional, and iterative work.
- [ ] Coordinate specialists through delegation, consultation, review, revision, approval, and handoff, and integrate partial results through merging, synthesis, conflict detection, cross-review, and final assembly. Partly delivered: review requests hand an author's result to a reviewer on another app (ORQ-T71a, ORQ-T71b); the executor chat offers that review (GUI5-T40).
- [x] Record task traceability in the team event log: who created, claimed, and changed each task, when, and why, with its status and attempts.
- [ ] Record delegation traceability (who created and assigned each task and why, required capabilities, status, attempts, reviews, and results) without storing private model reasoning.
  - [x] Record each executor attempt (session, routing evidence, pause, result) as team events linked to the task.
- [ ] Allow editing a plan before and during execution (add, remove, split, or merge tasks; change assignees, priorities, reviewers, or dependencies; pause, resume, or cancel).
- [ ] Replan when a task fails, an agent or tool is unavailable, validation or a human rejects an output, or new information appears.
- [ ] Propose temporary teams from a catalog of available agents for the user to approve or modify, once assignment on user-defined teams is stable.
- [ ] Honor plan constraints: call, cost, and time budgets, local-only or offline execution, allowed or prohibited providers, and required approvals.
  - [x] Enforce mode, permission, privacy class, and provider-invocation limits when assigning and routing; unmapped constraints block.

## Team design from a prompt

**Progress:** `█████░░░░░` 5/10 · 50% <!-- progress -->

Describe what you need in one prompt and get a working team: the agents it recommends, their instructions and responsibilities, and an organization chart. If the prompt already defines the team, the generator formalizes it instead of redesigning it. The result is data — a team definition that is validated, reviewed by a human, and versioned like any bundle or preset — never code in the core.

Roles are not tied to models. A **role** holds rules, skills, contracts, capabilities, and permissions. A **member** is whoever executes: a model, a provider's agent, an external agent, or a human. An **assignment** links them. Recommended bindings (for example a designer on one provider, a researcher on another) are only suggestions from the capability catalog. A single model can play several roles and switch between them, loading each role's rules when a step needs that role.

- [x] Define the team definition as data: roles (purpose, rules, skills, contracts, capabilities, permissions), members, assignments, relationships (the organization chart), and working rules, reusing the relationship model of the planning area.
- [ ] Generate a team definition from a prompt with a meta-workflow that runs on the existing engine: (a) from an objective alone, recommending roles with a short rationale; (b) from a team the user already described, formalizing it and asking about gaps instead of redesigning it.
- [ ] Validate generated teams with the same rules as bundles (references, contracts, capabilities, least-privilege permissions) and require human approval before any team is created or changed, reusing the human-in-the-loop.
- [ ] Recommend model or provider bindings per role from the capability catalog and the model router, as editable suggestions; never hard-code vendors in the core, and allow any available member, or a human, to take any role.
- [x] Let one member switch roles at runtime: a model step declares its role, the runtime loads that role's rules and skills, keeps each step's role instructions separate, and records the role and member in the trace (`S6.C1`; see [`docs/TEAMS.md`](docs/TEAMS.md#roles-in-workflow-steps)). Permission validation for a role-bound step with `agent: null` remains open.
- [x] Render the organization chart from the relationships (for example as a Mermaid diagram) in docs and, later, in the UI (stage 2).
- [x] Expose the organization chart as a model through the application services (Python, HTTP, and CLI): each position shows its role, who holds it (agent, human, or model), who it reports to, and its status, validated for cycles and roots.
- [ ] Show that model in the UI as an accessible organization chart with position cards, without extra dependencies.
  - [x] Position cards per member in the «Oficinas» view, with state and who does the work
- [ ] Regenerate a team as a reviewable diff against the current definition, and save accepted teams as presets.

## Preset sharing and community catalog

**Progress:** `███░░░░░░░` 3/10 · 30% <!-- progress -->

Presets (teams, workflows, agents, prompts, contracts, and checks) should be easy to share, so that one user's setup for design reviews, financial reporting, or software development can be downloaded and used by others. This builds on the existing definition bundles and stays domain-neutral.

- [ ] Package presets in a portable, versioned format with a manifest: name, version, author, license, description, compatible framework versions, and required capabilities, providers, and permissions.
  - [x] Export an office or one area as a `.zip` with a manifest (`maf.office-export/1`)
- [ ] Publish and install presets from a file, a Git repository, or a community catalog with a single command, including updates and removal.
  - [x] Install, reimport and remove an office from a `.zip` or a folder, through Python, API, CLI and the GUI
- [ ] Validate an installed preset before its first use: structure, references, compatibility with the installed framework, and declared permissions.
  - [x] Validate a definition bundle's structure, references, contracts, and sample outputs before it runs. An external bundle is also scanned before its code loads (SkillSpector when installed, with a click for the OSV.dev query; loading a bundle marked «No instalar» or «Sin analizar» requires checking «Asumo los riesgos», enforced by the server; see [`docs/security/bundle-scan.md`](docs/security/bundle-scan.md)).
- [ ] Treat presets that include executable code (such as contract models or tools) as untrusted until the user approves them: show what will run, verify checksums or signatures, prefer data-only presets, and allow sandboxing. Partly done: a bundle's code is shown and checked by a scan before it loads; «No instalar» remains a recommendation even with partial coverage, and a person acknowledges the risks before approving a load. Sandboxing and private overlays remain open.
- [ ] Customize a shared preset with a private overlay instead of copying it (defaults < public preset < private overlay < runtime overrides), so updates to the shared preset can still be applied.
- [ ] Offer a searchable catalog with descriptions, examples, domains, and compatibility information, and keep private presets out of it unless the user publishes them.
- [ ] *(proposed)* A library of objectives or requests to start runs from, if it proves useful.

## Reference tool stacks for team presets

**Progress:** `░░░░░░░░░░` 0/5 · 0% <!-- progress -->

Research which well-known open-source tools make good examples for the most common teams, so presets show realistic setups. The tools are examples inside presets and adapters, never dependencies of the core. Candidates to evaluate, not decisions: a web design team with Tailwind CSS and Vite; a software development team with Git, pytest, and Ruff; a data and research team with Jupyter, pandas, and DuckDB; a documentation team with Pandoc and MkDocs; a design and media team with Inkscape, GIMP, and Blender.

- [ ] Choose the top five team types by expected use, with a short justification for each.
- [ ] Define the evaluation criteria: license compatible with Apache-2.0 use, maturity and maintenance, community size, a stable integration path (CLI, API, SDK, or MCP), Windows/Linux/macOS support, and offline use.
- [ ] For each team type, list three to five reference tools with the role they serve and how an agent would use them.
- [ ] Publish the result as a reference page and link it from the matching team presets.
- [ ] Review the list periodically and record changes in the changelog.

## Frontend / UI

**Progress:** `████░░░░░░` 11/26 · 42% <!-- progress -->

`F00` shipped without a graphical interface. The local operator GUI is now available as a local interface, not the final
product. The Stage 0 run-console prototype has been removed. See
[docs/GUI.md](docs/GUI.md).

- [x] Stage 0, right after the application services and HTTP parity: start a run from an available workflow (mock by default), follow its status and events, handle the pending human action (approve, request changes, regenerate, reject, cancel, or paste an external model's response and see validation errors), and inspect artifacts. Its review and confirmation step for externally produced output can follow the same human-confirmation pattern as the external-delivery importer (`tools/seguimiento/`).
- [x] Local operator GUI served by the API at `/gui/`: read-only session browsing for configured Claude, Codex, Copilot, Antigravity, and framework sources; framework-run creation, human actions and per-call tool approval; live session follow; confirmation-gated open-in-app actions; three-zone layout with subagent, changes, token and source panels; guided workflow chat with routing preview; agent tree; usage view (Copilot's monthly quota comes from its local cache, with a strict allow-list of fields); and project work map. It uses a local bearer token and stays on loopback. It replaces the Stage 0 prototype, which has been removed. This is a partial delivery of S14, not completion of UI stages 1–3.
- [x] The operator GUI at phone width on the same PC: reference widths of 360, 390 and 768 px with two shared breakpoints, «Ejecuciones» as a list and a run one after the other with a fixed bar for the pending action, and a «Pendientes» button with a count and an optional browser notification. The server still listens only on 127.0.0.1, so a phone on the network cannot open it.
- [x] The chat follows the run in the operator GUI: after launching, «Nueva sesión» shows the run as a thread of messages and stops, each stop a card with approve, request changes and reject behind a confirmation; a review shows its output as readable fields, a `file.write` approval shows its content and diff without writing anything, and proposed team versions and plans open as cards of the same chat. The thread is read by polling and the cards are plain text.
- [x] «Nueva sesión» asks for the mode in the operator GUI: «Orquestador» keeps the guided flow, and «Sesión única» runs one task with a model of the general bundle's catalog or launches it with a connected executor. A picker lists the connected models and executors from a cached status that spends no model, with the check time, quota and the step each one is missing, «Sin comprobar» for a Gemini key not yet used and «Límite alcanzado · vuelve a las HH:MM» (or «sin hora conocida») for a tool at its limit; sending an executor launch approves it (GUI5-T38), and a confirmation card with its executor, model, effort, quota and agy's notice appears only for a folder the task can edit, a quota window at 90 % or more, or an app warning. Gemini is offered, and Copilot when its local quota cache of the month is valid; enabling an executor stays the person's step.
- [ ] Stage 1: agent and workflow configuration, once agent, tool, and capability contracts are stable.
  - [x] Choose a workflow and its declared inputs, and set routing preferences with a no-dispatch preview, when creating a run in the operator GUI.
- [x] Stage 2: teams, plans, and tasks, to inspect and approve generated plans and follow task execution.
- [ ] Stage 3: tools and interoperability, including pending permissions, channels, MCP, and artifacts.
- [ ] Stage 4: a more complete experience, including live topology over domain events (see [Advanced operator interface](#advanced-operator-interface)).
- [ ] Define the frontend architecture and stable API boundary.
- [ ] Evaluate AG-UI as the event transport between the framework's domain events and a future UI.
- [ ] Dashboard for projects, workflows, active runs, queued work, and system health. Partly delivered: the progress of a project's or task group's segmented work shows what runs now, what waits and what is next (PRY-T16b).
- [ ] Visual workflow execution and status timeline.
  - [x] Show a run's steps, counters, and history, and a work map of tasks and sessions, in the operator GUI.
- [ ] Project, workflow, provider, model, and routing configuration.
- [ ] Brand-profile and asset management.
- [ ] Artifact previews and revision comparisons.
- [ ] Usage, latency, cost, routing, and error visualization.
- [ ] Local-model availability and hardware status views.
- [ ] Administrative views for workers, migrations, diagnostics, and recovery.
- [x] Give run events a monotonic sequence number so clients detect gaps, duplicates, and out-of-order delivery, and resynchronize from a run snapshot instead of guessing state.
- [x] Treat model output, artifacts, and raw payloads as untrusted in the stage 0 UI: render them as text and serve the UI with a restrictive Content Security Policy.
- [ ] Sanitize any future rich rendering (Markdown or HTML) with a strict allowlist sanitizer, in every UI.
- [x] In the stage 0 UI, status and alerts never depend on color alone (text, icon, or shape as well), with WCAG 2.2 AA contrast as the baseline.
- [ ] Keep the same accessibility baseline in every later UI stage.

## Advanced operator interface

**Progress:** `░░░░░░░░░░` 0/15 · 0% <!-- progress -->

A later evolution of the operator UI for large or long-running teams: many agents, tools, and nested tasks running at once, followed live without freezing the browser. It stays a client of the public API and of standard event streams, with no inference, prompts, provider calls, or orchestration in the browser, and it keeps only the current session's state in memory.

It depends on OpenTelemetry events, MCP tool access, and planning with concurrent agents, and is built after them (see the development order). The technologies named below are candidates to evaluate in an architecture decision, not commitments.

- [ ] Record an architecture decision for the advanced UI: rendering stack, build toolchain, and state management, after removal of the Stage 0 prototype.
- [ ] Measurable performance targets before building: events per second ingested, frames per second while panning and zooming, main-thread load, and memory over multi-day runs.
- [ ] Ingest events in a background worker (Web Workers over WebSocket or SSE) so the main thread only renders. Zero-copy transfer (`SharedArrayBuffer`) is optional, because it requires cross-origin isolation headers.
- [ ] Client-side state machines (for example XState) for agents, tools, and teams that mirror the lifecycle published by the core and reject impossible transitions. The core stays the source of truth: the UI resynchronizes from a snapshot and never decides transitions itself.
- [ ] Tolerate out-of-order and late events, such as a completion arriving before the last streamed tokens, with buffering by sequence number.
- [ ] Macro view: a force-directed graph of agents and clusters rendered with WebGL or Canvas (optionally in `OffscreenCanvas`).
- [ ] Meso view: the run's task graph over time (a DAG library such as React Flow), reached by zooming in.
- [ ] Semantic zoom: a smooth transition from the macro view to structured, interactive nodes.
- [ ] A detail panel per agent or step with progressive disclosure: summary, trace (reasoning only where the provider exposes it and logging policies allow it), metrics, and raw payload.
- [ ] Lightweight live indicators (sparklines) instead of spinners.
- [ ] Virtualize long logs, timelines, and graphs so runs lasting days do not exhaust browser memory.
- [ ] Map OpenTelemetry GenAI traces (parent-child spans, tokens, cost, latency) into the views with provider-neutral schemas; no view assumes a specific provider.
- [ ] Show MCP tool access: which agent used which tool, with what permission and result.
- [ ] Render pending human actions from a standard payload that tells the UI which fields and actions to offer (approve, reject, request changes with feedback, or replace the output).
- [ ] An accessible, mostly achromatic design system with design tokens, evaluated with APCA in addition to the WCAG 2.2 AA baseline, with muted red and amber reserved for alerts.

## Memory, context, and project knowledge

**Progress:** `████░░░░░░` 3/8 · 38% <!-- progress -->

- [x] Add explicit project-scoped memory/context that does not depend on hidden model memory.
- [ ] Support reusable knowledge packs and structured project context.
- [ ] Add retrieval and summarization strategies for large project histories.
  - [x] *(CMP)* Estimate context against evidenced model windows, warn before overflow, and compact eligible workflow and task history with validated summaries while retaining originals.
- [ ] Define retention, privacy, provenance, and invalidation rules for stored context.
- [ ] Allow workflows to request only the context they need instead of loading all available history (context propagation policies such as none, selected, summary, artifacts, and full).
- [x] *(proposed)* Per-task context packages with a fingerprint for invalidation that carry only what changed since the last package.
- [ ] *(proposed)* Embedding cache: store embeddings by content hash, model, and version so unchanged content is not embedded again; delivered together with the retrieval over project files.

## Tools, interoperability, and external applications

**Progress:** `███░░░░░░░` 4/13 · 31% <!-- progress -->

**Implemented in part:** versioned tool contracts, a tool registry, namespaced capabilities with configuration-based tool selection, built-in file tools for one declared folder without Git, a local stdio MCP server, and an MCP client that registers operator-configured servers' tools exist (see S5 and S9 in [the stage roadmap](docs/ROADMAP_STAGES.md)). Model-provider adapters do not map their own tool calls yet, agents are not selected by capability, the MCP server does not answer human steps, and the MCP client is not configurable outside Python, so those items stay open.

The core works with generic concepts (tool, capability, provider, channel, permission, external application, request, result, and artifact); anything specific to a model, protocol, or application lives in adapters, plugins, bridges, or providers.

- [x] Define generic tool contracts (tool request, result, error, and permission request) separate from model-provider adapters; adapters translate into them.
- [x] Classify tool actions by impact (read, write, destructive, and external side effect) and route approvals through the existing human-in-the-loop mechanism.
- [ ] Select tools and agents by namespaced capabilities (for example `file.read`, `image.edit`, or `planning.decompose`), starting with deterministic, configuration-based selection.
- [x] Allow agents to call approved deterministic tools and external services through controlled contracts.
- [ ] Expose the framework as an MCP server through the same application services as the API (list agents and workflows, create and inspect runs, handle pending human steps, and read artifacts) without exposing internals.
- [ ] Connect MCP tools as a client, through Microsoft Agent Framework's MCP support or the official MCP SDK, behind the framework's tool abstraction; do not implement a custom MCP protocol.
- [ ] Add a shared-folder channel: structured requests, responses, and artifacts exchanged through files, with correlation to runs and steps, atomic writes, timeouts, duplicate handling, permissions, and an audit trail, for applications that cannot or should not be automated otherwise. Its request/response envelope can follow the external-delivery importer's pattern (`tools/seguimiento/importar-paquete-nube.ps1`): a structured manifest, integrity hashes, file and path limits, deduplication, and an auditable receipt.
- [ ] Add an assisted desktop bridge that prepares the prompt, uses the clipboard, opens or activates an application, and imports the response, with the user in control. Superseded by executors launched from the GUI and by app recipes (EXA-T21); the guided human step copies the prompt.
- [ ] Add an application gateway and launcher that keep launching or opening an application separate from controlling it, each with its own permission.
- [ ] Build integrations with external applications (design, CAD/BIM, 3D, media, office, and development tools) as independent adapters or plugins, preferring official APIs or SDKs, then MCP, CLI or IPC, official plugin systems, shared files, and UI automation last.
- [ ] Consume and expose remote agents through A2A, behind an adapter, when a concrete need appears.
- [ ] Support project-specific integrations without coupling them to the core framework.
- [x] Record tool calls and outputs in the same traceability model used for agents and human steps.

## Observability, quality, and evaluation

**Progress:** `█████░░░░░` 4/8 · 50% <!-- progress -->

- [x] Record provider-reported token usage per run, agent, step, and attempt, including elapsed duration and failed attempts.
- [ ] Add retry counts, routing-decision telemetry, and token estimates.
- [ ] Emit OpenTelemetry traces and metrics (GenAI semantic conventions) alongside the framework's own domain events.
- [x] Add structured evaluation datasets for agents, prompts, and workflows.
- [ ] Compare local and cloud model performance on the same contracts and tasks.
- [x] Track regressions when prompts, models, workflows, or providers change: every evaluation run is saved with its fingerprint, a set can have a baseline, and a comparison reports regressed, improved, changed and unchanged cases and what changed (prompt or agent, workflow, models, or the set itself); `multiagent eval compare` exits 3 on a regression so CI can stop on it, and the GUI's read-only «Evaluación» view shows the sets, their runs and the latest run against the baseline (see [`docs/EVALUATION.md`](docs/EVALUATION.md)).
- [ ] Add richer diagnostics for model availability, context limits, GPU resources, and dependency health.
- [x] Provide exportable run reports for debugging and audit purposes.

## Security and privacy

**Progress:** `█████░░░░░` 5/10 · 50% <!-- progress -->

- [x] Continue enforcing the separation between public source code and private runtime data.
- [ ] Improve secret-management options beyond local `.env` files.
- [ ] Add configurable policies for sensitive workloads and local-only execution.
  - [x] Keep sensitive runs off cloud candidates unless a profile and an explicit, verified grant allow the data class (opt-in profiles).
- [x] Guardrail on outgoing content: before every call to a cloud provider, a deterministic check finds secrets and personal data in the prompt and applies the step's policy (allow, redact, block, or escalate to a human), with events. The egress policy is opt-in. A separate secret gate is always on: a likely private key, secret key, bearer token or long token in text bound for a non-local model or an executor waits until a person approves that exact text with one click in the GUI, and no other channel can approve it. Both build on the existing chain of checks that runs before each model call.
- [ ] Review uploaded assets, external tool inputs, and generated artifacts for safe handling boundaries.
  - [x] Quote untrusted content as data, detect instruction-like and hidden text, quarantine or hold it for review, and never let it authorize an effect.
- [ ] Add dependency, secret, and static-analysis checks to CI where appropriate.
- [ ] Define responsible defaults for logging and telemetry so confidential content is not exposed unintentionally.
  - [x] Keep usage telemetry local, keep prompt text and secrets out of executor command records and error payloads.

## Developer experience and distribution

**Progress:** `░░░░░░░░░░` 0/9 · 0% <!-- progress -->

- [ ] Make clean installation reproducible on supported environments.
- [ ] Improve cross-platform support beyond the current Windows-first helper scripts.
- [ ] Evaluate containerized deployment for the backend and supporting services.
- [ ] Provide clearer examples and starter workflows for contributors.
- [ ] Document concept equivalences for developers coming from Microsoft Agent Framework.
- [ ] Publish a stable public API reference and developer documentation.
- [ ] Improve migration tooling for databases, configuration, prompts, and workflows.
- [ ] Establish contribution conventions for agents, adapters, workflows, skills, and tests.
- [ ] Prepare package/release automation when the project reaches an appropriate level of stability.

## Open source, licensing, and sustainability

**Progress:** `████░░░░░░` 2/5 · 40% <!-- progress -->

- [x] Keep the core open source under Apache-2.0, with no additional restrictions on commercial use.
- [x] Ship no hidden telemetry, call-home, or installation identifiers; public reuse is observed only through transparent means such as forks, dependents, and code search.
- [ ] Add SPDX license headers progressively, starting with new files.
- [ ] Review the license and governance model (Apache-2.0, MPL-2.0, AGPL-3.0, or dual licensing), together with contribution terms (inbound = outbound, DCO, or CLA) before any relicensing.
- [ ] Open GitHub Sponsors or other community funding once there is a stable quickstart, documentation, external users, and recurring use.
- Principle, met today: keep optional services (managed hosting, cloud execution, observability, collaboration, enterprise tooling, support, and custom integrations) outside the core, so the core stays complete and usable on its own.

## Long-term architecture

A future `M2` generation is reserved for changes that are intentionally incompatible with `M1`, such as a major redesign of the runtime, public contracts, persistence model, distributed execution architecture, or backend/frontend boundary. A new generation should be created only when compatibility cannot reasonably be preserved through normal `B` and `F` revisions.

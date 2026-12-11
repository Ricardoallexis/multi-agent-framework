# SCOPE · Single Source of Scope and Current Goal
Version 1.4 · 2026-12-08 · edited only by the user; 1.4 was written by Claude at the user's request · Limit: 120 lines
Read at the start together with REGLAS.md. It overrides ROADMAP.md, PROPUESTAS.md, ETAPA.md and ideas.

## 0. Where the work happens
- Canonical folder and branch: the integration copy `multi-agent-framework-pair` (`main` / unified integration).
- Last release: `M1-B03-F01` · package `1.0.0` (2026-11-18), after `M1-B03-F01-rc1` (2026-11-17).
- Next: 1.1 (`M1-B04-F02` · `1.1.0`), not cut until the user finishes testing: there is no tag or GitHub release. Changes keep going to `main` under `[Unreleased]`. After that, the "Offices" release (`M1-B05-F03` · `1.2.0`).

## 1. Product in three lines (Minimal PRD)
- Problem: orchestrate local and cloud multi-agent workflows with contract validation, checkpoints and auditable human intervention, using whatever agents each person has (the framework "joins" them) and organized, if wanted, as offices: a company with its orchestrator and its areas.
- Target user: anyone without advanced technical knowledge who imports the team they need, for any trade. Advanced things (YAML, CLI, API, model paths, executors) stay in an advanced mode behind a switch. User, 2026-11-21 (translated): the base should be the philosophy and simplicity of iOS, but with an "advanced" mode as versatile as Linux.
- Principle: simple by default, versatile when asked. Nothing in simple mode requires editing a file or opening a console. The CLI stays as the door to advanced mode, and executors keep running through their official CLIs. Without `office.yaml`, the framework works as in 1.x.
- First client: a private pilot. Its data lives outside this repository; tests and CI use a public, invented example office, and the core only receives fixes that serve anyone.
- The target user of 1.0 was the developer or technical operator who runs workflows from the CLI, API or local GUI.
- Success metrics of 1.0 (binary), all three met in the 2026-11-18 release:
  1. Clean checkout -> SQLite migration without errors and first run on Mock in <= 2 min.
  2. A real 3-step flow (`social-post`) with Ollama (`qwen3:8b`) reaches `waiting_human` and `completed` without overflowing tokens.
  3. At least 1 real step of `workflow_engine.py` invokes a registered tool through `ToolInvoker` end to end and approves `tool_approval`.

## 2. MVP 1.0 (delivered 2026-11-18)
| # | Capability | Acceptance (Pass/Fail) | Status |
| - | ---------- | ---------------------- | ------ |
| 1 | Clean start on `main` | `db.migrate()` on a clean database passes without error | Met in 1.0 |
| 2 | Real 3-step flow on Ollama | A 3-step flow with `qwen3:8b` reaches `completed` | Met in 1.0 |
| 3 | Real tool wiring | A workflow step invokes a tool and goes through `tool_approval` | Met in 1.0 |
| 4 | Local UI unification | Run and approve Case #1 from the GUI without errors | Met in 1.0 |
| 5 | Docs cleanup and sync | Clean scan and docs up to date | Met in 1.0 |
- This is the 1.0 surface. A change that breaks it needs the user's authorization.

### Changes accepted on the 1.0 surface
- **Secret gate (Sprint 5, accepted 2026-11-20).** A possible secret (private key, secret key, `bearer` token or long token) in text going to a non-local model or to an executor is always stopped, regardless of `EGRESS_DEFAULT` or the step's policy, and is released only by a user click in the GUI ("Approvals"). The CLI, the API and MCP cannot approve it. This changes the 1.0 surface, where the outbound review (S5.E1, S17.3) was opt-in: the personal-data review stays opt-in; the secrets review is always on. Local models (Ollama) are out of scope. The remaining risk (a program of the same Windows user can imitate the click) is written in `docs/security/secret-gate.md`; a real boundary would be Windows Hello through WebAuthn, for another sprint. The first real "Approve" is given by the user.
- **Activating an executor from the GUI (accepted 2026-11-21, built in Sprint 7).** User (translated): for executors, change it to a yes, but set some rule to keep it safe. Before, an executor was switched on by editing `catalog/models.yaml` and the GUI never did it (`docs/EXECUTORS.md`). The change is an "Activate" button in "Apps & agents", with these rules:
  - only the person presses it, in the GUI; the CLI, the API, MCP and agents cannot;
  - executors are activated one at a time;
  - before activating, a fixed note shows: the application, the account, that it spends the person's subscription and quota, that the agent reads and writes in the work folder, the provider's terms and, for agy, that AI credits are never used. Afterwards it is not asked on every use;
  - the setting is stored on the PC, outside the repository and git, and the repository catalog stays with everything off;
  - it is asked again only on a substantive change: another path or major version of the CLI, another account, or a provider that changes where it stores data. Meanwhile the executor stays paused;
  - each executor has "Deactivate", and there is a "Turn all off" that stops whatever is running;
  - "limit reached" does not change (it warns and asks, never switches agent by itself), nor do the data classes, the secret gate, or that the framework installs nothing in the background and types no credentials;
  - every activation is recorded;
  - no agent presses "Activate": tests use fake CLIs and CI never activates a real one.

## 3. Still frozen
- Stages about the channel itself or sub-agent telemetry (`ORQ`, `RUT`, `FLU`, `USO`, `CNT`, `MIG`), except what the current goal authorizes.
- CAP Wave 3 (embeddings, memory, RAG), image/video generation, A2A, external adapters and new checkboxes in `ROADMAP.md`. A recipe for an app's command line, authorized for Sprint 24, is not a new external adapter: it is reviewed data that the one generic CLI adapter follows.
- New PowerShell scripts, except those a task of the current goal requires.

## 4. Current goal
Run a private pilot's real work through the framework from the GUI: read-only review, writing in a registered project folder, and a review by another model chained to it, without the maintainer's own launch scripts. Each criterion passes or fails; new work must unblock one of them or fix something a person notices while using the app.
- Delivered since Sprint 6: the "Offices" release was built in Sprints 7 and 8 and tested with real use on 2026-11-24, not yet cut. Sprints 9 to 24 added, among other things, ACP, executors with "Activate", the chat GUI, project folders, the desktop window, the project page of a folder and recipes for app command lines. 1 of 5 destination criteria met (D1, a read-only task launched from the GUI). For the detail, see `CHANGELOG.md`.
- Earlier sprints, closed and published: Sprints 2 to 5 (2026-11-18 to 2026-11-20).

## 5. Global Definition of Done and Cut Rule
- Marking `integrated` is forbidden if the code is only called from `tests/` or says `NOT wired`. It must be reachable from `cli.py`, `api.py` or `workflow_engine.py`.
- At most 1 review round and 2 delegations per task. Non-blocking findings go straight to the Icebox (§6); opening new cards derived from reviews is forbidden.

## 6. Icebox (frozen until the user takes it out)
Holds all the proposals in `PROPUESTAS.md`, `ideas\prompts.json`, `CAP Wave 3` and non-critical improvements.

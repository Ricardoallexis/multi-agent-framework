# Executor applications

The framework can run tasks through the Claude, Codex, and Copilot command-line adapters, and through the Antigravity
CLI (agy) under supervision (see [Antigravity (agy), supervised](#antigravity-agy-supervised)). These adapters share the
executor service and process runner, but each adapter builds its own command and reads that app's structured output.
They are declared **disabled by default**. A person turns one on with **Activar** in the GUI
(see [Choosing and launching from the GUI](#choosing-and-launching-from-the-gui)), or by hand in the advanced mode
(see [Turning an executor on by hand](#turning-an-executor-on-by-hand)). The catalog keeps every executor off.

## Configuration and launch

`ExecutorServices.run_task` accepts an explicit model and effort, or can take them from the selected assignment
profile's routing decision. Explicit caller values take precedence. A profile value is sent only when the executor's
catalog evidence declares support for it. Unknown support does not become an assertion of support: a value the
catalog says nothing about is not sent from a profile. A value explicitly supplied by a caller remains visible in the
attempt record, while an adapter may report that it did not use that value.

**Effort levels.** Claude Code takes `--effort` with `low`, `medium`, `high`, `xhigh` or `max` (each one answered a short
real run with Claude Code 2.1.346); a model without the level takes the closest one below by itself. An older Claude Code
that does not know `--effort` refuses the run: update it. Codex takes `-c model_reasoning_effort=<level>` and Copilot
`--effort`. In Antigravity the level is part of the model name.

**Models of the apps.** The menus show the models that the installed Codex, Copilot and Antigravity list themselves:
`model/list` of `codex app-server`, `models.list` of the headless Copilot protocol, and `agy models`. No model is
called and no quota is spent. Each app is asked only with the permission to search for apps, installed and signed in,
and never in mock mode. The last good list of each app is saved in `app-models.json` of the local folder: model names,
effort levels, the version of the app and times. A reading that fails, comes empty or cannot be understood leaves the
list before it. Until the first reading, the menus show what the catalog declares. A model that an app lists and the
catalog does not is launched as one named by the person. The table is `READERS` in
`multiagent/services/app_models.py`; a new app is one more row.

**Copilot needs a model.** A Copilot CLI launch or resume without a model is refused with `model_required` before any
command line or prompt file is built, so Copilot never falls back to its own default model (which can be a Claude
model). A resume uses the model recorded for the session, and is refused when none is recorded. A Claude model runs
through Copilot only when a person picks it, at launch or on a resume of that session; every automatic choice still
refuses it with `claude_model_rejected`. A model that is not a plain id is `invalid_model`, and the privacy check
still runs. Pass `model`, or let the assignment profile's routing decision supply one. The framework sets no spending
cap on a Copilot run (`--max-ai-credits` is not used).

Every Copilot CLI launch and resume passes `--deny-tool=shell --disable-builtin-mcps --disable-mcp-server computer-use
--disable-mcp-server github-mcp-server` after the permission flags. The shell denial prevents even automatically
approved read-only console commands. The explicit server names cover bundled servers that the built-in switch does not
disable, so the executor does not load these MCP servers.

Every Claude Code launch and resume passes `--restricted --strict-mcp-config` and a closed `--tools` list: `Read`, `Grep`
and `Glob` for read permission, plus `Edit` and `Write` for write permission. The file tools stay inside the work folder,
and the person's settings, hooks and connectors are left out; `--safe-mode` is not used so it does not drop the `CLAUDE.md`
of the work folder. Read runs use `--permission-mode dontAsk` and not plan mode, which runs Haiku as Sonnet. A default
model or a proxy written in Claude's own settings files is ignored with the personal settings. A run that tried to open
something outside the folder fails with the note `failure: outside_folder`, without the path. `--restricted` needs
Claude Code 2.1.248 or later: an older one refuses the run, which ends with `failure: app_outdated`.

Jobs do not use the personal connectors, add-ons or saved rules of the installed app. Codex runs with
`--ignore-user-config`, `--ignore-rules` and `-c features.apps=false` (the connectors of the signed-in ChatGPT account
do not come from the config file); on Windows it also turns on its own unelevated sandbox (`-c windows.sandbox=unelevated`),
because without the personal config its console is otherwise blocked. Copilot is offered only the tools of the
permission (`--available-tools`, as separate arguments: its npm `.cmd` refuses a comma list), no temporary folder
(`--disallow-temp-dir`), and an empty `COPILOT_ALLOW_ALL`. Antigravity gets per-run deny rules in `--settings`:
`mcp(*)` always and `command(*)` when reading. Each bundled adapter declares this in its `isolation` attribute; CLI
recipes declare nothing. Copilot may still start a personal connector internally, but its tools never reach the model.
An app too old for one of these options ends with `failure: app_outdated`.

The service uses read permission by default. A task with a file scope may receive write permission inside its task
work folder. The folder comes from the task/executor configuration or the framework's task work-folder root; invalid
folders are refused. Setting a registered folder back to read only applies to new attempts. An attempt that
already started with write permission can keep editing until it finishes or the person stops it; the change answers
with `running_jobs`, the running tasks created to edit that folder (`null` when they cannot be read), and stops none.
The adapters use a fixed prompt template and pass the canonical task envelope through stdin or a framework-created
prompt file.

The process runner uses an argument list with `shell=False`, resolves a program from absolute `PATH` entries, removes
Claude/Anthropic variables from the child environment, sets `NoDefaultCurrentDirectoryInExePath=1`, and enforces a
timeout and bounded output capture. Free-form prompt text is kept out of arguments and command records. A timeout or
explicit cancellation stops the process tree.

`CliTransport` is a common session interface around these headless adapters. It accepts a validated
`ExecutorLaunchRequest` with a task envelope; its `prompt` must match the adapter's rendering of that envelope.
The first attempt calls `launch`, and another attempt calls `resume` only with the session id returned by the
framework launch. Antigravity still refuses resume. The wrapper returns the adapter's original run result,
including its command record, usage, limit and failure details. It emits bounded usage and end-of-turn status
after the adapter finishes. The current CLI adapters do not provide live events or interactive permission
requests; permissions remain fixed before launch. This interface does not change the CLI commands or offer
free-form chat.

## Choosing and launching from the GUI

«Nueva sesión» in the [operator GUI](GUI.md#views) shows which executors are connected and can launch one, always
one launch at a time.

- **Connected.** The picker reads the connection status (`multiagent connections`, `GET /api/v1/connections`,
  `GET /gui/api/connections`), which calls no model. For each executor it gives whether the app is installed, its
  version, its session, the enabled state, the quota the usage plans report, and the one step that is missing:
  `install`, `session` or `enable`. An executor is selectable only when it is enabled and has no reason. The status is
  cached and checked one row at a time.
- **Copilot is selectable by its cache.** Its session cannot be checked by calling a model. When its local quota cache
  of the current month is valid, the row is `verification: verified`, the session is signed in and the executor is
  eligible; otherwise the row keeps `session_unverifiable`. A balance of zero or less is «límite alcanzado», even when
  paid overage is allowed. Only an allow-list of quota fields is read from the cache and nothing else is read or stored
  (see [Limits in the GUI](GUI.md#limits-sin-comprobar-and-copilots-cache)). agy has no session check other than its
  `/usage` quota reading.
- **Confirmation.** Before sending, the GUI's «Where» line shows the executor, model, effort, quota and folder; for
  agy, its notice. Sending the task (↑ or Enter) is the person's confirmation and sends
  `POST /gui/api/executors/launch` with `confirmed: true`. The GUI route first answers 409 with a hidden,
  one-use approval for that exact launch. The browser asks its session challenge, records the person's decision,
  and retries the same POST with `approval_id`. That approval works once, and only during the 120 seconds after the
  decision: if the retry never arrives (a closed tab, a lost network), a later one answers `409`
  `user_click_required` with the cause `invalid_or_expired_code`, starts and creates nothing, closes that approval,
  and the person sends again. The running GUI measures those seconds with a clock that cannot be set back, so a
  correction of the computer's clock neither lengthens the approval nor stops the launches; after a restart only the
  stored time is left, and a decision ahead of the clock is refused. This holds for every launch click: a send, a
  continuation, a review, its chain, and going on after a quota warning. A manual continuation needs its own click. A
  confirm card with
  **Aprobar y lanzar** comes first only
  when the task can edit the folder, a quota window is at 90 % or more, or the app has a quota warning. Without
  `confirmed: true` the route answers `409 confirmation_required`.
  The route creates a task and calls `ExecutorServices.run_task`, so the checks above
  apply: `executor_disabled`, `model_required` for Copilot, and for agy the switches, quota floors and single running
  launch below. An app that is off, paused or not activated, or a model its catalog refuses, is refused before the
  click and before any task; a refusal inside the start cancels the task the route created. `GET /gui/api/executors/launch/{task_id}` follows the
  task.

### Review by another app

A person can ask another app, or the same app with another model, to review the result of a launch of the single
session. `POST /gui/api/executors/launch/{task_id}/review` (GUI token, `confirmed: true`) asks for the
person's browser-session click before making a reviewer or chain plan. What would be refused after the click (the
author's state, no result, another open chain, a server that does not coordinate chains) is refused before it, so no
click is asked or spent for it, and it is checked again after. A chain's click is bound to what its plan freezes (the
folder, its path and permission, the Continuity and the two agy quota settings), and the plan keeps those values. A
review without analysis is refused while a chain of that task is open, unless its reviewer already started: that one is
returned (SEC-T14). One confirmation covers the review,
its analysis, and all planned internal rounds; those steps use the launch consent already recorded for the chain.
After a restart, the chain stays stopped and continuing manually requires a new send click. A GUI token, CLI,
API v1, or MCP request does not substitute for this click on the GUI launch routes. The route makes the reviewer
task with
`review_requests.request_review` (ORQ-T71a) and launches it with `ExecutorServices.run_task`, so every check above
applies: the executor must be on, Copilot needs a model, a quota warning needs `accept_quota_warning`, and a CLI recipe
(`recipe_*`) is launched from the GUI only. The reviewer is read only (`file_scope=[]`), so no editable folder is
asked for. The same app with the same model that ran the author is refused (422 `same_model_review`) and nothing is
created. An app that is off, not activated or paused is refused before the reviewer exists, so nothing is created and it
can be asked again; a refusal inside the start (quota, a busy agy) cancels only that reviewer, and asking again creates a new one for
the same attempt (`…-review-1-2`). The one exception is the reviewer of a chain that agy refuses under 10%, which waits
for the person instead (ORQ-T73b, below). The author stays `submitted`. A second request for the same
attempt launches nothing: it answers the reviewer's status. The person then decides with
`POST /gui/api/executors/launch/{task_id}/review/decision`: `accept` accepts the reviewer and the author, and
`request_changes` accepts the reviewer and sends the author back with the reviewer's result as feedback for its next
attempt. Both are the person's click with the token, as `user:operator`; no agent or system actor launches or decides.

### Going on with another app in a linked chat

A finished launch of the single session can continue with another app, or with another model of the same app (see
[Switching app or model](GUI.md#views)). This is not the hand-off of a task (`handoff_task`), which
«Decisiones» and the automatic continuity use:

| | Linked chat | Hand-off (`handoff_task`) |
| --- | --- | --- |
| Who starts it | A person, with the button of the card | A person's decision, or the policy when it allows automatic hand-offs |
| When | The app is not working and no review of its result is open; also when it waits for its quota | Only while a usage limit holds the task |
| The task | A new task with its own launch, folder permission and click; the old one keeps its state and its result (a quota wait ends only if the person says so) | The same task, claimed by the other app for its next attempt |
| What the new app receives | The person's message and the context they saw: a summary, the visible conversation or nothing | The task and its checkpoint: the saved patch and its summary |
| How many times | As many as the person wants | Up to the hand-off limit of the policy |

- **The internal session never passes.** In both cases the other app starts a session of its own. The transcript of the
  first one (the files it read, its commands and their output) is not read, copied or resumed. In a linked chat this is
  also true when only the model changes.
- **Privacy is checked against the old task.** `GET /gui/api/executors/launch/{task_id}/context` and
  `POST …/continue-link` ask whether the chosen app may receive data of the old task's class. If it may not, they give
  the reason `data_not_allowed`, no context and no link; with «Nothing» no data leaves the old chat, so the link is allowed.
  A chat does not inherit the data class of the one it came from, so the same question is asked for every earlier chat whose
  text would travel with it: one that the app may not receive is left out, and the card says that not everything goes.
  Detected secrets are covered before the context leaves the server, and the launch goes through the
  [secret gate](#the-secret-gate-before-a-launch) like any other.
- **Known limit.** The page sends the summary or the conversation in the launch itself (`previous_chat`), and the launch
  checks the old task too, before the click is asked for and again before it is used. The check covers that field only: a
  caller or a person who copies the text by hand into the message (`task`) does not go through the check of the old task,
  and then the launch looks only at the data class of the new one. An earlier chat that the app may not receive is found by
  comparing the text with the ones the server offers, so a summary that was read for another app and then changed is not
  recognised; the page reads the context again for each app. A hand-off of the same task to another app asks only about the
  data class of that task: not about the earlier chats whose text it already carries.

### Only a person turns an executor on

Turning an executor on is the person's decision, made in the GUI, one executor at a time. The rules:

- **Only the person, one by one.** «Apps y modelos» shows **Activar** on a card that is installed and signed in
  (`ready`). There is no «Activar todos». The command line, the HTTP API (`/api/v1`), MCP, the plans and the agents
  cannot activate: the routes are browser-only, and anything else answers that a person is needed
  (`409`, `details.reason: person_required`).
- **A fixed note first.** **Activar** opens a note the server writes. It says which application and which account will
  be used, that every launch spends the person's own subscription and quota, that the agent reads and writes in the
  working folder of each task, and that the terms of the provider apply. For agy it adds the third-party notice
  (`agy-third-party-notice/1`) and says that AI credits are never used. The button of the note, for example
  **Activar Codex**, is the one-use approval (the code lasts 120 s; if it expires the note says so and the person tries
  again). **Cancelar** closes the note without deciding.
- **A local setting.** The activation is saved in `executors-activados.json` in the local folder (`.local/`, outside the
  repository), with who, when, the executor, its version and the account when the CLI reports it. The record is an event
  of the team (`executor.activated`, `executor.deactivated`). `catalog/models.yaml` is not edited and stays all off.
  Accepting agy's notice goes with its activation; the GUI does not read or change agy's own settings or the Google
  account.
- **When it asks again.** Only after a change of substance: another path of the application, another major version of
  the CLI, or another account. A new minor version, or an account the CLI stops reporting, changes nothing. Until the
  person reviews it, the executor is `paused` and shows what changed (**Revisar y activar**). A provider that changes
  where it keeps data cannot be detected.
- **Turning off is immediate.** **Desactivar** turns one executor off at once, without a note. **Apagar todos**, above the
  list, asks for confirmation («Detiene lo que esté corriendo y pone todos en pausa»), stops what is running, pauses
  every activation and, for agy, writes its kill switch file. A kill switch file that a person made by hand is never
  touched: the card says agy is off because of a file the app did not write, and the person removes it.
- **The limits do not change.** The quotas, the permissions, the privacy classes and the secret gate apply as before.
- **Detection waits for the person.** Executor detection runs only after the person accepts **Search for apps on this
  computer** in «Apps y modelos». A saved activation does not depend on it and stays active. Without that consent,
  launching an already activated executor does not compare its fingerprint, because comparing requires probing the
  app, so a change of path, major version or account is noticed only once the answer is **Search once**. A previous
  pause and **Apagar todos** still apply.

The routes are `GET /gui/api/executors/activations`, `POST /gui/api/executors/{id}/activation`, `.../activate`,
`.../deactivate` and `POST /gui/api/executors/stop-all` (see [Operator GUI](GUI.md#views)).

**Stopping one run.** `POST /gui/api/executors/launch/{task_id}/stop` requires the GUI token and an empty JSON body. It
asks the task's active executor attempt to cancel, whether the availability policy is on or not, and answers
`{"stopped": false}` when no program is running. The existing process runner stops the process tree without a shell. The
attempt records its usual `cancelled` outcome and the task is left paused; work already written stays. A single stop
neither pauses the app nor writes agy's kill switch. **Apagar todos** (`stop-all`) also finds the runs that are not in
the background and keeps its pause and kill switch.

## Previous chat context in a GUI launch

A new GUI executor launch may send `previous_chat` separately from the person's task: the old chat ID,
`summary` or `full` mode, the exact approved text (1 to 24,000 characters), and its expected revision.
The server checks that the old task is a GUI chat, is no longer busy, has not changed, and may share its
data with the destination, and that the text has no earlier chat that the destination may not receive. It
does this before requesting the launch click and again before spending it.
Follow-ups cannot take this field. The ordinary confirmation, click, folder permission, and secret review
still apply. The text enters the task envelope with a fixed information-only note and no old chat ID.
Attempts 0 and 1 get all approved text. Later attempts get all of it up to 2,500 characters, or an
excerpt of at most 2,500 characters from its beginning and end. The secrets of the whole text are masked before
that excerpt is cut, so no piece of a key passes the secret gate unseen, also after a hand-off to another app.
A missing or damaged blob stops the launch. The link is listed as soon as the task exists, with `started: false`
until the app starts; a launch cancelled before it started has none.

The new task's continuity records the link and a blob hash in the same transaction as the task. The text
is stored after task creation and before launch. A handled save failure cancels the unstarted task and
removes any blob file that has no database row; a preexisting blob is retained. If the process dies between
writing the file and inserting its row, an orphan file remains; there is no collector. If it dies after creating
the task and before saving the text, an open task that never started stays in the list: its context is missing, so it
cannot launch, and the person sends the message again in a new chat. If this task is later
handed to another app, its previous-chat context travels with it, while the old task's data class is not
checked again. Closing that hand-off gap requires changes outside this launch path.

## The secret gate before a launch

Every launch and every resume of a task passes the [secret gate](security/secret-gate.md) first, whatever the
entry (the GUI, `multiagent executors run`, `POST /api/v1/executors/run`, the worker, `resume-due`, `resume-met`).
It cannot be turned off.

- **What it reads.** What the framework would send to the app: the rendered prompt and the task's objective,
  constraints, context references and file scope. The ids the framework made (task, group, dependencies, session,
  folder) are taken out first, so they are not read as secrets. It looks for private keys, secret keys, bearer
  tokens and long high-entropy tokens.
- **What happens when it finds one.** The app is not started. The attempt ends `secret_review_required`, the task
  is held on an `approval` condition and a request appears in the GUI under «Aprobaciones». The result carries
  `secret_review` (`approval_id`, `secret_types`, `sha256`, `destination`). Without an approvals service the launch is
  refused (`launch_refused: secret_review_unavailable`).
- **Who approves.** Only a click in the GUI. `record_approval` answers `409` `user_click_required` for a secret
  approval, and `approval_lookup_failed` when it cannot read the approvals, so the tray, the CLI and the API cannot
  decide it. After the click the GUI checks the held task at once (`resume_met`); if the approval is valid and the
  text is the same, the app launches once and the approval is spent. A rejection never launches it. Automatic
  resumes, the worker and hand-offs never approve: they find the hold and wait.
- **Bound to the text.** The digest covers the envelope without what changes between attempts (attempt number,
  revision, status, assignee, event cursor, data class and dependencies) and the secret values found. A changed
  text, or another secret in the same text, asks again.
- **What is kept.** The type, a masked sample and the digest. Never the value.

**What it does not see.** An executor application can read files on disk by itself, so a secret in a file that
the app opens is not in the prompt and the gate cannot see it. The permission templates in
[`docs/permissions/`](permissions/) (see [Permission profiles](PERMISSIONS.md)) remain the defense against that.
On a PC where the agents run as the same user as you, the approval is not a barrier against a program built to
imitate your click; the guide to the secret gate states that risk in full.

## Installing and signing in to an executor

`multiagent setup` measures, without spending any model quota, which of Claude, Codex and Copilot is installed (version) and,
for Claude and Codex, whether it is signed in, and keeps the evidence under `.local/setup-evidence/`. agy is only
informational. To fix what is missing, the person opens a visible console, either with
`multiagent setup install <app>` and `multiagent setup login <app>` (`claude`, `codex`, `copilot`; `agy` has `login`
only) or with **Abrir consola** in «Apps y modelos» of the [operator GUI](GUI.md#views), which calls
`POST /gui/api/setup/console`.

- The console shows a fixed, dated official command (winget for Claude and Copilot, npm for Codex; never a remote
  script) and its source, and waits for Enter before running it here. Closing the window cancels.
- Only one console is open at a time. After Claude's install the console checks its publisher signature, and when the
  console closes the connection status is measured again. A new `PATH` shows only in consoles opened afterwards.
- It needs Windows. On another system, or with `GUI_ALLOW_LAUNCH=false`, the GUI shows the command to copy and run
  yourself.
- agy has no `install` step, and its `login` has no command: the person signs in from their own terminal.

The framework installs nothing in the background and never types credentials. When an executor is installed and
signed in, «Apps y modelos» offers **Activar**
([Only a person turns an executor on](#only-a-person-turns-an-executor-on)); it no longer shows lines to copy.

Codex ACP is a separate `codex-acp` executable; finding `codex` does not mean that `codex-acp` is installed. A person
may explicitly probe an installed adapter with one ACP `initialize` request. The probe creates no session, sends no
prompt, does not authenticate or activate the executor, and does not install an adapter. Any `agentInfo`,
capabilities, and authentication methods in its result are claims announced by that process, not identity,
authentication, permission, quota, or task-compatibility checks. Evidence is kept in memory and can be refreshed by
another explicit probe.

### Codex ACP interactive sessions

The Apps card keeps CLI as the default. Codex ACP is a separate, explicit choice for an interactive conversation.
Its row distinguishes an installed executable, a compatible `initialize` result, authentication confirmed by a
successful `session/new`, a human activation, and the transport selected for this conversation. A probe only establishes
protocol compatibility; its evidence is process-local and must be refreshed after a restart. The card never runs an
installation command when it opens. A person may inspect the version and license of the suggested
`@agentclientprotocol/codex-acp` package, run the displayed install command in their own console, and then probe again.
The package reference must be revalidated before it is displayed. The row carries the package, version, license, exact command and source as read-only `install` data
(`CODEX_ACP_INSTALL` in `multiagent/services/connections.py`); the product never runs that command. An adapter that
is installed but not yet probed reports `missing_step: "probe"` (and `probe_required: true` in the activation status, whose `state` stays `ready`), and requesting its activation is refused with
`acp_probe_required`. Installation does not activate ACP. Activation uses
the same one-use approval, note, and executable fingerprint as other executors, but has its own `codex_acp` record.

An interactive ACP session requires an installed area package that the server can associate with an office and area.
The server derives that association from its installed office registry; the client cannot declare a scope. A person
configures ACP consent once for that area. The fixed notice says that consent does not activate an executor, allow paid
usage, or expand the workdir. Without consent, the session can show text but all ACP permission requests are denied.
With consent, think is allowed once, read/search require an in-scope target, and a file change (`edit`, the standard
ACP kind, or `write`) also requires `allow_write` and every target inside the workdir. `delete`, `move`, `execute`,
`fetch`, `switch_mode`, `other` and any unknown kind are always denied, as is a target that cannot be resolved. This policy never grants `allow_always`. The GUI offers the configuration action once, rather
than asking on each send. The session emits ordered message, thought, tool, diff, plan, usage, end-turn and error data;
the GUI must render this data as untrusted text. Usage here describes this ACP session, not commercial quota.

`POST /gui/api/threads/acp` opens the session, and `/gui/api/threads/acp/{id}` and its `/stream` variant replay events
after a cursor. `/prompts` sends another turn; `/cancel` cancels the active turn. Before either text reaches the agent it
passes the secret gate: a match opens nothing, sends nothing and saves nothing, and the answer is a 409 with
`secret_review_required`, an `approval_id` and a masked sample. A person approves it in Approvals and sends the same text
again with that `approval_id`, which is used once and only for that text, agent and area; with `EGRESS_DEFAULT=block` the
answer is `egress_blocked` and there is no approval. An ACP error remains an ACP error:
the GUI shows that ACP is unavailable and leaves CLI available for a separate human selection. Workflows, batches and
scheduled resumes continue through CLI.

`GET /gui/api/threads/acp` lists the saved conversations. `POST /gui/api/threads/acp/{id}/delete` deletes one and
`POST /gui/api/threads/acp/delete-all` deletes them all, closing a live session first. The page of a saved
conversation has `saved: true`, and it does not accept `/prompts`. Area consent (`GET` and `PUT
/gui/api/connections/codex_acp/consent`) also carries `keep_history` and `history_retention_days`; a `PUT` without
`keep_history` keeps the previous choice.
`PUT /gui/api/connections/codex_acp/history` (`{bundle, keep_history}`) saves only that choice: it creates no consent,
grants no permission and closes the area's live sessions. A choice saved there wins over the `keep_history` stored with
the consent until a consent `PUT` sends `keep_history` again.

Completed interactive ACP turns are also saved locally under `<data_dir>/acp-history/`, outside the area's workdir.
Each conversation has one JSONL file (`maf.acp-history/1`), including the person's prompts and the events visible in
the thread. Consecutive message or thought chunks are joined before pattern-based secret screening and clipping to
8,000 characters per text field. A pattern match is redacted in the saved copy; the live thread is unchanged. This
screening cannot guarantee that every secret is recognized. Files expire 30 days after the last saved turn; at most
200 conversations and 2 MiB per conversation are retained. Lists and reads skip an
expired file at once. It is deleted when the API or the GUI starts, even if no ACP view opens, or around a new saved
conversation, at least one day after the first time it was found expired, so a clock that jumps ahead and is corrected within a day
deletes nothing.
Building the services touches none of these files. A saved conversation is readable after a restart but
cannot resume the agent session. An incomplete final turn can be missing after an abrupt shutdown.

History is on by default only when `offices.area_class(bundle)` returns `"non_sensitive"`. Sensitive, restricted,
unclassified, missing or unreadable areas require the person's explicit `keep_history: true` choice, saved with area
consent or on its own.
Turning it off stops future saving and leaves existing files available for
deletion. The GUI can list saved conversations, delete one, or delete all. These actions remove local files; they do
not transmit or encrypt history. The operating system account protects the files. A failed history write does not
stop the ACP turn and is reported in the thread.

### Own ACP agents

In advanced mode a person can add their own agent that speaks ACP: a display name, the absolute path of its program
and up to 16 literal arguments, kept with date and actor in `<local_dir>/acp-agents.json`. Only the person adds,
edits, checks, activates and removes an agent, through token-protected GUI routes; no `/api/v1` route, CLI command,
MCP tool or agent can. The framework launches `[program, *arguments]` with no shell and a clean environment, and the
task text travels only in `session/prompt`, never on the command line. A declaration is refused when the program is
not an absolute path, has wildcards or shell characters, is a script that needs a shell (`.cmd`, `.bat`, `.ps1`,
`.vbs`, `.sh`), is a command interpreter such as cmd, PowerShell, bash or sh, or lies inside a folder the framework or
an agent may write (the working folder, the framework's copy, `local_dir`, `data_dir`, the file tools root, the
executors' work folder, the runs and assets folders, and the areas). An argument is refused when it has a placeholder
or shell syntax, or when it is a relative path or a path inside one of those folders. The same rules run again when
the file is read and before each launch: an entry that no longer passes is listed as invalid with its reason and
cannot be checked, activated or opened. A new agent starts disabled. Its check sends one `initialize`, as for Codex
ACP, and its activation uses the same one-use approval and note in a record of its own. The fingerprint covers the
resolved program, the arguments, the program file's size and modification time and, after a check, the protocol and
announced versions; if any of them changes, the activation pauses until the person reviews it. Editing the program or
an argument also clears the check and closes the agent's open conversations. Removing an agent closes its
conversations and deletes its activation; its saved history stays until the person deletes it. Area consent
(`acp_consents`) is the same for every ACP agent, and the session has no terminal. An own agent serves GUI
conversations only, never workflow steps, batches or scheduled resumes. ACP is a protocol, not isolation: whoever
wrote the program decides what it does.

### CLI recipes

In advanced mode, a person can add a command-line app that has no ACP support. A recipe records the program selected
through the native file dialog, its argument template, task input, permission flags, output rules, models and optional
effort levels. The person reads the program's help with a separate click. This runs `--help` with their permissions in
an empty framework folder, with an eight-second limit and 64 KB output cap. The text stays in memory for 30 minutes;
only its SHA-256 digest is stored in `<local_dir>/cli-recetas.json`.

The recipe must pass the deterministic shape, placeholder, help and permission gates before saving. The program must
be an absolute executable outside the working folder, framework and other writable folders. A model can propose
recipe fields through the guarded New session call, with cloud confirmation and secret review, but its draft is never
saved automatically. The person supplies the models, reviews each option against its clipped help line and activates
the recipe with the same one-use approval note as other executors. A warning marks options whose help may imply
skipped confirmations. The warning is advisory.

A changed recipe, program path or program file pauses activation. Checking the help is another explicit click; a
changed help digest also pauses activation. Removing the recipe forgets its activation. An unknown program runs with
the person's user permissions and the quota of its own account. Read-only access cannot be enforced by the framework:
it asks in the task prompt and adds the recipe's read flags.

#### Where an activated recipe is used

- **In New chat, in advanced mode.** An activated, valid and unpaused recipe appears at the end of the app menu under its
  own name, with its models and effort levels (those marked unchecked follow the same rule as the other apps). Each send is
  a new launch: the recipe cannot continue a session. A chat reopened later shows the recipe's name, or its id if the recipe
  was removed. The chat shows only the time when the program reports no token usage, and no quota.
- **Only while it is on.** The registry declares every valid recipe, enabled only while the person's activation stands. A
  recipe that is off, paused, changed or not valid is refused like any app; a not valid recipe makes no task at all.
- **Never chosen by itself.** The profile selector never picks a recipe (its mode is `manual`), and a task held by a usage
  limit is never handed to one: its continuity policy is `never`, whatever is stored for its id or surface. The decision
  card does not offer a recipe as a delegate either, and `POST /api/v1/executors/handoff` refuses one (409 `recipe_gui_only`).
- **Not outside the GUI.** `POST /api/v1/executors/run` and `/resume`, and so the `executors run` command, answer 409
  `recipe_gui_only` for a `recipe_` id (and for the task of a recipe) before anything runs. `POST /api/v1/executors/resume-due`
  leaves a recipe task held by a limit where it is (it reports it in `skipped` as `recipe_gui_only`), and the condition
  watcher stops at a recipe's wait (`attention`, `recipe_gui_only`); only a person's approval in the GUI can release it. The
  only callers of the launch methods are the GUI (the launch route, an effort check or a condition a person approves) and
  that API, so a workflow step or a batch never starts a recipe. A launch from New
  chat keeps every human-only gate: the GUI token, the confirmation, the folder write permission and the activation.
- **Events.** No new event carries the task text or the program output.

### Turning an executor on by hand

The manual way stays in the advanced mode, for another system or when the GUI is not at hand. It is the person's step,
as before: the declaration `enabled: true` in `catalog/models.yaml`
(`executor_routing: executors: <id>: enabled: true`) and, for agy, the notice line
`ANTIGRAVITY_NOTICE_ACCEPTED=agy-third-party-notice/1` in `.local/.env`. The card says only «También puedes encenderlo a
mano en `catalog/models.yaml`». An executor enabled this way is not paused by a change of version or account, because it
has no activation record; **Apagar todos** does not turn it off either.

## Results, sessions, and limits

Codex can also use the explicitly selected `AcpTransport` for an interactive session. It starts an already installed
`codex-acp` through the bounded process runner, negotiates ACP protocol version 1, then sends `session/new` and
`session/prompt` over JSON-RPC 2.0 on stdio. `session/update` provides live events. Live ACP conversations select a
known mode advertised by the app before the first prompt (`read-only`, `read_only` or `readOnly` for an area without
write permission; `workspace-write` or `workspace_write` for an area with it). If the app offers no recognized mode, the
conversation falls back to the existing framework permission checks, and read-only areas carry `mode_warning` so the GUI
warns the person. An explicit mode refusal (`AcpModeRejected`) prevents the conversation from starting. Mode notices
(`current_mode_update` and `config_option_update`) are monitored after selection succeeds, and a switch to more
permissions stops the turn. A notification that the client does not know (codex-acp tells who is signed in) is ignored.
On Windows the framework starts `codex-acp` with `CODEX_CONFIG={"windows": {"sandbox": "unelevated"}}`, the sandbox that
`codex exec` also gets: without it Codex asks for permission to run any command, even one that only reads, and those
requests are always denied. When the framework denies a permission request, Codex ends its turn as `cancelled`. This sandbox
is the only part of the isolation of `codex exec` that a live conversation has: codex-acp still reads the personal config,
rules and account connectors of the installed Codex.
`session/cancel` waits briefly for
the pending prompt to return `stopReason: "cancelled"`, keeping the session available for another turn; an unresponsive
agent's process tree is stopped. The client announces `fs.readTextFile` only with a verified scope, and
`fs.writeTextFile` only when that scope also permits writing and the launch has write permission; the request methods
are `fs/read_text_file` and `fs/write_text_file`. It does not announce
`terminal`. File requests require the session id and absolute paths canonically inside the selected workdir. Reads
require a verified office or area scope; writes also require the executor's write permission and configured ACP
consent to write. Reads accept optional one-based `line` and positive `limit`; content is bounded by the protocol line limit.

The session opener must provide an event sink with a trusted `AcpConsent` as `acp_consent`. Without that association
and configured policy, ACP permission requests are cancelled. Only `read`, `search`, and `think` requests can pass
without write permission and configured write consent. Every location of a tool call must stay within the workdir.
The sink resolves each allowed request from the
scope's consent configuration; `allow_always` is offered only when that configuration permits it. The agent's
tool title does not establish a scope or grant permission. ACP file controls and permission messages are not a
sandbox: the external process runs with the host user's permissions and may have its own tools. Keep the executor
permission and launch safety checks in force as well.
Today the interactive session's sink never waits for a person, because consent is area configuration and resolves at
once. If a future sink waits for a person, cancelling must unblock it with `cancelled`.
ACP `usage_update` records `used` and `size` context-token counts and optional `cost` in the result's `usage` mapping;
these are not input/output token totals.

An absent adapter, incompatible version, malformed protocol, or failed pipe is reported as
`transport_unavailable`. ACP never starts CLI as a fallback. The person can separately choose the existing CLI
path. The framework does not install or authenticate the adapter, select billing, or send API credentials.

The service submits only a parsed task-result envelope through the normal result submission path; the task gate still
decides acceptance. A missing, malformed, or rejected envelope leaves the attempt failed with bounded evidence. The
service does not automatically retry failures.

The Antigravity, Claude, Codex, and Copilot CLI prompts describe the optional `task_result/1` fields `verdict`, `risks`,
`usage`, and `paths`, including their allowed values and limits. Ordinary results can omit them.

Only a session recorded from a framework launch can be resumed. A session opened through the framework's app-opening
path is blocked from resume for 12 hours. This record cannot detect a user opening a session directly in an app or
following a URL outside the framework. Codex can also reject a write to a session it currently has open. The adapters
do not bypass that application behavior.

Recognized quota or usage-limit failures pause the affected executor for the configured interval. They do not trigger
an automatic retry. Usage is recorded when the app supplies it; absent or unusable usage stays unknown (`null`). The
framework does not infer token counts or cost from output that lacks usage fields.

A program that the framework launched belongs to one attempt of its task. When the task starts a later attempt, the
program of the earlier one is stopped, also if that same app started it.

The `usage` of an attempt is what that attempt spent. When a session is resumed, some apps report figures of the whole
session: Claude Code its cost (from about 2.1.277; its token counts are of the turn), and the Codex CLI all its
token counts. The framework then subtracts what the same session had at the end of its last attempt with figures, and
keeps what the app said in `session_usage`, next to `usage` in `executor.attempt_finished`. Without `session_usage`,
nothing was subtracted. A turn that ended without figures (cancelled, out of time), and what a person spent in that
session in the app, are counted in the next resumed attempt. A figure smaller than the earlier one is of the turn
alone, so nothing is subtracted. Attempts recorded before this rule keep the figures they had.

## Antigravity (agy), supervised

`antigravity_cli` runs a task through `agy -p`, with the subscription of the person who enables it. It is off by
default and stays supervised.

### Third-party notice

> Antigravity (agy) runs with the subscription of the person who enables it, through its official CLI. Review your
> plan's terms before you enable it. The framework spends no AI credits, but only if you keep them turned off in your
> account. Respect the quota limits that `agy /usage` shows. Do not use it with shared or third-party accounts.

To accept this notice, set the following line in `.local/.env` (created from `.env.example`):

```dotenv
ANTIGRAVITY_NOTICE_ACCEPTED=agy-third-party-notice/1
```

### Controls and launch

- **Two switches.** The catalog declaration (`catalog/models.yaml`) must say `enabled: true`, and
  `ANTIGRAVITY_NOTICE_ACCEPTED` must equal `agy-third-party-notice/1` (see [Third-party notice](#third-party-notice)).
  Until both hold, the executor stays disabled (`executor_disabled`; `details.code` is `notice_not_accepted` when the
  notice is missing).
- **Kill switch.** While the file `ANTIGRAVITY_KILL_SWITCH` (default `<data_dir>/antigravity-off`) exists, nothing is
  launched, not even the quota check, and a running agy is stopped within half a second. The service refuses before the
  task changes (`executor_unavailable`, `details.code` `kill_switch_on`).
- **One run at a time** per installation: a lock in the process plus an operating-system lock on the file
  `ANTIGRAVITY_LOCK_FILE` (default `<data_dir>/antigravity-run.lock`), shared by every process (`run_in_progress`).
  The system frees it when the holding process ends, so a run that died never leaves it taken; the file stays.
- **Quota floors.** Before each launch the adapter reads `agy -p /usage --output-format text`, which spends no model. The
  lines that apply are the model's group (`Gemini Models`, or `Claude and GPT models`) in both windows and the model's
  own weekly line; with no model, or one the adapter cannot place, both windows of both groups must be readable and
  every line applies. Without a person's acceptance, under 15% left the launch is
  refused (`quota_below_launch_floor`) and under 10% nothing starts and the attempt ends `quota_exhausted` with a
  `plan_limit` at the reset `/usage` gave, so the executor pauses until then. A `/usage` that fails or cannot be read
  refuses the launch (`usage_unavailable`): the floors are never skipped. When the week of a group is at 0%, agy writes
  `disabled` in its five-hour line. A launch of a model of that group, or with no model, is then refused
  (`quota_group_spent`) and the executor is not paused, because a model of the other group still runs; with both groups
  at 0% it pauses until the reset, as above.
- **The floors are a warning a person can accept.** Between 15% and 0% left, the connection row stays eligible and
  carries `warning: {reason, remaining_percent, resets_at}` (`reason` is `quota_below_launch_floor` or
  `quota_below_pause_floor`). One person's confirmation for one launch crosses either floor: `accept_quota_warning: true`
  in `POST /api/v1/executors/run` and in the GUI launch route (the **Aprobar y lanzar** click on a row with a warning),
  or `--accept-quota-warning` in `multiagent executors run`. It is not stored: a resume, an automatic launch and the
  next launch never inherit it, and it only applies to agy. The acceptance is a bool (`StrictBool`); anything else is
  `422 invalid_request`. At 0% the plan limit always stops the run: except for a
  `quota_group_spent` refusal (above), the result is `quota_exhausted` with the plan limit and the reset, shown as «límite alcanzado», and the framework never spends agy's AI credits.
- **Inside a review chain (ORQ-T73a).** A step of a confirmed review chain that agy refuses at a floor does not fail the
  chain. With the GUI setting `chain_quota_warning` at `ask` (the default; see [GUI.md](GUI.md)) the chain stops with
  `quota_warning`, keeps its plan and waits; `POST /gui/api/executors/launch/{task_id}/chain/continue`, with the person's
  one-use click, launches that one step once with `accept_quota_warning: true`, and the next warning asks again. Under
  10% the refused attempt paused agy and held its task with the pause's `seq`: `run_task(..., accept_quota_warning=True,
  quota_pause_seq=<seq>)` lets that one attempt cross that pause only while the task is still held by it (its own
  `continuity.hold` names that `pause_seq` and agy) and the pause is agy's current timed `quota_exhausted` pause with that
  `seq`. Nothing lifts the pause or writes `executor.pause_lifted`: the other agy tasks it holds keep waiting, and
  `resume_task`, `resume_due`, the hand-off and any other `run_task` still get `executor_paused` (409, with `pause_seq` in
  the details). `quota_pause_seq` without `accept_quota_warning: true`, or not a positive integer, is a 422. With
  `accept_on_confirm` the plan freezes that choice when the chain is confirmed and its steps are launched with
  `accept_quota_warning: true`. Either way 0% stops the chain with `quota` (a
  `quota_group_spent` refusal stops it as a failed step instead), and so does a pause already in force when an
  automatic step starts. Only agy reads the acceptance: the limits of the other apps always stop the chain with `quota`.
- **A click that cannot start, and a step with no free place (ORQ-T75).** If the app cannot start when the person accepts
  the warning (a newer pause, off, not activated), `chain/continue` answers 409 with that cause, before a click is asked
  or spent (SEC-T14), and the chain stays in `quota_warning`; a start that fails after the click, gets no free place
  (`waiting_turn`), or is cut by a restart goes back to `quota_warning` too, for another click or «Stop». An
  automatic step that gets no free place stops the chain with `no_free_place`; nothing starts when the place is
  free again. The click also needs the author `submitted` at the attempt
  that the waiting review or analysis was made for; otherwise the chain stops with `out_of_plan` and nothing starts.
- **A waiting step resumed outside the chain, and the next chain (ORQ-T76).** A step that waits in `quota_warning` can also
  be resumed without the click, once its app may run (`resume_due`, `multiagent executors resume`). If it delivers in that
  attempt and the plan did not change, the chain goes on from it by the plan already confirmed, with no pause lifted and
  nothing accepted; a new warning waits for the person again, and any other end stops the chain with its cause. When
  another process resumed it, the chain keeps waiting and `chain/continue` takes it on without launching that step again.
  A read-only app that took a step by a hand-off and is now paused waits at its warning or stops with `quota`, never with
  `out_of_plan`. A chain that stops cancels its reviewer when that task is `paused` and never delivered, so it is not
  resumed later and another review can be asked for; a reviewer that works, delivered, waits in `quota_warning` or waits
  for the person's answer (a permission, or secrets in its text) is left alone. When the program of a step
  ends while «Stop» cancels it and leaves its task `paused`, that task is cancelled too. A new confirmation after a chain
  that stopped or ended saves a new plan: its `status`, rounds, warning and acceptance are its own, and the late end of an
  old step does not move it.
- **The first review and the next steps under 10% (ORQ-T73b).** The first review of a chain under agy's pause floor also
  waits for the person (`quota_warning`): the GUI review route answers the same 409 `limit_reached` but keeps that
  reviewer paused with its own hold (any other refusal still cancels it), and the click relaunches it once with its
  `pause_seq`. The GUI setting `chain_quota_accept_scope` (`one_step` by default, or `whole_chain`), frozen in the plan
  as `quota_accept_scope`, says how far that click reaches. With `one_step` the next agy step meets the pause and the
  chain stops with `quota`. One exception, with either value: when the chain was confirmed with «Continuity» on automatic,
  a step after the first review that agy refuses under 10% may go on with another allowed app that can guarantee a
  read-only review, without asking. With `whole_chain` the chain keeps a `quota_acceptance` (`pause_seq`, `executor_id`,
  `attempt_seq`, `accepted_by`, `quota_family`, and `decided_by` and `approval_id`: who decided the click and which one it
  was, also saved in the chain's event with either value, SEC-T14) while a step runs, and launches its next agy step with
  `run_task(..., accept_quota_warning=True, quota_pause_seq=<seq>, quota_chain_id=<author task>)`. `run_task`
  lets that attempt cross the pause only if `review_chain.accepted_pause(chain, task, executor)` returns
  that same `seq`: the chain runs, this
  task is its current step, the app is the one accepted and its pause is still in force. `quota_chain_id` without
  `accept_quota_warning: true` and `quota_pause_seq`, or not a non-empty string, is a 422. Nothing is lifted or woken,
  no task but the chain's current step can use it, `resume_task`, `resume_due`, the hand-off and the
  automatic launches never take it, and any stop, «Stop» or the end of the chain clears it.
- **Which agy quota that acceptance covers (ORQ-T79).** agy has two quotas, Gemini, and Claude and GPT. `quota_family`
  (`gemini` or `claude_gpt`) is the one the accepted warning was about, and `accepted_pause` returns the `seq` only for a
  step whose model uses it. A step that uses the other quota was accepted by nobody, and it cannot ask either: the pause in
  force refuses it before it has an attempt to warn about. So it goes on without asking only if a reading of `agy /usage`
  no older than two minutes (the one «Uso» shows, taken again when it is over a minute old) has every limit of that quota
  that binds the step at 15% or more; in a warning, or not known, the chain stops with `quota`, its `detail` says which
  quota and why, and nothing starts. A step with no model needs the same of the other quota, because agy looks at both. An
  acceptance without `quota_family`, from an earlier version, covers only its own step. With `one_step` nothing changes.
  Known gap: if the other quota falls below 15% between that reading and the start, the step starts anyway; at 0% it stops.
- **No AI credits from the framework.** The adapter changes no agy flag, setting or file, and never reads `~/.gemini`
  (credentials, `settings.json`, `brain/`). `GEMINI_API_KEY` and `GOOGLE_API_KEY` reach agy empty, so a key in the
  environment cannot turn a run into API billing. Keeping the account option that spends AI credits after the quota
  turned off is up to the person.
- **Approval and visibility.** Each launch goes through the same `launch_executor` effect and pin guard as the other CLI
  executors. The conversation is recorded as an `antigravity:<id>` session, which the session viewer lists (metadata
  only).

The command is `agy -p "Read <prompt file> in the current folder and do exactly what it says." [--model M] --mode
plan|auto --settings <JSON> --output-format stream-json --print-timeout <N>s [--add-dir <dir>]...`. In read mode the prompt also tells agy to
open the file with its file reading tool and not with the terminal. Read permission uses `--mode plan`, the
only mode that leaves the folder unchanged: the folder is listed before and after the run, and a change fails the attempt
(`read_only_folder_changed`). Write permission uses `--mode auto`, whose sandbox sees only the folder and the
active virtual environment and Python installation; `ANTIGRAVITY_ADD_DIRS` adds further folders. `--settings` passes
per-run deny rules: `mcp(*)` always and `command(*)` in read mode. If
agy reports that a mode is not available for the account, a read run fails (`read_only_mode_unavailable`) and a write
run notes it. `--dangerously-skip-permissions` is never passed. The effort is part of agy's model id
(`gemini-4-argon-high`), so the catalog declares no separate effort.

The result envelope comes from the final response. A write run whose response is empty may leave it in
`maf-result-<task>-<attempt>.json`, which the adapter reads once and removes. Existing prompt or result files make the
launch fail without overwriting them. The usage of a run is the sum of its
`step_update` usage: `input_tokens` excludes the cache, `output_tokens` includes reasoning, and `total_tokens` is
input + cache_read + output (agy's own total is kept as `agy_total_tokens`). Limits are read from stderr, the result
status and its error with agy's own quota pattern, never from the answer. They are never `rate_limited`, because the usage
contract forbids a retry in the same round. A cost or credit limit is `credits_exhausted`, which pauses the executor
until a person lifts the pause. A denied action is `permission_denied`, even when a result came back. Continuing an agy conversation
was not verified, so resuming is refused and a held task is relaunched from its checkpoint.

## Pinned versions

`catalog/executor-pins.yaml` records, for each executor application, the version and the SHA-256 digest a person
accepted. The list is closed: `claude_cli`, `codex_cli`, `copilot_cli`, `antigravity_cli` and `hermes_cli` (the id is
provisional until the Hermes adapter fixes it). The file ships with no versions or digests; the operator loads the real values in an
authorized maintenance window, never from an example. `multiagent/executor_pins.py` reads and compares the manifest.
Pinning is evidence for the autonomy policy: a match enables no executor and grants no autonomy, and a drift only blocks.

Each record has a `pin` (what a person accepted) and a `candidate` (a newer observation waiting for a person), both
`null` until loaded. A pin holds `version`, `sha256` (64 lowercase hex characters), `artifact_kind`, `first_observed_at`,
`accepted_at` and `accepted_by`; Hermes also holds `tag` and `commit` (40 lowercase hex characters). Quote text values.
`artifact_kind` says what the digest covers, and the operator hashes the same kind of object every time:

- `package`: the installed package as published.
- `launcher`: only the launcher or shim file that resolves on the path. It does not identify the package behind it.
- `source_archive` (Hermes only): the reproducible archive of the commit a release tag points at. Hermes ships no
  binary, so nothing is claimed about one; the tag, the commit and the digest are what is pinned.

The installed version is never read by running the application: no `--version`, no network, no install. The evidence
comes from the host (local package metadata) or from an observed registry the operator writes by hand after checking
the installation, in the same window. That registry is only as current as the last time it was written. It has the form
`version: 1` and `executors: {<id>: {version, sha256}}` (plus `tag` and `commit` for Hermes).

**Guard.** `ExecutorServices.pin_guard` is a `PinGuard` that a host sets when it turns autonomy on; while it is `None`
the check is off, as the other barriers are. With a guard, before an executor is launched or resumed (and before a
relaunch retires a held session) the service compares the evidence with the pin. Anything but an exact match refuses the
call with `invalid_state`, reason `executor_pin_blocked`, and `details.status` says why: `drift` (a version, digest, tag
or commit differs; `details.changed` names them), `missing_evidence`, `unpinned` (no pin accepted, or not in the closed
list) or `manifest_invalid`. Nothing is started and the task is not changed. A drift writes one `executor.version_changed`
team event per observed change: the executor, the pinned and observed values, `changed`, the candidate's window,
a fingerprint and the time. It has no local path, argument or task data (`task_id` and `group_id` are empty; `ref` is the
executor). The same observation again writes nothing, even from two launches at once (the latest event is read and the
new one written in one write transaction); a different one, including a return to an earlier one, writes a new event.
If the event cannot be written the call is refused all the same
(`details.event_recorded` is `false`). The autonomy policy (AXI-T18) is to read this event to put the executor back at
level 2; the pin check itself keeps no autonomy state.

**Accepting a new version.** A new version is never accepted by itself, by waiting or by an agent. The operator records
the observation as a `candidate` (`first_observed_at` is the time of the `executor.version_changed` event), and a person
accepts it in a maintenance window: the candidate becomes the `pin` with `accepted_at` and `accepted_by` (a person, not a
`system:`, `executor:` or `agent:` identity). The window is 7 days from `first_observed_at`: it is open from that moment
up to, not including, 7 days later. After it the previous pin stays in force and the candidate stays blocked; a new
observation starts its own window. The checker also rejects a pin whose `accepted_at` lies outside that window.
`accept_candidate` in `executor_pins.py` applies the rule to a manifest value; installing or updating the application
is a separate manual act that nothing in the service or the checker does.

**Checker.** `scripts/check_executor_pins.py` is offline and read-only. Without `--observed` it validates the manifest
and notes the executors without a pin (`--require-pins` makes that an error) and any candidate with the state of its
window. With `--observed` it compares each executor with its pin and exits 1 on a drift, missing or malformed evidence,
or an executor with no pin. Example on a throwaway copy:

```text
python scripts/check_executor_pins.py --manifest pins-copy.yaml --observed observed.yaml --only claude_cli
```

## CI coverage and validation boundary

`tests/test_executor_battery.py` is a synthetic CI battery. It runs each adapter only with a disposable Python fake or
controls the framework's process boundary to return timeout, cancellation, and quota outcomes. The cases compare the
shared service behavior across all three apps for result handling, assignment-profile model/effort inheritance, caller
model/effort overrides, absent usage, session provenance, recent app opens, and failure handling. They also check the
app-specific model and effort flags. The
adapter-specific test modules cover additional command construction and parsing details.
`tests/test_executor_antigravity.py` drives the Antigravity adapter with a fake `agy` in the same way: notice, kill
switch, quota floors, one run at a time, `stream-json` usage, empty answers, timeouts and credentials.

This battery does not start or probe an installed Claude, Codex, Copilot or Antigravity CLI. It does not validate live account
authentication, subscription quota, real session files, desktop-app visibility, or cross-process locking in those
applications. No real-CLI battery is included in this CI scope. Treat application-specific behavior outside the
synthetic tests as unverified until separately authorized and tested.

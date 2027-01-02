# Operator GUI

The local operator GUI at `/gui/` is the supported local interface for 1.0:
`multiagent gui`, `python -m multiagent.gui` and `run_ui_windows.bat` all open
it. The GUI is served by the local API and is an operator view, not a public API
or a separate orchestration layer.

For copying prompts to an external model, checking responses, and submitting them in the GUI, see [Human-guided execution](HUMAN_GUIDED.md).

## Language

The GUI chooses English or Spanish automatically from the browser language. A
browser language beginning with `es` selects Spanish; any other language selects
English. In **«Ajustes» → «Idioma»**, choose **Automatic**, **English**, or
**Español**. The choice is stored in this browser, like the color palette, and
the page updates immediately. If browser storage is unavailable, the choice
lasts until the page is closed.

English is the base language. Each converted view has a plain ES module in
`multiagent/gui/static/i18n/en/` and a matching Spanish module in
`i18n/es/`. Both modules use the same `view.key` entries, for example
`sessions.empty`. Every view already has its pair of modules, empty until it is
converted, imported in `js/i18n.js`. To convert a view, copy its current
Spanish labels into the Spanish module, write the English equivalents and
replace visible literals with `t("view.key")`. An extension keeps its texts
in `extensions/<name>/i18n.js`, which registers both languages with
`registerTranslations()`; its keys start with `ext.<name>.`.
`t()` falls back to English, then to the key. Help entries use `help.*` keys
and are read through `localizedHelp()`. The catalog it falls back to,
`js/help-text.js`, joins one part per group of views
(`js/help-text-<part>.js`). A converted part holds the English base text and
its Spanish lives in the view's `es` module as `help.<topic>`; a part not
converted yet is still in Spanish.

Static GUI tests that search for visible text should call
`tests.gui_text.ui_text(path, lang="es")` instead of reading the source file
directly. It returns unchanged source for a view that has not been converted
and includes the selected dictionary text for a converted view. This keeps
the same assertions valid when the view is converted later. Source structure
checks can continue to read the file directly.

To add a language, create a plain ES module for each view under
`multiagent/gui/static/i18n/<language>/`, using the same `view.key` entries as
the English modules. Import and register those modules in `js/i18n.js`, add the
language to the selector in `js/customize-model.js`, and extend
`currentLanguage()` to recognize it. Keep the English entry as the fallback for
missing translations.

**Words on screen.** Visible texts avoid internal words («executor», «bundle», «adapter»): the connected
command-line tools are «apps», a bundle is a «package» («paquete»), and a team is something you «review and approve»
(«revisar y aprobar»). The `MOCK` notices, and what a text says about cost, privacy and approvals, stay explicit.

**One word for each thing (UX-T42).** In simple mode a job, a plan or a chat with an app is always a «conversation», and who receives a request and shares it out is always «The office» («The whole office» in the picker of the chat), with the same name in the chat, in Offices, in the floor plan, in the «?» help and in Ctrl+K. Where the effort is chosen, a sentence says that the app is the program and the model is the engine it uses to answer. Advanced mode keeps «thread», «Coordinator» and «Coordination», and this guide goes on saying «coordinator» for that role. In the code, a text or a help topic with other words for simple mode has a twin that ends in `_simple`: the view chooses the text with `modeKey`, and `help.js` chooses the help.

**Readable names.** When something has no name written by a person, the screens show its identifier as words
(`purchase_orders` reads «Purchase orders», and `__` becomes « · »). The exact identifier stays in the tooltip, in
advanced mode, in two rows that would read the same, and in every link and request. A title written by a person is
shown as it is.

## Start

From an installed project environment, run either command, or use
`GUI.cmd` from the private channel folder `.local\canal-pareja` of your
working copy, when you have one:

```console
multiagent gui [--port N] [--real] [--no-browser] [--bundle NAME=FOLDER]... [--trust-functions NAME]...
python -m multiagent.gui [--port N] [--real] [--no-browser] [--bundle NAME=FOLDER]... [--trust-functions NAME]...
```

The GUI defaults to Mock mode. Use `--real` to leave the configured provider
mode in effect; real provider calls may cost money. The server binds only to a
loopback host and refuses other hosts. It creates a random 256-bit local token
in `~/.multiagent/gui-token` (on Windows the file holds it encrypted with DPAPI
for your Windows user; elsewhere it is plain text with mode 0600) and opens
`http://127.0.0.1:<port>/gui/#token=…`. The page stores the token in
`sessionStorage` and removes it from the URL. `--no-browser` prints the URL
without opening it, and with the one-use approval code added to the fragment
(`#token=…&approval=…`); without that option the printed URL carries neither,
and the browser that the command opens gets both (see [Approvals](#approvals)).
The default port is `APP_PORT` (8000).

**Own window and shortcut.** On Windows, with the optional `[desktop]` extra (pywebview) and Edge WebView2 installed, the GUI opens in a window of its own by default; otherwise it opens in the browser. `--desktop` asks for the window and stops with an error if it cannot open, and `--browser` forces the browser tab. `--install-shortcut` creates or updates a Start menu shortcut that opens the GUI in its own window, and `--remove-shortcut` deletes it; both then exit, and neither changes the registry or `PATH`. Closing the window stops the server. In the window, the folder and program pickers open the Windows dialog in front of it (the window's own dialog is only the fallback), and closing the window also closes a dialog left open. The list of registered folders may take up to 30 seconds to notice a folder that changed inside; choosing, launching or removing a folder always checks it again at that moment.

**Language of the folder picker (UX-T27).** The native Windows folder dialog follows the language of the GUI («Select project folder», «Elige la carpeta del proyecto») wherever you open it: New session, Sessions or the Projects sidebar, in the browser and in the desktop window. `POST /gui/api/project-folders/pick` accepts an optional `language` (`en` or `es`) and the server chooses the title from that fixed pair. The fallback dialog of pywebview takes no title of its own.

**The token file.** On Windows the launcher keeps the token encrypted with DPAPI
for the current Windows user, as one `maf-dpapi-v1:` line: another Windows
account, another computer, a backup or anyone who can only read the file cannot
recover it. A plain-text token file from an earlier version is encrypted with
the same value at the next start, so open tabs keep working; if another program
has the file open at that moment it stays in plain text, keeps working, and the
launcher says it will encrypt it at the next start. A file that cannot be
decrypted (encrypted by another Windows user, or damaged) is kept as
`gui-token.unreadable` and replaced by a new token, and open tabs must be opened
again from the new link; if it cannot be replaced, the GUI does not start: close
the other GUI windows and start again. On Linux and macOS the file stays in plain
text with mode 0600, and a wider mode is closed to 0600. A GUI of an earlier
version that shares this token file cannot read the encrypted file and answers
401: restart it with the new version or give it its own `GUI_TOKEN_FILE`.

From a source checkout, «Inicio» offers the example office for installation;
you can also import an office of your own from «Oficinas». The example is not
part of an installed copy of the framework, where you import your own office.

## Register bundles

The **Origen** selector offers the included workflows and registered bundles.
A *definition bundle* is a folder with its own workflows, agents,
prompts and output contracts (see the [bundle contract](API.md)); registering one
adds it to the **Origen del workflow** selector of **Ejecuciones**, with its own workflows.

Register bundles when you start the GUI with the repeatable
`--bundle NAME=FOLDER` option:

```console
multiagent gui --bundle general=examples/bundles/general --bundle team=examples/teams/software_development
python -m multiagent.gui --bundle general=examples/bundles/general
```

- `NAME` is what the selector shows (`Bundle: NAME`). It uses letters, digits, `_` and
  `-`, starts with a letter or digit, and has at most 120 characters.
- `FOLDER` must exist; a relative path is read from the folder where you run
  the command, and `~` is expanded. The GUI never shows folder paths.
- `--bundle` lasts for that start only: pass the option each time. To keep a bundle, install it
  (see [Installed packages](#installed-packages) below).
- A repeated name stops the launch: `ERROR: bundle name in use: NAME`. That covers two `--bundle`
  options with the same name and a `--bundle` whose name an installed package already has. The same
  name with the same folder is not a clash.
- A wrong option stops the launch before the server starts and prints one line,
  for example `ERROR: --bundle uses the format name=folder` or
  `ERROR: Bundle folder not found: ...`.
- Register only bundles you trust: the bundle's `contracts.py` is imported and
  runs as code.
- A bundle may also bring a `functions.py` that registers [function steps](FUNCTION_STEPS.md). It is never
  imported just for being in the folder. `--trust-functions NAME` (repeatable, for a `--bundle` or an installed
  package) lets it load, after the scan and the approval below, once per package and fingerprint. A name that is
  not registered stops the launch: `ERROR: unknown bundle for --trust-functions: NAME`. The API and the MCP server
  never grant this trust, and reinstalling a package asks for it again.
- A bundle from outside the framework is scanned before its code loads when SkillSpector is installed, and
  the risky cases wait for your click in «Aprobaciones» (see [Bundle scans in Approvals](#bundle-scans-in-approvals)).

### Installed packages

An installed package is a bundle that stays registered across starts. Use the CLI against a running
server (`multiagent gui`):

```console
multiagent bundle install NAME FOLDER [--actor user:local]
multiagent bundle list
multiagent bundle remove NAME [--actor user:local]
multiagent bundle reinstall NAME FOLDER [--actor user:local]
```

- **Install copies the folder** to `<data_dir>/installed/NAME/v1/`. The copy and the origin must have
  the same fingerprint, and symbolic links or junctions are refused. After that the origin is not read
  again: edit the copy's source and run `reinstall` to change what runs.
- **Data and code.** A package whose files are all `.yaml`, `.yml`, `.md`, `.txt`, `.json` or `.csv` has
  level `data` and is validated whole before it is registered. Anything else (a `.py` file, or a file
  without a suffix) makes it level `code`: its first load goes through the bundle scan and the approval
  in «Aprobaciones», as for a `--bundle` folder. Installed copies are always scanned.
- **At every start** the framework recomputes the fingerprint of each copy. A copy that was edited or
  deleted does not load and shows `state: "changed"` or `"missing"` (`reason: "installed_bundle_changed"`);
  the other packages load.
- **Remove** takes the package out of the registry and out of the running process. The copy and the
  package's runs are kept (`kept_data: true`); nothing is deleted. **Reinstall** builds `v2`, validates
  it and only then switches; if it fails, the previous version stays. Both answer `409 bundle_busy`
  while the package has a queued, running, waiting or paused run.
- The paths are never shown. See [Installed packages](API.md#installed-packages) for the HTTP API.

The repository ships two bundles to try. Both run in Mock mode (the default),
with synthetic results, no model calls and no API keys.

| Bundle | Folder | Workflows |
| --- | --- | --- |
| General (neutral example) | `examples/bundles/general` | `summarize_document`, `research_options`, `review_checklist` |
| Software development team | `examples/teams/software_development` | `software_development` |

The general bundle is not tied to any field. Its workflows declare a
description, a description per step, and their inputs with a label, a
description and an example, all in Spanish:

- `summarize_document` (2 steps) summarizes a document for a given audience and
  length; you review the summary.
- `research_options` (3 steps) gathers findings from your question and context,
  compares at least two options, and recommends one; you review the
  recommendation. It does not browse the web.
- `review_checklist` (2 steps) checks a specification or other document against a
  checklist and issues a verdict; you review it.

The software development bundle has seven steps, so each run needs seven model
calls and the default limit of 4 stops it early. Start the GUI with
`MAX_LLM_CALLS=7` (`$env:MAX_LLM_CALLS = "7"` in PowerShell,
`export MAX_LLM_CALLS=7` in a POSIX shell); a limit of 10 leaves room for
requested changes. Its input is `feature_request`, and it pauses for review twice
(see its [README](../examples/teams/software_development/README.md)).

To make your own bundle, copy `examples/bundles/general`, rename the workflow
ids, and edit the prompts, agents and contracts; keep a sample output for each
contract in `SAMPLE_OUTPUTS` so Mock runs work.

## Layout

The views sit inside a three-zone shell (GUI2-T02, reworked in GUI3-T03 and GUI3-T04):

- **Left sidebar** (`nav`). On a desktop there is no top bar: the brand («Multi-Agent»,
  and «Test» when the server uses Mock) sits in the sidebar corner. Top to bottom in
  advanced mode (simple mode is shorter, see below):
  - «+ Nuevo chat» (the task box at `#new`, see Views);
  - a «Buscar» row that opens Ctrl+K (see Views);
  - the fixed rows: «Pendientes» (with the number that waits for you), «Proyectos» and
    «Apps y modelos», each with a small drawn icon;
  - «Más», which folds every other section: «Sesiones», «Ejecuciones», «Uso»,
    «Evaluación», «Equipos», «Planes», «Mapa» and «Ajustes», plus any extension view
    that declares no group. A section you pin in «Ajustes» moves from «Más» to the
    fixed rows. Each section appears once and keeps its own route, so nothing is removed;
  - the sessions of Claude, Codex and Copilot plus the framework runs, grouped by project:
    a session inside a registered project folder (its folder or one inside it; on Windows case does
    not count) takes that folder's registered name, other sessions the name of their folder; a run the
    project name of its run; a «Single session» launch the registered name of its folder, or «No project».
    In advanced mode the list header has
    «Actividades» (a toggle, `aria-pressed`, that lists open activities instead) and
    «Ver todas» (opens «Sesiones»). Each item has a status dot (working, paused, finished, error;
    each with its own shape, and also written as text for screen readers) and each group counts its items per app.
    A title takes up to two lines, here and on the page of a folder; the app and the time go below it (UX-T44).
    In simple mode (UX-T11) the list is read by project instead: «Proyectos» has one group per folder
    (its last three chats, then «Ver N más»; the «+» opens «New chat» on the folder button), and
    «Recientes» has the chats that sit in no folder (what advanced mode calls «No project»), with
    «Ver todo» (opens «Sesiones») at the end. There is no «Sesiones» header, no «Actividades» switch
    and no summary line. Every row opens its chat. The boards of the project extension are «Tableros»,
    folded at the bottom and shown only when there is a board;
  - a footer that stays at the bottom: the connection state, «Ajustes» (the gear) and
    «Ayuda» (the help-mode toggle).

  **Simple mode** (UX-T01a) keeps the bar short. Beside «Multi-Agent» there are a magnifier
  (icon only, «Buscar (Ctrl K)», it opens Ctrl+K) and the collapse control. The rows are «+ Nuevo chat»,
  «Pendientes», «Oficinas» and «Apps y modelos»; «Inicio» is never a row (UX-T06: the «Primeros pasos»
  card of «Nuevo chat» and the «?» menu reach it). There is no «Buscar» row and no «Más» (no button, note or list), and the body has
  no «Oficinas» section; the «Proyectos» section has a «+» that opens `#project`. The footer
  is one row: the limits chip («Límites de uso» and one small ring per app, UX-T35; with no
  figure it shows only its name), «Ajustes» (the gear) and «?», a menu (`aria-haspopup="menu"`)
  with «Guía rápida» and «Mostrar ayudas». The arrows, Home and End move in the menu, and
  Esc closes it and gives the focus back to «?». While the connection is fine it shows only
  its dot (the words stay for screen readers, `role="status"`); otherwise its text shows
  under the row. On a phone the top bar has the menu, the title, «Pendientes (n)» (a link to
  `#pending`, only while something waits) and the magnifier. What «Más» held is still
  reachable: «Sesiones» from «Ver todas»; «Uso» from the chip, then «Ver todo»;
  «Ajustes» from the footer; «Paquetes», «Tareas», «Plano» and «Trabajo a la vez» from
  «Ajustes › Más herramientas»; «Ayuda» and «Guía rápida» from the «?» menu. Every one
  is also in Ctrl+K and keeps its address.

  Each row of «Más herramientas» has a pin button beside its link (a toggle with its own name, for example
  «Pin Floor plan to the sidebar»). A pinned tool appears under «Pinned» in the sidebar, with its icon and name,
  in simple and advanced mode, at once and only once. It is the same choice as the «Barra lateral» block of
  advanced mode, so a pin made in one place shows in the other, and «Restablecer» releases it. Unpinning never
  removes the tool: it stays in «Más herramientas» and in Ctrl+K.

  In advanced mode, the first time, a short note under «Más» says: «Las demás secciones están en «Más».
  Puedes fijarlas en la barra.» It goes away with «Entendido» or when «Más» is opened, and
  the browser remembers that. Without storage it shows on every load and can be closed.

  The sidebar uses `/gui/api/sessions`, `/gui/api/runs`, `/gui/api/executors/launches` and
  `/gui/api/project-folders`; a read that fails keeps the rows it had; the work map (`#map`, below)
  shows projects, stages and tasks. `GET /gui/api/sessions/counts` returns totals per
  source and status for other clients. Session readers keep a bounded per-file index (up
  to 5,000 entries) and reuse source listings for 2 seconds, so a transcript that only
  grew is not read again.
- **Centre** (`main`): the view of the current route. In a session, consecutive tool calls
  and results fold into one block, "Trabajó N min · K herramientas", that opens to show
  them. While a session or a run is open, a thin bar over the content holds the
  «Contexto» button.
- **«Contexto» panel** (`aside`, formerly the right panel): Cambios, Subagentes, Tokens and
  Fuentes for the session or run open in the centre, plus the sections extensions
  register. The panel starts closed at every width. Its button (`aria-expanded`/
  `aria-controls`) is offered only while a session or a run is open; a dot beside it says
  that the closed panel has something to show. The aside stays in the DOM, hidden, when
  nothing is open. If you open it, the browser remembers that choice (`localStorage`). Each
  section body is a small component in `js/panel-slots.js`.
  - *Which cards are drawn.* Each card has a mode, set in «Ajustes»: «Automática»
    (drawn only when it has content), «Siempre» (drawn even when empty, with its «Sin …»
    text) or «Nunca». Something urgent, such as a held task or document alerts that wait
    for a decision, is drawn in every mode. A card that is not drawn stays mounted, so it
    keeps loading and feeding the dot. «Esperan tu decisión» starts in «Nunca».
  - Subagentes holds the subagents panel (Activos/Terminados tabs).
  - *Cambios*: the files the session changed (tool calls that write or edit),
    with the +/- lines only when the source counts them (the session readers do
    not yet, so it shows the number of edits and never an invented count); for a
    run, the files its results list (`files`, `changed_files` or `files_changed`).
  - *Tokens*: orchestrator against workers (the session and its subagents; for a
    run, the steps), the estimated cost and, for a run, the price evidence behind
    it (`GET /gui/api/runs/{id}/usage`, the same read-only data as
    `/api/v1/runs/{id}/usage`). A figure nobody reported reads «desconocido»,
    never 0; the apps report no prices, so their sessions have no cost estimate.
  - *Fuentes*: the working folder, files read, web pages (without query or
    fragment), searches and attachments of a session; the workflow, prompts,
    contracts and input names of a run. Paths and names only, never message text.

  The three sections share one loader per session or run that reads only
  `/gui/api` routes, page by page from a cursor, every 10 s (30 s for a session
  that is not active, 60 s for a finished run) and only while the panel is visible.

Below about 900 px the sidebar becomes a drawer opened by the «Menú» button (Esc or a
click outside closes it; so does choosing a route, also with Intro in Ctrl+K) and the
«Contexto» panel opens over the content from its button in the top bar (the same button,
Esc or a click outside closes it). A minimal bar keeps «Menú», the brand and
«Test». The «Test» badge («Prueba»; its title explains it) refers only to the framework's own models, which return
synthetic results. Codex, Copilot, Claude and agy still run as real apps and use their own quotas, so in
this mode the GUI reads Copilot's local quota cache and agy's `/usage` signal, and an activated app can be
offered for review once its session and quota are verified (GUI5-T44). The default settings used by tests
keep those machine reads off. Shared UI components in `js/ui/` provide status chips, progress bars, tabs, level
badges and `icon.js`, 24 inline SVG icons drawn in the page (decorative, with no icon
package and nothing from the network). Status text accompanies color; tabs support arrow
keys, Home and End, and progress indicators expose their values accessibly. The interface
uses a skip link, visible focus and 44 px touch targets. The look is neutral: the action
colour is near-black in the light theme and near-white in the dark one, buttons have no
border, and the five-step type scale is 12, 13, 15, 18 and 24 px, with weights up to 600. The theme follows
`prefers-color-scheme`; «Ajustes» can change the action colour (see Views).

**Help mode.** The «?» disclosures and the hints are hidden until asked for. «Ayuda» in
the sidebar footer, or F1, turns help mode on and off (the button has `aria-pressed`; in
simple mode it is «Mostrar ayudas» in the footer's «?» menu, a menu checkbox with `aria-checked`);
«Mostrar siempre los «?»» in «Ajustes» is the same switch. With the mode off, the «?»
beside each screen title, the ones in the approval cards and the one-line hint under a form
field stay visible. With it on, every explanation is shown as before. Each «?» still opens
its text, and the text stays in the page for `aria-describedby` either way. The choice is
remembered in the browser. If a browser does not let the page intercept F1, the button does
the same.
**Widths and breakpoints.** The GUI is checked at four reference widths: 360 and
390 px (phone), 768 px (tablet) and a desktop of 900 px or more. Every stylesheet
and extension uses the same two breakpoints and no others, written at the top of
`app.css`:
The help hint no longer appears over text boxes or on controls that have their own tooltip; inside menus and dialogs it appears beside the option.

| Breakpoint | Applies to | What changes |
| --- | --- | --- |
| `max-width: 899.98px` | tablet and phone | The sidebar becomes a drawer, the «Contexto» panel opens over the content, grids fall to one column, and «Ejecuciones» shows the list and the selected run one after the other. |
| `max-width: 599.98px` | phone | The content padding shrinks, the bar over the content keeps its sides, and a run that waits for a person gets a fixed action bar. |

Grid and flex children can shrink (`min-width: 0`), controls keep the 44 px touch
height (`--target`), and `pre` blocks and wide tables scroll inside themselves, so
the page does not scroll sideways at any reference width. `tests/test_gui_rwd.py`
checks these rules statically, one test per view.

**Trying a width on the PC.** The GUI only listens on `127.0.0.1` (see
[Security model](#security-model)), so a phone on the network cannot open it: the
narrow layouts are for a narrow window on the same PC. Make the browser window
narrow, or open the developer tools (F12) and turn on the device toolbar
(Ctrl+Shift+M in Edge and Chrome), then set the width to 360, 390 or 768 and
reload. Nothing has to be installed.

## Views

**Nuevo chat** (`#new`) is a guided chat (GUI2-T03). It greets with "¿Qué
quieres hacer?" and three starters (Trabajar en un workflow, Continuar una
ejecución, Ayuda), also available as the commands `/workflow`, `/continuar` and
`/ayuda` in the writing box. Free text proposes workflows as cards (name,
description, origin). A model reads the text (GUI2-T17): the server sends it,
with the declared workflows and their inputs, to the configured provider
(the one chosen in Apps and models, or `GUI_NEW_SESSION_MODEL`, default `local_default`; Mock answers from a fixture,
so the result is deterministic) and checks the answer against those workflows
and inputs. A valid proposal shows one card marked "Propuesto por: un modelo",
and choosing it prefills the inputs it filled; the summary still waits for
**Lanzar**. A cloud model asks for explicit confirmation before any text is sent
to it, regardless of `EGRESS_DEFAULT`. Declining uses word matching without a
model call. Each interpretation call records provider usage and estimated cost,
including failed calls. Configured budget alerts apply to these calls; a budget
set to Cut prevents a call that would go over the amount, or while its cost or
the cost of earlier calls is not known, and leaves word matching available; the
chat says whether a higher amount helps or only Warn does. The text enters the
prompt as untrusted data,
and the egress policy
of the framework (`EGRESS_DEFAULT`) applies to the outgoing prompt. With no
model, an error, a refused prompt, `GUI_NEW_SESSION_INTERPRET=false` or an
answer that does not fit, the chat compares the words with the names and
descriptions of the workflows instead, as before, and says so. After choosing a
workflow the chat asks its inputs one at a time ("Pregunta N de M", with the
label, description and example; the project name comes last, and the optional
extra-context inputs are left to the form). A summary card shows the answers and
the rendered prompts with **Lanzar**, **Editar** and **Ver como formulario**;
nothing is created until **Lanzar**, which posts to the same
`POST /gui/api/runs` as the form (the real-model confirmation of a non-Mock
server is kept). The writing box accepts an answer with **Enviar** (Enter sends;
Shift+Enter adds a line); starter and choice chips are options for the chat.
Before launch, the summary can override mode, profile, level, model and effort
where the preview exposes choices; `POST /gui/api/runs/preview` validates these
preferences without creating or executing a run. The orchestrator flow launches
framework workflows; only «Sesión única» can launch an executor task (Claude, Codex,
Copilot or agy), and only after the confirmation described below. "Ver como formulario"
opens the create-run form with the same workflow and answers. The conversation
model is pure (`js/new-session-model.js`) and is tested with Node. The proposal comes from
`POST /gui/api/new-session/interpret` (`{"text"}`; it answers `source` `model` with a
`proposal`, or `source` `keywords` with a `reason`) and creates nothing.

**Using an office.** Choose an office in the selector above the «Nuevo chat» box, or select «Pedirle un trabajo» on its card. It opens like a chat (`#new/office/<id>`): its name, «Modo de prueba» when it applies, one button per area and the box at the bottom. The box sends nothing until the areas are loaded; if they cannot be read, «Reintentar» reads them again and your text stays in the box. Selecting an area, or writing only its name, just chooses it; it stays as a tag in the box and your text is kept. If you write without choosing, the coordinator says which area takes the request and why, or asks «¿Quién lo prepara?»; the name of an area answers it, and anything else you write is added to the request. Your text fills the first required text input and the project takes the name of the office. With the summary open, a new text is always added to the request, also when it mentions the work of another area; a plain «ok» only reminds you to select «Empezar», a plain «no» or «cancela» changes nothing, and another area (selected or named) takes the same request. If you refuse the area («Pedidos no»), the coordinator asks again who prepares it. The last answer is also shown right above the box. For a different request, press «Chat limpio» («Fresh chat») beside the title, or type `/clear`. Nothing runs until you select «Empezar», which waits while the box has text you have not sent. «+» holds the office selector, the list of areas and, before the first message, «Seguir un trabajo» and «Ayuda». An office shows no project folder; its runs are linked to one only when the chosen folder was already linked to that office. «Pedir a esta área» opens `#new/office/<id>/<area>`, where only that area is offered (OFA-T17).

**Privacy of an office.** The office label shows its highest data level. If any area is not Normal, this flow
offers no cloud models or cloud executors. If the office is no longer installed, the
GUI says so and returns to `#new`. An office plan fallback explains why the default
plan was prepared. Each office card opens **Privacy**, where the whole-office
local-only setting, each area's level and the separate cloud permission are shown
with their source. Raising privacy and revoking cloud permission apply immediately;
lowering a level and granting cloud permission require the one-use approval, and that
question opens beside the control you used, with the focus (OFA-T24). Sensitive
and local-only areas never use the cloud, even when permission is stored. The panel
always shows the fixed privacy note and does not authorize destinations. In simple
mode, a cloud request for an area without a level asks once whether to save Normal,
Sensitive or Local only, then retries once; a repeated error is shown without asking
again. Advanced mode links the error to the Privacy view instead.

In «Nuevo chat», an office installed from a folder shows an update notice when that folder changed. «Actualizar oficina» opens the install card with the area and file changes, and nothing is installed until the person approves it there. The folder path stays local and is never exported. Typing a folder path is advanced-only; `.zip` import and export work in both modes.

**One task box.** «Nuevo chat» starts from a single box (`js/new-session.js`): the task
text and, in one row of 44 px controls, «＋», «Modelo» and «Enviar»; «Proyecto» is in the «＋»
menu, and the office selector (when an office is installed) and «Modo» sit in a context row above the box.
The same box serves the three flows. **Modo** is a selector: **Orquestador** is the guided
flow above (bundle, workflow, team and plan) and **Sesión única** is one task answered by
one model or one executor, with no workflow to pick. The mode is remembered in the browser;
with nothing stored, or with storage blocked, it is «Orquestador». There is no screen that
asks how to start. **«＋»** opens a menu with **Usar un ejecutor**, **Ver como
formulario** and, when there are recent projects, **Proyecto**; Esc closes it and the focus returns to «＋». **Modelo** lists the connected
models and ends in «Conectar otro… (N sin conectar)», which opens «Apps y modelos».
**Proyecto** lists the names of recent runs (`GET /gui/api/runs?limit=50`); in the executor
flow it is disabled («No aplica al ejecutor»), because the launch contract takes no
project. When a project came from this selector, the guided flow does not ask for it again;
a project that only the model proposed is still checked in the summary. Limit notices sit
under the box, and «Estado de Gemini y Copilot» shows only in «Sesión única». Nothing is
created until a launch button is pressed, and each mode keeps its own confirmation.
The «＋» menu closes with a click outside, when typing, and when focus leaves it.

"Single session with executor": the pill opens a list of the apps on your PC. The chosen app comes first with a check mark, and each row shows its model and effort in gray and its quota as "X % used (Y % left)". Click a row (or use the right arrow or Enter) to open its models under it, with a check mark on the chosen one. The effort is a separate list beside the apps; on a phone it stays at the bottom of the menu. The button shows the model and its level. "View usage >" opens Usage. Codex shows the models and levels that your installed Codex lists (`ultra` only on the models that have it); Claude offers low, medium, high, xhigh and max; Copilot offers low, medium and high. A model can still refuse one when it runs.
**One effort for everything (UX-T33).** You choose the effort once (Low, Normal, High, Extra, Max or Ultra; it starts at Normal) and it is used with every app and model, in the chat, in the work of an office and when an app prepares or reviews the draft of an office, until you change it. This browser remembers it. The list only shows the levels of the chosen model. A model without your level uses the nearest lower one, or its lowest one when none is lower, and a line under the list says so («This model goes up to High.»); your choice comes back with the next model that has it. Picking a level changes it for everything. A model that does not let you choose says that it uses its own, and nothing is sent. agy keeps the level inside the name of its model, so the page shows each model once and puts the level in the name when it launches. Ultra splits the work and uses much more quota. In a chat that already started, the level stays the one it runs with; to change it, pick another model or level and the card of «Switch app or model» opens with its own effort list. A heavy level gives an office more time: twice as long with Extra and three times with Max or Ultra. The server applies the same rule again and puts the level in what your click approves. The automatic mode of the Coordinator and the review rounds keep their own effort.
When the app has not been seen to accept some of them, one line under the levels says that they are tried the first time you use them (UX-T34). A level the app refused with the chosen model is not offered, and a note says so; if it was yours, the model uses the nearest one, as above.
In the executor panel, models the app has not confirmed yet appear in their own group, "Not checked yet: this app has not confirmed these models". Apps with their own model list (not agy) also have an "Other model…" field: type a name (letters, digits and `. _ : @ / + -`, up to 80 characters) and press "Use" (Enter does the same); the name is only chosen, nothing is launched. A name the app refused in its current version is not offered; the panel says "{app} refused the model {model} in this version." and does not let you launch it.
**CLI recipes in New chat (advanced mode).** A command-line app you added in Apps and activated shows up at the end of the app menu of the chat, under the name you gave it, with its models and effort levels (levels marked «unchecked» follow the same rule as the other apps). It is chosen like any other app, and each send is a new launch, because a recipe cannot continue a session. The send keeps its usual approval: the GUI token, the confirmation card and the folder write permission. A recipe that is off, paused, changed or not valid is not offered and is refused if launched. A recipe is never chosen automatically, never receives a task held by a usage limit (the decision card does not offer it), and cannot be launched from the API or the command line. A chat that is reopened later shows the recipe's name, or its id if the recipe was removed. When the program reports no token usage, the chat shows only the time, and no quota is shown. Simple mode does not list recipes.
**Folder warnings.** On a phone (under 600 px) the folder warnings start folded into one line ("N folder warnings: ..."); tapping the line opens them. On a desktop they start open. What the person opens or closes is kept while they stay on the screen.
**Connected models and executors.** In the orchestrator flow the **Modelo** selector
(`js/model-picker.js`, `model-picker-model.js`) lists the connected models (Gemini, OpenAI,
Ollama); the executors (Claude, Codex, Copilot, agy) are reached from «＋» › **Usar un
ejecutor**. Under the selector, the chosen model shows the time it was checked and its
quota. A row that is not connected folds under «Sin conectar (n)» and says the one step
it lacks: «Falta instalarlo»,
«Falta iniciar sesión», «Falta configurar la clave», «Falta habilitarlo», or a reason
such as «No responde» or «La cuota está en pausa». Choosing a row only marks it: it
launches nothing and does not change the workflow's routing.

*How «connected» is decided.* The picker reads `GET /gui/api/connections`
(`multiagent/services/connections.py`), which spends no model. It reuses what the
framework already knows: whether the program is installed and its version, the
signed-in state that each app reports without generating, whether the key setting is
set (the value is never returned), the executor's enabled and paused state, the usage
plan and, for Ollama, its health probe. The answer is cached, except the quota: while the
server stays open it is read again when it is more than five minutes old, and when
the reset of a limit has passed (USO-T18), so opening the menu shows the app as usable
again. If a reading that began before the reset is still running, the answer waits for it
and makes one more reading, inside the same 12 seconds for all the apps (CI-T17). That
reading may be the answer that the usage service keeps for a short time (60 seconds, 180
for Claude): it is enough, because a limit whose reset has passed no longer counts. Copilot
is the exception: its kept answer still says that nothing is left, so it can take one
minute more. Otherwise, after a limit has ended an app is asked at most once a minute. An app that was not measured is never searched for by this. If the read fails,
**Reintentar** asks again, and `POST /gui/api/connections/{id}/check` re-checks one row.
A row is selectable only when it is enabled and has no reason. The same facts come from
`multiagent connections [--check ID]` and `GET /api/v1/connections`.

*What the picker cannot know.* No session is checked by calling a model. Copilot's
session counts as signed in only while its local quota cache of the current month is
valid; without a valid cache its row keeps «No se puede comprobar la sesión sin gastar
cuota» (`session_unverifiable`) and it is not selectable. A Gemini key is not tried:
Gemini is selectable when its key is set and shows «Sin comprobar» until a real message
proves it. agy has no session check besides its `/usage` quota reading. See
[Limits, «Sin comprobar» and Copilot's cache](#limits-sin-comprobar-and-copilots-cache).

*The step that is missing.* Each row names one step: install the program, sign in,
configure the key in `.local/.env`, or enable it. The picker only tells; it installs
nothing and signs in to nothing. `multiagent setup install <app>` and
`multiagent setup login <app>` open a console on this PC for the person to run the
command. **Conectar otro**, under the picker, links to «Apps y modelos» (below),
where the same step can be done; the link is drawn only when that view is loaded.
Enabling an executor is also the person's step: an executor starts disabled,
and agy needs two things done on this PC, its declaration in `catalog/models.yaml` and
the third-party notice in `.local/.env` (see [`EXECUTORS.md`](EXECUTORS.md#antigravity-agy-supervised)).
The GUI shows agy's notice but never accepts it for the person.

**Sesión única with a model.** The task is a text box. The model choices are the
connected providers' models that the `answer` step of `ask_once` admits. That workflow
is in the general bundle and has one step and one model call; the model goes in the
step's `routing_preferences`, and the server validates it. A provider with no admitted
model, or one that is not connected, is listed with its reason. The catalog of the
general bundle declares `local_default` (Ollama) and `cloud_fast` (Gemini), so this mode
needs Ollama running or Gemini connected; choosing the cloud model needs the cloud
confirmation (`422 cloud_confirmation_required` without it). **Revisar y lanzar** shows the routing preview, and **Lanzar** creates the run
through `POST /gui/api/runs` with an idempotency key (a server that is not Mock also
asks for the real-model confirmation). The run keeps its usage records, budgets and
egress policy, and the column follows it at `#new/run/<run id>` like any other run.

**Home page (simple mode).** Under the message box and its "Where" line the page shows three suggestions (the first three starters). Pressing one writes its text in the box and sends nothing; on the Coordinator's welcome screen, sending that text unchanged runs the starter (workflows, continue a run, help) as the plus menu did, and edited text is an ordinary message. On a phone (narrower than 768 px) the three newest chats follow as rows that open their chat. Recent folders, the chosen folder's sessions and recent conversations are folded into one closed "Pick up something recent". The plus menu no longer lists the suggestions in simple mode; advanced mode keeps the lists and the suggestions where they were.

**Sesión única with an executor.** **Usar un ejecutor**, in the «＋» menu of the box, lists the four executors with
the reason each one is not available, their remaining quota and, for agy, its notice.
The models and efforts come from `GET /gui/api/composer/executors`. The «Where» line
shows what the send approves: app, model, effort, quota and folder. The arrow or Enter
launches with that. The confirmation card (**Aprobar y lanzar**) appears only when the
task can edit the folder, a quota window is nearly used up (90 % or more) or the app
brings a quota warning (agy's 15 % floor), and it lists each reason. On a send, the box
empties and the text moves to the bubble; if the launch is refused, the text returns to
the box. Copilot is selectable only with a valid quota cache (see
above), and always needs a model. The server
(`POST /gui/api/executors/launch`, with the token) refuses a request that lacks
`"confirmed": true` (409 `confirmation_required`), creates a task and calls the same
executor service as the API, with its checks: a disabled executor (`executor_disabled`),
Copilot without a model (`model_required`), and agy's switch, notice, quota floors and
single running launch. A refused launch cancels the task it created, and the refusal
and its reason are shown. While the app works, the chat is the tracking: under the person's message, the
app's bubble says «Working · 3 min 12 s» (the page names the launch with `launch_ref`
and reads `GET /gui/api/executors/launch/{task_id}` every 4 s, also while the launch
request is still open), then «Done · <time> · <tokens>» or the failure, and the answer
follows as another bubble. In advanced mode the card under the chat shows the state,
the last attempt, its notes and evidence, and, under «Technical details», a link to
the recorded session in «Sesiones»; in simple mode the failed run keeps its status and
last-attempt lines as a small bubble and the card only folds the raw values. Running the executor spends that app's quota; the framework does not read
or change the app's own settings.

While an executor chat is working, the app's bubble can say what the app is doing now: «Working · Reading files · 12 k tokens · 3 min 12 s». The step comes from the launch status field `progress` (the last `executor.progress` of the running attempt: `{step, tokens_in, tokens_out, at}`, or `null`), and it is shown only while that event is under a minute old. Steps are plain names of a closed list (Reading files, or «Reading your message» when the chat has no folder, UX-T34; Editing, Running a command, Searching, Thinking, Writing the answer, Waiting for your approval); an unknown step, no progress or an old one leaves the line as «Working · 3 min 12 s». An approval request or a stalled run always wins over the step. The tokens are the sum of input and output so far, in the same format as the «Done» line. A screen reader hears the line again only when the step changes: the tokens and the clock are hidden from it. The line never holds a path, a command or any text the app printed.

From the click, the address becomes the chat's own, `#new/exec/<task id>`, set with `history.replaceState`: no `hashchange`, and the chat does not move. A reload, Back or Forward to that address opens the same chat. It reads `GET /gui/api/executors/launch/{task_id}` once, then every 4 s until the task ends, and shows the person's text, the app's status bubble and the answer. The chat's heading is the launch's title; a chat that goes on from another one has the title of the first (UX-T36). The pill (model · effort of the launch; its title also names the app) opens the app switch when the chat is eligible; it remains read-only for reviewer and analysis chats, and is hidden when the task has no routing. The box takes the next message once the app has ended (see below; while it works the box waits, with «Stop» in the place of «↑»), and «Fresh chat», beside the title, goes back to `#new`. Going to `#new` (the sidebar's «Nuevo chat», a link or Back) from a live chat gives a clean composer, with the text you had left there without sending, if any; a run that is still going keeps running on the server. An address that is not a launch (`gui-executor-…`), or a launch that does not exist, shows «This chat was not found.» with a link to `#new`.

If the connection drops during an approved first send (GUI5-T73), the chat reads the named task. It checks once more after four seconds when the first read is 404. A task that exists opens in this chat. Two 404s restore the message and show the send error; a retry keeps the same launch name, so a late task cannot start twice. When that retry finds the first message already sent, the chat opens it with its own app and folder; a changed text stays in the box, and a line says it was not sent. If status cannot be read, the message remains visible and sending is blocked until «Check again», or the chat's own read every 4 s, finds the task. That button only reads. For a follow-up, the chat checks whether the turn or attempt was recorded, with one delayed read if needed. A recorded turn stays in the chat even when the app has not started yet. A connection that drops before the approved request started nothing, so the text goes back to the box at once. A failed human click is handled as a refusal and does not trigger these reads.

**The app chat as a chat (GUI5-T45).** In an app chat the message box stays at the bottom after launch. It starts at about two lines, grows with the text and scrolls inside at its height limit; «Expand» appears only for longer text. Report paths are links that open the in-app viewer. After an app starts, its app, model and effort chip opens a selector for a linked chat in the same folder, with a visible context card before sending. The folder menu keeps its previous list while it refreshes, and the app chat shows no test-model or no-cost copy. The folder editing notice keeps both choices visible on the right in a distinct, high-contrast box; «Let agents edit» still needs the existing human confirmation before write access is granted.

**Who speaks and about what (GUI5-T52).** In an app chat, each message of the app has a thin rail in that app's color (Codex, Copilot, Claude and agy have their own; other apps share a neutral one), and the app's name shows on its own line above the first message of each run; your messages have neither. A heading marks a new section: «Review of <title>» for the review and the author's analysis, and «Requested changes» from the first round of a review chain on. A question written before the review stays in the work section. Once the chat has more than one section, a sticky «Reading: …» line under the top bar names the section at the top of the screen and follows the headings as you scroll; screen readers skip it, since the headings already announce the sections. The review's folded line shows its verdict as a labeled tag: Ready in green, Needs changes in amber, Blocked in red. No other chat element uses those colors as decoration; a failed run keeps its red error text. In simple mode the folded line and the chain lines name the reviewer's app without its model unless you asked to see models. The app colors are theme variables in `app.css`, with a light and a dark set, each at 3:1 contrast or more.

**Context in this chat (GUI5-T55).** Under the heading of an app chat, from its first turn on (as soon as the launch can be read, GUI5-T68), a folded card «Context in this chat» names the apps this chat used: the app that works and, in a review, the reviewer and the author's analysis (the analysis runs with the author's app, as the chain's plan says). Each app is one row, in its color rail, with its roles and what each one does now in a closed list of words: planned, in progress, waiting, finished, stopped. A step that has not started yet is «planned», never «in progress»; a stopped chain marks what was left as stopped. A chain that waits for your answer to a quota warning has not stopped: the step of the warning is «waiting» and the ones after it are «planned» (GUI5-T60). The closed card's line says which app is working now. The card names no model and no task id in either mode, and an app the chat never used is not listed. Closed, it reads nothing; each opening reads `GET /gui/api/connections` once and shows each app's quota as measured, with the age of that measurement («Measured 3 hours ago»). The age comes from the row's `quota.observed_at`, the time of the usage reading itself (`source.observed_at` of the usage plans; `null` when the reading has none), never from `checked_at`, which is when the row was built. A reading older than 30 minutes, or one without a time, adds «it may be out of date»; an app without a measured figure shows «Not available», never 0 %. A failed read says so in the card and leaves the chat as it was. The card launches, tests and switches nothing and has no decision of its own: accepting, asking for a review and stopping stay in the chat. It is not the «Contexto» panel above, which shows the changes, subagents, tokens and sources of the open session.

**Following up in the same chat.** When the task reaches `submitted` (also in a chat opened again from its address), the box comes back with «Type to continue with {app}…», up to 500 characters (a counter shows from 400), and a link «For a longer message, start a new chat in this folder» that goes to `#new`. A send posts `POST /gui/api/executors/launch` with `follow_up_of` (the task) and the text; the app, model and effort are the chat's, and it names no folder or launch. It asks the same confirmation as the first send (a folder the task can edit, a quota near its limit, an app warning), read for the task's own folder and app. The text moves to the person's bubble, the box empties, and the app's bubble goes back to «Working · time» (the same 4 s read). The chat draws the `turns` of `GET /gui/api/executors/launch/{task_id}` in order: the person's bubbles and, for each attempt, the app's answer with the report card; a status without `turns` is drawn as before, with one text and one answer. The row on the left is the same one (`#new/exec/<task id>`) and its dot reads «working» while the follow-up runs. If the app cannot resume that session (409 `resume_unavailable`), the chat says why in plain words (`session_open_in_app`: you opened it in the app a moment ago; `no_stored_session` and `session_retired`: the app no longer has it) and offers «Continue in a new session», which posts the same text with `follow_up_mode: "new_session"` only when the person clicks it. After a reload the text is still in the chat (the server saved it as the last turn of the task, which waits in `needs_changes`), and the chat says «Your message is saved, but the app has not continued this session yet.» with the same button. `follow_up_busy` says the app is still working and gives the text back to the box; `follow_up_not_ready` says the chat cannot be continued and leaves «Fresh chat». A switch of app or model creates a linked chat after the person reviews and sends its exact text. Reviewer and analysis chats keep a read-only pill.

**When an app asks something (EXA-T24, EXA-T25, GUI5-T79, GUI5-T80).** The result of a chat task can bring up to four questions, each with options and a recommendation. They appear under the app's answer, one at a time, with **Back**, **Skip** and a place for your own answer; at the end you review everything and send it as one message to the same app, by the rules of any follow-up (one approval at most, up to 500 characters). **Answer with a message** leaves the cards and lets you write freely. Until you answer, the chat does not offer to accept the answer or to ask for a review, and a review chain stops when its author asks something. If the chat cannot check whether there are questions, it says so, keeps trying, and still lets you write. If the app cannot go on with that conversation, your message is marked as not sent and you can start another one with the same app, which takes your request and your answers. Reloading keeps the questions but may lose what you had chosen. A small defect in a question (a long title, plain-text options) is repaired; one that cannot be repaired is left out and the rest of the result is kept. In the job of an office the questions work in another way, explained below (OFA-T27).

**A fresh chat (GUI5-T62, UX-T34).** To start again with the same app, press «Fresh chat», beside the title of the chat, or type `/clear` or `/limpiar` alone in the box: as soon as you write `/`, a line above the box offers the command. It is the same button and the same command in the chat of an app, of the coordinator, of a model and of an office. Neither is ever sent to the app, not even while a review waits for an answer; with more text after it (`/clear the table`), it is an ordinary message. The new chat keeps the app, model and project folder of the old one, also when it was opened again from its address, and uses the effort you last chose (UX-T33); «Fresh chat» also takes the text you had not sent, in the box or in the open card to go on with another app (GUI5-T82), but never the beginning of a command, such as `/` or `/cl` (UX-T36). A notice says that the previous chat is still saved, links to it, and says so when its app is still working: nothing is stopped, a review included, and you can write and send at once: what you write as soon as the empty chat shows stays in the box (GUI5-T74). The notice goes with your next message, or when you go somewhere else. While the app works the box takes no text, so the button is the way. On a screen with no chat yet, `/clear` only empties the box. With the coordinator and in an office, the button and the command only empty the conversation on the screen: work already started goes on. The folder is looked up again in your list: until it is read, or when it is no longer there or cannot be reached, the «Folder» row says why and nothing is sent until you choose another folder or «Work without a folder»; a chat without a folder starts without one. The next message asks for the same confirmation as any launch.

**What you wrote and did not send (UX-T34).** Each box keeps its own text while you look at another section: the box of a new chat, the one of each chat with an app, the one of each office and the first message of a conversation with an own agent. It waits in the memory of the page: nothing is saved on the computer or sent, and a reload forgets it. It is in the box as soon as the box shows, before the page has read the folder or the app (UX-T36). A message that was sent does not come back, and neither does a command you only began to write.

**Writing again after «Stop» or a failure (UX-T34).** A chat whose app was stopped says «Stopped», and its box stays open, as it does after a run that failed or a result you accepted. Your next message goes on with the same app, model and effort in a linked chat that receives the whole conversation, with the earlier chats it came from (UX-T36), so you do not have to repeat anything; when all of it is too long, it receives a summary with the key points. It is the same request as a switch of app (below). It is still the same conversation (UX-T36): the linked chat keeps the title of the first one, shows the messages of the chats before it above yours, in the same thread (UX-T43, below), and all of them are one row in the lists. When something has to be asked first (little quota, a folder it can edit, a chat that cannot be read), the card of the switch opens with your message and sends nothing until you press its button.

**Switching app or model in the same chat (GUI5-T64).** To go on with another app, or with another model of the same app, choose it in the pill of the chat; it works in simple and advanced mode, also in a chat opened again from its address, and the buttons of a limit notice open the same menu. Choosing sends nothing: it opens a card in the chat, with the focus on its title, and the box below waits until the card is sent or closed. The card always says that the new app or model does not remember the earlier chat and only receives what you see. You choose what it receives: «A summary» (the key points, which you can correct), «The full conversation» (read-only) or «Nothing»; each one has its rough size in tokens, one is recommended, and one that cannot be used says why. Your message is required, and «This is what it will receive» shows the exact text: your message and, below it, the context. Possible keys are covered before the text reaches the page, and the card says how many. The card also shows the quota of the new app with the age of its measurement, the chat's own folder with its permission as they are now, the effort of its model, which you can change there, the model (in simple mode, only when the model is what changes) and the same reasons as «Confirm this launch». In advanced mode, «Ask {app} for a better summary» writes the request in the box and sends nothing.

The card reads `GET /gui/api/executors/launch/{task_id}/context` for the chosen app and model, the project folders and the connections. «Send to {app}» is the only button that sends. With a summary or the full conversation, it is one `POST /gui/api/executors/launch`, through the click check of a launch (SEC-T09): your message is the task, the context goes beside it in `previous_chat` (GUI5-T67), and the server checks the old chat and makes the link between both when it makes the new task. With «Nothing», `POST …/continue-link` saves the link first and the launch follows. In both cases the new task has the same folder, and the page moves to the new chat as soon as its app works, without waiting for it to end. The old chat stays as it was: its result is not accepted and nothing in it is deleted. If the old app was waiting for its quota, the card asks what it should do: with «Stop waiting», the marked option, `POST …/stop-waiting` runs once, and only after the new app works; with «Keep waiting» it is not called. If you go somewhere else meanwhile, your screen does not change and the wait still closes when the new app works. If the new chat first needs your approval for a sensitive text, it opens to ask for it and the old wait stays.

You cannot switch while the app works or while a review is in progress or waits for your answer to a quota warning: the pill says why and, for a review, offers «Stop». The chat of a reviewer or of an analysis never offers it. If something fails, the card stays with your message, your corrected summary and your choice: when the link or the context cannot be saved, nothing is launched; when the chat changed meanwhile, or its app started to work, «Read the chat again» updates the card; when the launch is refused, the card says why and another try is a new launch. If the connection is lost while it is being sent, the page asks for the new task, and once more 4 seconds later (GUI5-T67, as the first send of a chat does since GUI5-T73): if it exists, its chat opens. If it does not, the card comes back with everything you wrote, and the next try uses the same launch name, so an app never works twice on it; if the first message had arrived after all, its chat opens and a message you changed meanwhile waits there in the box. With «Nothing», a changed message takes a new name, after the page looks for the first one again. When the page cannot ask, the card stays locked and «Check again» asks without sending anything. A chat that cannot be read can still be left with «Nothing». A folder that is no longer in your list, or cannot be read, keeps the button off. Closing the card (Esc or «Stay with {app}») gives its message back to the box; one that does not fit there, or would replace other text of yours, waits for the next card of this chat. If the old wait could not be closed, the new chat says so once.

**Two linked chats (GUI5-T65).** The new chat opens with «Before, with {app} · N messages», a folded block with the earlier chat, when another app goes on. If that chat came from an older one, the older one has its block above. Two or more older chats share one closed block, «Earlier in this conversation · N chats», with the block of each one inside, the oldest first; each says its number and how that chat began. Closed, a block reads nothing; the first time you open it, it reads `GET /gui/api/executors/launch/{task_id}` of the old chat once and shows its messages, read-only, with a link to it. The rounds of changes that a review asked for appear as notes («Round 1 of 2 of changes…»), never as something you wrote. If the old chat cannot be read, the block says so and the new chat works as usual; opening it again tries again. Below it, a heading says who continues and what it received («Now {app} continues · received a summary»), and «See what was sent» shows that exact context, which the page reads from `GET …/launch/{task_id}/sent-context` the first time you open it; with «Nothing» there is no button. The heading says «the full conversation» only when everything since the first chat went; if not, it says «the previous chat, but not everything before it». If the old app was waiting for its quota, a line says whether it stopped waiting or still waits. Your own bubble shows only your message. In simple mode no model is named; advanced mode adds the model, the rough size of the context in tokens and the first 8 characters of the SHA-256 of the text sent.

**The same app goes on (UX-T43).** When you stop an answer, or it fails, and you write again, the chats are one thread: the messages of the earlier ones are ordinary messages above yours, with no box around them and no scroll of their own. A line says where an answer ended without coming: «Answer stopped», «Answer failed» or «No answer» with the reason; when the record does not say, there is no line. The line comes from the attempts of each chat (`task.attempts` of `GET /gui/api/executors/launch/{task_id}`) and stands in its place by date. Between two chats, a line says when the app received only a summary, or the previous chat but not everything before it, and «What {app} received», folded, has «See what was sent» and «See the previous chat». The page still opens where the newest chat begins. It reads the five chats before it; the older ones wait behind «See earlier messages» and are read when you press it. A chat that cannot be read says so and offers «Read the chat again». The rule compares the app of each chat and names none, so it is the same for a recipe. A chat of another app before them keeps its folded block and its heading. Another window that is already open shows the change when it is reloaded.

The old chat says «This chat continued with {app}.» with a link to the newest chat that came from it, and you can still write in it and decide on its result. A chat can be both at once. The heading of a chat that goes on from another one is the title of the first chat. When you went on more than once from the same chat, only the newest way on is the same conversation: any other one keeps its own title, and still shows the chat before it. A chat that received «Nothing» also has its own title. The links between the chats and the title of the first one come from `GET /gui/api/executors/launch-links`, so both are the same after a reload or when the GUI starts again. The page reads the links when a chat opens, when its first attempt starts (before that the server gives no link for a chat that received «Nothing») and when it hears that another chat was launched; no timer is added, and a failed read changes nothing on the screen. Accepting, asking for a review and stopping always act on the chat you have open.

**What travels when you switch (GUI5-T66).** The new app starts with an empty memory. It knows only what the card shows, and you choose what goes with your message:

| Option | What the new app receives | When it helps |
| --- | --- | --- |
| «A summary» | Your message and the key points: the beginning of what this chat had received from an earlier one, the first request, your last messages, the last answer, its decisions and risks, and the names of the changed files. At most 2,500 characters before you correct it | Most switches |
| «The full conversation» | Your message, what this chat had received from the earlier ones, and its own messages and answers, with possible keys covered. You cannot edit it | A short chat; it is the marked option when it costs about the same as the summary |
| «Nothing» | Only your message, in the same folder | A new subject, or a chat that cannot be read |

- **What «the full conversation» means.** It is your messages and the answers: first what this chat had received from the chats before it, the oldest first, and then its own (UX-T36). It goes back to the last chat that received «Nothing», and a chat that had received only a summary passes on that summary. The internal memory of the previous app never goes with it: the files it read, the commands it ran and what they printed stay in that app's own session. If the new app needs a file, it has to read it again in the folder.
- **What stays out of the earlier chats.** Each earlier chat is asked, like this one, whether the new app may receive its data: one that may not travel is left out, and so is a text that can no longer be read. The card then says «Not everything from the chats before this one will be sent.»
- **The size.** The tokens next to each option are an estimate made from the number of characters, for the context alone. What the app spends in the end also depends on your message, its own instructions and the files it reads.
- **The limit.** Your message can have 4,000 characters and the context 24,000, each with its own count (GUI5-T67). When the full conversation, with the earlier chats, is longer, its option is off and says why. When your message or a corrected summary is too long, the card says which one and by how much: nothing is cut, and nothing is sent until both fit. An empty summary is not sent either: write it, or choose «Nothing». The page takes the 24,000 from `previous_chat_max` in the answer of `…/context`; with an older server that does not give it, the message and the context share 4,000 characters, as before.
- **Emptying is not switching.** `/clear` keeps the app and starts with no context and no link between the chats. A switch keeps the folder and links them.
- **Keys.** Possible keys of the earlier chat are covered before the text reaches the page, and the card says so. A key that you write in your own message is not covered: the new chat opens and waits, and its app is not called until you approve that send in «Approvals» (see [The secret gate before a launch](EXECUTORS.md#the-secret-gate-before-a-launch)).
- **While the new chat waits.** Your message travels apart from the context, so your bubble shows only your message also while the new chat waits for that approval, and the chat already says which app it is for. After a reload in the short time before that app starts, it may say «Another app»: the server does not know the app yet.

**Accepting the result from the chat.** Under an answer whose task is `submitted` and waits for review, the chat says «The app finished. Do you accept it?» with **Accept** (in simple mode, **Accept** is an entry of the «＋» menu and the box suggests the answer; see «Answering by writing» below). The button asks once, as «Tasks» does (the task closes and this cannot be undone). Only «Yes, accept» calls the server: it reads the task (`GET /gui/api/tasks/{task_id}`) and where its review is (the launch status), and posts `POST /gui/api/tasks/{task_id}/review` with `action: "accept"` and the `expected_revision` it just read. A 409 (the task changed meanwhile) says so and reads the task again, with no second post until another click. After it, the line says «Accepted» and the button is gone. While a review by another app works, or waits for your answer to a quota warning, no screen accepts the work (GUI5-T71): if it was asked for in another tab, the click sends nothing, the chat shows that review and says why, and the server refuses it too (409 `review_in_progress`), also from «Tasks» and from a project, which say that another app is reviewing the work and, when it is a launch of this page, link to its chat (GUI5-T74). A review that ended or stopped blocks nothing and «Stop» always opens the way, also when the reviewer still shows as running because its program was closed; and the review of an earlier attempt does not decide on the new result, which is accepted as one with no review. Asking for changes stays in the box above (following up in the same chat).

**Review by another app.** When an app's result waits for your decision, «Ask another app to review» opens a small panel under the answer (in simple mode, from the «＋» menu). It offers every active app and model except the author's own app and model, and proposes the first active app other than the author's, in the order of «Apps»; if there is none, the same app with another model, and with no reviewer at all a line links to Apps and models. You can change it before you start; in advanced mode each app lists its models, in simple mode they show after «Choose the model». Above «Start review», one line says who reviews, that the author then sums the review up for you, and that it can use up to 2 turns. «Start review» is your click and sends one `POST /gui/api/executors/launch/{task_id}/review` with `analyze: true` and `rounds: 0`: nothing starts on its own when the app ends, and a double click does not send two. Under the answer, the chat shows «<App> is reviewing…» with the time; when it ends, the reviewer's verdict on one line with a link to the full review, and then the author's summary with its recommendations (see «Review chain» below). While that review is running or answered, the plain **Accept** and its question step aside: «Accept with this review» and «Ask for changes with this» decide on the task (`…/review/decision`), each after one confirmation. «Ask for changes» sends the reviewer's result back to the author, and the chat goes on with the author. A reopened chat shows the review and its state. In basic mode no ids show, and model names show only in the box of the confirmation (see «What a chain's confirmation shows» below).

**Review chain.** A confirmed review request may also ask the author to read the review (`analyze: true`) and may allow up to five rounds of changes (`rounds`, 0 by default; rounds need `analyze`). The server records the plan once: the reviewer, the author's app and model, the folder permission and a snapshot of the continuity settings, and the person confirms the whole chain once at launch. Read-only steps run only on apps whose adapter enforces read-only access; a generic CLI recipe cannot join the chain. After the review, the author analyzes it in a separate read-only task and explains what it recommends. With rounds, each round asks the author for the changes with the folder's existing permission and the planned app and model, and then the same reviewer reviews again; the initial review does not count, and the chain ends early when a review says ready. It always ends with the person's decision. Sensitive files, a blocked or failed author, a lost folder permission, quota and changes to the confirmed plan stop automatic progress, and the author never switches apps because of the chain. Stop is saved first and cancels the chain's steps that are open or running here, including the author's task when it is applying a round or that round waits at agy's quota warning; a step running on another server finishes and keeps its result, but nothing starts after it. After a restart, unfinished steps wait for the person and nothing is relaunched on its own. After a chain that stopped or ended you can confirm another one, with another reviewer or number of rounds: it runs exactly what you confirmed then, and nothing of the earlier chain counts for it (ORQ-T76). A reviewer that a stopped chain left paused without an answer is cancelled, so that asking again starts a new one.

**Answering by writing.** When an app finishes, its chat asks whether you accept the result and the empty box shows a suggested answer in gray. Press Right arrow or Tab to write it, then Enter to send it; typing anything else removes the suggestion. The suggestion is «Yes, I accept it», or «Have <app> review it» when the folder could be edited, files changed and the work was long or large (10 minutes, one million tokens or five files), or when your own message asked for a review. Writing «yes» accepts the result: your Enter is the confirmation. To ask for a review, write it at the start of your message, politely if you like: «have Copilot review it», «could you review it with Claude Fable?», «que lo revise Copilot» or «review it between you, at most 2 times». A sentence that only mentions a review, or says not to review, stays a message for the app. You may name the app, one of its models and the number of rounds (1 to 5; a round phrase without a number means 1). Before anything starts, one line says what was understood and the most turns it can use: one for the review, one for the author's analysis and two for each round. Press Enter or Confirm once for the whole chain; any other text drops it. Each written request reads the apps and their quota again, as the panel does, and only the newest read counts; while the line cannot be confirmed yet, the hint of the box says what is missing instead of offering Enter (GUI5-T68). An unknown, inactive or paused app, an unlisted model or two reviewers start nothing and a line says why (a paused app is told as paused, not as one to turn on: GUI5-T70); if the apps cannot be read, a line says so instead of claiming there is no other app.

**What a chain's confirmation shows (GUI5-T56).** Above «Start review», and above the «Confirm» of a review asked for in writing, in simple and advanced mode, one box lists everything that one confirmation covers: the app and model of the author, of the author's analysis (it runs with the author's app and model) and of the reviewer («the app's default model» when none was chosen); the folder and its permission, or «None: a new folder for this task»; every measured quota window of the chain's apps, one line each, with the age of the measurement taken from `quota.observed_at` as in «Context in this chat» («Age unknown» without it; only «Not available» without a measured figure, never 0 %; one row per app when the author and the reviewer share it) and, for agy, «used by the chosen model» on the windows its model draws from when they are known; the rounds of changes with the most turns they may use («0 · up to 2 turns»); and who can edit and when: with 0 rounds nothing is edited, and with rounds only the author, if the folder allows it and the review asks for changes (GUI5-T70). A work that was launched read-only stays read-only even if its folder was opened later, so the box then says that its rounds cannot modify files and that editing them needs a new session; while that is not known, the box says nothing about it (GUI5-T72). The panel, and «Confirm this launch», open in view with the focus on their title, never on the button that starts, and give the focus back when they close; a review asked for in writing is brought into view and the focus stays in the box, where Enter confirms it. It is the only place where simple mode names the models: the choice of the app and the lines of the chat keep them hidden. In a reopened chat the folder and the apps are read first: until both answer, the box says what is still being read («Reading the folder and the quota…», or only the one that is missing), the button stays disabled, and neither a click, a typed «yes» nor Enter sends anything; a typed «yes» stays in the box and a line says what is missing (GUI5-T58). If the folder cannot be read, the box says «Unavailable», never a permission, and the confirmation waits; «Read again» repeats the same reads (`GET /gui/api/project-folders` and, if needed, `GET /gui/api/connections`) and the confirmation opens once the real permission is known. If the list was read and the folder is no longer in it, the box also says «Unavailable», a line says that the folder is no longer in your list and its work cannot be reviewed from here, and the confirmation stays closed without «Read again», which could not bring it back (GUI5-T60). The «Confirm this launch» card of a follow-up also shows «Unavailable» for that folder, says that it is no longer in your list, and still asks before anything starts. One confirmation still sends one `POST …/review` for the whole chain, through the click check of a launch (SEC-T09).

The first review shows from your click on (GUI5-T68): the panel or the line you confirmed closes, the chat says «Copilot is reviewing…» with «Stop», reads the author's status every 4 s until the review ends, and neither offers nor takes «Yes, I accept it» meanwhile. If the request fails before anything starts, the chat goes back to how it was and says why. While a chain runs, the author's chat shows each step («Round 1 of 2: Codex applies what Copilot asked for…») and asks nothing; the round itself is a line of the chat in the page's language («Round 1 of 2 of changes. You confirmed it at 10:15.»), not a message of yours, and the stored request does not change (GUI5-T70); it is never offered as a message of yours to send again (GUI5-T71). If the chain stops after it gave the work back to the author and that round did not start (agy is paused, no free place, the app is off, a restart, or you pressed «Stop»), the chat shows «Apply the changes now» (GUI5-T72). Your click reads the folder and the app again (meanwhile a line says «Checking <app> before starting», and leaving the chat then starts nothing) and sends the same request once, in a new session of the author's app; a folder that can be edited, a quota near its limit or an app warning asks with «Confirm this launch» first, as any follow-up does. When the folder is read-only now, or the work started read-only (which stays so even if the folder can be edited later), the app could change no file: it is not asked and nothing starts, and the sentence says so with a link to a new chat, where the permission of a folder is chosen; with the permission given back, the same button works without a reload (GUI5-T74). If it cannot start, one sentence says why and the button stays; when the author finishes, you decide or ask for another review. Stop ends the chain and no further step starts. Pressed right after you confirm another review, before the server has saved it, it waits for that one instead of settling for the stop of the earlier one (GUI5-T71). When a chain stops, a line says why in plain words (important configuration touched, usage limit, which also says when the last change was left unreviewed, no free place to run a step, folder permission, a failed or blocked step, a restart) and nothing starts by itself. The line ends with what this chat can do at that moment: ask for another review, decide with what is there when this result already has its review, or apply the changes that wait (GUI5-T72). If the network fails while the confirmed request is on its way, the chat reads the author's status again: a review that did start is shown and the error goes; if nothing started, the error stays. The chat never sends the request again by itself (GUI5-T72). A review that cannot be asked for says its cause: another window of the program coordinates the reviews, another review of this work is already open, the work changed, it has no result to review, or its folder cannot be reached now (GUI5-T71). When the review is back, the suggestion is «Apply what is recommended» or «Yes, I accept it»; a question goes to the app as a message, and any other text asks the author for changes with that text as the reason. A text that asks for a review again («have agy review it») sends nothing: it stays in the box and a line says that this result already has its review (GUI5-T72). The chat of a review has no Accept: it links back to the chat of the work.

**agy's quota warning inside a chain (ORQ-T73a).** A step of a confirmed chain that Antigravity (agy) refuses with its quota warning (less than 15 % left, or less than 10 %, which also pauses agy until its reset) depends on the setting «Cuando a Antigravity le queda poco uso» of *Ajustes*, which the plan freezes when you confirm. With «Ask me in the chat before going on» (the default), the step stops, the plan is kept, and the chain's line says how little is left, that accepting is for that step only (under 10 %, also that the review will stop if agy has to work again in it while it is still paused) and that 0 % always stops; under it, «Accept the warning and go on» and «Stop». One exception: with the Continuity on automatic and less than 10 % left, a step after the first review may go on with another allowed app that can guarantee a read-only review, without asking. Meanwhile the chat does not suggest accepting the work, and only the two buttons answer the warning: «yes», «I accept», the words of a button or «stop», written in the box in either language, send nothing, stay in the box, and a line points to the buttons. Any other message would go to the author, whose new attempt leaves the review without effect, so a line says so and it is sent only if you press Enter again on the same text (GUI5-T72). When the warning comes before the author applies the changes, the author's turn says «Waiting for your answer», not that the run failed (GUI5-T60). «Accept the warning and go on» is your click (SEC-T09): one `POST …/chain/continue`, then the one-use confirmation in the browser, and only that step is launched again, once, with the warning accepted; the next warning asks again, and under 10 % only the pause that refused that same step is crossed, so the other agy tasks that wait keep waiting. «Stop» sends `…/chain/stop`. Before your click is sent, the chat reads the chain again and compares it with the warning you saw (GUI5-T58): if it changed or the chain no longer waits, for example because another tab answered it, nothing is sent, a line says the warning is no longer current and the chat shows where the chain is; if that read fails, nothing is sent and the error shows. The click also carries the warning that was on the screen (`seen`), so the server refuses it before the confirmation if another one waits by then (GUI5-T71). «Stop» does not wait for that read. With «Go on without asking: confirming the review accepts Antigravity's warnings», the confirmation of a chain says so under its line (only agy's warnings of its steps; the other apps' limits, 0 %, the folder and the secrets do not change), and those steps go on without asking; the chat sends the acceptance of the first review with the confirmation, and only with that option (GUI5-T68). With the default, a warning that the app already brings when you confirm is not accepted either: the line above the button says that the review stops and asks you in the chat. With the default, the first review is special: between 10 % and 15 % it waits for the same acceptance; under 10 % too (ORQ-T73b): the review route answers today's limit notice but keeps the reviewer that agy paused, the chain's line and «Accept the warning and go on» take its place, and the click relaunches that same reviewer once. At 0 % it stops with the usage limit and today's limit notice, with nothing to accept. If agy cannot start when you accept (another pause, the app is off, its folder cannot be reached now, or another window of the program coordinates the reviews: GUI5-T71), a line says why and the warning stays, with both buttons; the same happens if the step finds no free place or the program closes before it starts (ORQ-T75). If the author has worked again since the review was asked for, accepting starts nothing: the chain stops because something changed. If the step is resumed another way while the chain waits (its app may run again) and it delivers, the chain goes on by itself, as you confirmed it; if it fails, the chain stops and says why. If another program resumed it (the command line), the warning stays and «Accept the warning and go on» takes the chain on without launching that step again (ORQ-T76).

**How far one acceptance under 10 % reaches (ORQ-T73b).** A second control in the same block of *Ajustes*, «When you accept an Antigravity warning with less than 10 % of its usage left», says what your click covers when agy has paused under 10 %: «It covers only that step (recommended)», the default, or «It also covers what Antigravity does later in that same review». The plan freezes it when you confirm the chain. With the default, the next agy step of the chain meets the pause in force and the chain stops with the usage limit. With the second option, the line of the stop says the click also covers what agy does later in this same review, and while the chain runs its line reminds it; those steps (only the step of that chain that runs now, on that same app and that same pause) are launched with your acceptance. It covers only the agy quota that warning was about, Gemini, or Claude and GPT (ORQ-T79): a later step whose model uses the other one goes on without asking only if a recent reading says 15 % or more of it is left; if it has less, or it cannot be read, the chain stops with the usage limit and that step does not start; the line of the stop then names both quotas and how much is left of the other one, when it is known (GUI5-T71). The sentences about this acceptance say that it is only for the quota of that warning. If that other quota falls below 15 % between the reading and the start, the step starts anyway; at 0 % it stops. It never lifts the pause and never wakes, resumes or hands over other agy tasks that wait; a resume, a hand-off and any automatic launch never inherit it; another pause, a stop, «Stop» or the end of the chain ends it; 0 % always stops, and the Continuity does not change. Before you confirm a chain with that option on, a note under its line says so. If the chat cannot read either setting, the box of the confirmation (GUI5-T56) shows «Quota warning settings: Not available», the confirmation waits (no click, typed «yes» or Enter sends anything) and «Read again» reads both settings again (`GET /gui/api/settings/chain-quota-warning` and `GET /gui/api/settings/chain-quota-accept-scope`); the later steps follow what the server froze in the plan.

**Why a run failed (SEC-T19).** Two causes have their own sentence. «Update the app» («Actualiza la app») means that the installed app does not know an option that the program needs, so it did not start; the office screens link to «Apps y modelos». «It tried to open files outside the work folder and was not allowed to» («Quiso abrir archivos fuera de la carpeta del trabajo y no se le permitió») means that the app was refused a file outside the folder of the work. The chat says the cause of its last attempt; a job of an office, «Create an office» and «Ask for another opinion» say it with what to do next. When another app reviews a chat and its run fails, the line «It stopped: the review by … failed.» adds the cause, read from the reviewer's last attempt. Any other failure keeps its usual sentence, and a cause that the page does not know says «The run failed.» («La ejecución falló.»).

**Stopping a run from the chat.** While an app's task is running, the round button of the box is **Stop**, a square in the place of the arrow (UX-T34). It asks once, right above it («The app stops working. What it already wrote stays.»; Esc closes the question), and only «Yes, stop» sends one `POST /gui/api/executors/launch/{task_id}/stop` with an empty body (EXA-T22). The line of the chat then says «Stopped», the task is left as that route leaves it (paused) and the box takes the next message; if the app had already ended, the chat just follows what the next read says. The button never shows when the task is not running, and stopping one run neither pauses the app nor touches agy's kill switch.

Each launch is a row of «Recientes» on the left, with its title, app, age and status dot (the words of a run), in the group of its registered folder, or «No project» when it has none or the folder was removed. The page tells the sidebar at the click, at the first status read and at the end, so the row appears within about 2 s; the chat does not move. The app's own session for that launch is not a second row, running or finished: it is left out when it is linked to the task, when it ran in the work folder of a listed launch, or when it is the same app in the launch's registered folder, started within two minutes of the launch and still titled with the framework's own prompt. In doubt both rows stay. A click on the row opens `#new/exec/<task id>` and marks it `aria-current` (also right after a launch, from the address as it is).

**Projects and chats.** Every registered folder is a project in the sidebar, even before it has a chat. The «+» beside «Projects» adds a project: it opens the folder window (pick an existing folder or create one there) and does not open a chat. Adding a project never gives it write permission. Each project has its own «+» (shown on hover and on keyboard focus, always on touch screens) that opens a new chat in that folder. Two folders with the same name stay apart, each with the name of the folder that holds it as a hint; «Projects» shows 50 at first, with «Show N more», and the folder just added always stays visible.
One message sent from a chat is one row: the app's own session behind it stays reachable from «Technical details» and «All conversations». Reviews and analyses a chat asks for appear nested under that chat («Review · Copilot · Running») and fold into a counter («1 review») when they finish; the counter opens them with a click or Enter.
A chat that continued in another app is one row in every list (GUI5-T75): it opens the newest chat and has the title of the first one, also when that one is too old for the list (UX-T36), unless the newest one received «Nothing». If you went on more than once from the same chat, the earlier chat stands below the newest way on while it is in use, and any other one is a row of its own with its own title, the same as its heading. An earlier chat stands below it («Before: …»), in the sidebar and on the page of its folder, only while it is in use: it is the one you have open, it works or is in line, it waits for its quota, or it was used after the other one went on (UX-T43). The search of Ctrl+K finds the conversation by the words of any of its chats and opens the newest one. A review or an analysis asked for in one of them says so («Review · chat with Codex · Copilot · Complete»). The rows of the home page on a phone show only the newest chat, without the earlier ones or the reviews of that conversation, and the three rows are counted after those are taken out. The three lists read `GET /gui/api/executors/launch-links` once per load; if that read fails, or the newer chat is not among the ones read, the chats stay as separate rows with no notice. (A sidebar that already read the links keeps the last good ones when a later read fails.)
In simple mode the viewer hides the internal `<environment_context>` block the app adds; advanced mode still shows it.

**Back to read only (USO-T22).** Setting a folder back to «Read only» is for new jobs. A job already running with permission to edit keeps it until it finishes or you stop it, so the page of a new chat says how many running jobs may keep editing that folder, with links to up to three of their chats. Nothing stops by itself. `PATCH /gui/api/project-folders/{id}/permission` answers with `running_jobs` (see [EXECUTORS.md](EXECUTORS.md)).

**The chat follows the run.** After **Lanzar** or «Continuar una ejecución», the
column stays in «Nuevo chat» and follows the run at `#new/run/<run id>`
(`js/thread.js`, with the pure state in `js/thread-model.js` and the cards in
`js/thread-cards.js`). The thread comes from the read-only, token-protected
`GET /gui/api/threads/runs/{run_id}`, which rebuilds the conversation on every
read from the run's stored events and state. Each entry is a message: the launch
(workflow, project, mode, and links to the task and the bound team), each
completed step with the model, function or person that produced it, the messages
sent to the run, each stop, and the final output or error. The page asks for new
entries every 4 s (`?after=<cursor>`, one entry back, merged by identity) and
stops once the run is completed, failed, cancelled or rejected. Every message
links to «Ver detalle», the run in «Ejecuciones».

**When the summary cannot launch (OFA-T14).** The automatic effort applies only to steps with an ECO profile; other steps, such as those of an office created from a draft, run with their own settings. When the server refuses a request, the message says so in your language and adds the server's reason after «Details:» (in English). While the summary shows an error, it does not say that the work is ready.

**An app writes the text of an area (OFA-T15, OFA-T21).** A step that waits for a text can be written by one of your installed apps, read-only and without your folders. Before asking for your click, the server checks the area's data level and cloud permission, the kind of result the step expects, secrets and the app you chose. The answer goes to the run's normal review: you approve it, ask for changes or reject it. Each change is a new run of the app and needs a new click, and there is no maximum. A change that looks like it holds a password or a key is refused before it is saved, with its reason, and stays in the box to correct it (SEC-T21). If the app fails, takes too long or its answer cannot be read, the step keeps waiting for a text; an app that was refused before it started is remembered in the same way, with its reason, until the server restarts. When agy has less than 15 % of its quota left, the server answers `low_quota` and sends nothing, unless the body carries `accept_quota_warning: true`, which is part of what the click approves and counts for that launch only. Canceling the run stops the app. `GET /gui/api/app-step/support` says if an area can use an app before a run exists; with `executor_id` it also says if that app cannot work in the folder of this program (`app_needs_git`, `app_folder_configured`). The status of a run's step never includes its text. The step must ask for exactly `title` and `content`, or for one field marked as the document (`x-maf-document`), alone or with a text `title` where 120 characters fit; any other field, even an optional one, answers `step_not_supported`. The answer is saved with the names of the contract.

**While the app writes (OFA-T22).** The run shows as background work while the app is writing; when the text arrives, it goes back to **Pending** and gives one notice. The lists of runs show the name of the office and its area. The internal groups of these steps are hidden in simple mode and removed when the app finishes.

**A job of an office done by an app, as a chat (OFA-T19).** In simple mode the run reads as a chat. While the installed apps are checked it says «Getting {app} ready…»; then «{app} is preparing your text» with the time it has taken, and you can leave and come back: what you wrote in the box stays while the page is open. The text appears once, signed «{area} · {app}», with «Use this text», «Ask for a change» and «Discard»; when the app says something is missing, «Ask for a change» comes first. Every change asks for another version and the earlier ones stay to read. A result can be a text with a title or a text alone, whatever its fields are called (OFA-T25): the server reads in the contract which field is marked as the document and says it next to each result (`text_fields`), also for the steps that are done and after a restart. The page never guesses it. «Copy text» copies the text as the app wrote it, and nothing else (OFA-T29): the title is the name of the card, and a title that the app repeats on the first line is shown once but stays in what is saved and copied. Without a title no line is left empty. What the app says apart from its text (doubts, advice, warnings or another version) is folded under that version as «Notes from {app}»; without notes nothing appears. The notes are not copied and the app does not get them again when you ask for a change. A note that does not fit, or that looks like it has a password or a key, is left out whole and the page says how many were. «Use the earlier version» gives the text back with its own fields and its notes. Any other result is reviewed in the usual card, with all its fields. If the app cannot do it, one sentence says why and what to do, with «Try again» (or «Start anyway», when little quota is left) and «Do it by hand»; «Ask for it again» opens the office with what you wrote. If it was writing a change, «Use the earlier version» and «Copy text» keep the text of before at hand: using it sends it to the usual review, and the conversation says that you chose it and which app wrote it. A lost connection or a server error while the app works changes nothing: the page keeps what it knew and reads again. This browser remembers which app does each job, never its texts, for up to 20 jobs and 30 days, and forgets a job when it ends. When nobody is known, for example on another device after the server restarted, the page asks «Choose who does it», with the ready apps that this area and this folder allow, and «Do it by hand»; choosing an app is the click that launches it, with the model and the effort its button names. The box at the bottom sends the change while a text waits for you, and a new request once the job ended. Each launch is one click of yours; the page never starts an app by itself. Advanced mode keeps the usual form and controls, and Runs shows the app and its model on the step.

**When an app asks something in an office (OFA-T27).** An app that does the work of an area can also ask up to four questions, with its text or in place of it. It is told to ask for each fact that only you know (a day, an hour, a price, a name), and to leave its place marked in the text. While that text waits for your review, they show under it, one at a time, with the options of the app, a place for your own answer, **Back** and **Skip**; in an office every question can be skipped. With more than one question, a review comes before sending. The answers go together as one «Ask for a change», with the room of a change (4,000 characters) and not the 500 of a chat, so the app writes another version and uses its usage limit again: the page says so above the questions. Nothing is sent until you press the button, and a double click sends one change. An answer that looks like it has a password or a key is refused before the app starts, and what you answered stays there to correct it. It also stays when the connection fails or when you go to another page and come back, but not after a reload. You can leave the questions and write in the box at the bottom. The questions are saved as plain text with that version, apart from the text: after the program starts again, in an earlier version, or when the area ends without a review, you read them as text, and while the text still waits you answer in the box. The app gets its earlier questions again with your change. «Copy text» leaves them out when the app also wrote a text; when it only asked, the list of questions is the text. A question that looks like it has a password or a key is not shown. Creating an office and «Ask for another opinion» do not ask questions.

**Who does the work of an office (OFA-T19).** The button beside «+» says who will do it: the model of the office, an installed app or you («Do it by hand»). A row that cannot do it is off and says why, and links to **Apps and models** or to the office **Privacy**. With no local model and exactly one ready app, that app is already chosen; with several, you choose. In advanced mode the row of the model keeps **Auto** and its effort. An app uses the effort you chose (UX-T33), and the button names the app, its model and the level. An app never works for an area marked Sensitive or Local only, for an area without a level, or while you keep «Only on this device (no cloud)» ticked; nothing lowers a level or removes your tick for you. The first time, the summary asks whether the office may send its requests outside this computer. That permission also opens internet models for its Normal areas, and is undone in **Offices → Privacy**. Allowing starts nothing. The summary also says, before anything starts, that an app cannot work in the folder of this program. With less than 15 % of its quota left it says so («88 % used (12 % left)», for the group of the model you chose) and the button reads «Start anyway»; with less than 10 % it asks you to choose another option. «Start» checks the app again, creates the run with that step in `human_guided` and hands it to the app. In test mode an app still works for real, and the summary says so.

**Your own texts in a request (OFA-T26).** «Add texts», in «+», adds up to 5 .txt, .md, .csv or Word (.docx) files to a request for an office, with 14,000 characters among all. The page sends each file to `POST /gui/api/office-texts`, which reads it on this computer, gives back its text and keeps nothing; of Word only the visible text is read, and the page says when images, notes, headers, the numbers of a list or hidden text stay out. Each text has its name and a button to remove it. A file that does not fit, has another format, cannot be read, is empty or seems to have a password or a key is not added, and one sentence says which file and why; nothing is ever cut. The page keeps the texts in its memory only, one list for each office, so after a reload you choose them again. Before «Start», the summary names the texts and the app and says that they leave this computer. With the model of the office or «Do it by hand», it says that only an app reads them and offers to remove them. Areas marked Sensitive or Local only, and areas without a level, take no texts, and the server refuses them too. The texts travel with the start of the job (`texts` in `POST /gui/api/runs`), are checked again there and stay on this computer with the job; the chat of the job names them. Every version you ask for sends the same texts again, but another request from that job does not: the page tells you to add them once more. Your request, the texts, your change and the version before must fit together in 24,000 characters; if they do not, nothing is sent and the page says so. An answer has about 6,000 characters at most, so an app can review a long text but not give it back whole and corrected. PDF, images, web pages and folders are not read, and your files are never changed.

**One state and one name for a job (UX-T39).** The sidebar, the recent conversations, the jobs of an area, «Ejecuciones» and its detail use the same words. «Working» means that the program or an app is at work and you do not have to do anything. «Waiting for your review» means that there is a result to read. «Waiting for your decision» means that the job cannot go on without you: nobody has started it, its app failed, a model or a function asks before it runs, or the program was restarted while the app was writing. The conversation of the job still names the app. While some job works, the open lists read the runs again every 5 seconds, and also when an app starts or ends in this window; a hidden page reads nothing until you see it again. The chats of the apps keep their own pace. A job of an office is called «Office · Area», and one without an office has a readable name. Advanced mode also shows the internal names, in the background. «Ready» does not appear while something is being checked, after a failed check or with a box left to tick.

**The same words in offices (UX-T39).** Offices, the floor plan and «Pending» say the state of a job with those same words, and follow it without reloading: «Pending» reads every 5 seconds while the tab is visible, and Offices and the floor plan every 4 seconds. While an app writes, its area is marked and the person who will review it is not. In «Pending», the reason of a job starts with its state, its button in simple mode says «Open» while it waits for a decision and «Review» when there is a result to read, and a job that an app is writing is only under «In the background». The step of an office whose job waits for a decision opens «Pending». A plan that is not finished says «In progress» in the list and in the floor plan; it only makes its office say «Working» while none of its areas waits for you.

*Stops as messages.* A run that waits for a person becomes a card in the thread
with the actions the server accepts for that wait: «Aprobar», «Pedir cambios» (a
note and optional comments, each with a part of the output, a type, a text and an
optional quote) and «Rechazar». Each one asks for a confirmation first, then calls
the route that «Ejecuciones» already uses (`POST /gui/api/runs/{id}/approve`,
`/changes` or `/reject`) with the actor fixed by the server. Approving a tool
call, the review before a function step, a budget cut or an egress review also
needs the person's click: the same click gets a one-use approval for that stop,
decides it with the approvals session of this browser and then approves (see
[Approvals](#approvals)). Only the
current stop offers actions; earlier stops stay in the thread as text.

*Review.* The stop for a review shows the output of the attempt under review
(`js/readable.js`): in simple mode its values in order as paragraphs, with
no field names or IDs; in advanced mode fields, lists and tables. Long text
is folded, nesting is limited to three levels, and the complete JSON is
folded under «JSON completo». «Ver pasos anteriores» loads the earlier outputs of the same run on
request, and the number of model calls against the maximum is shown.

*Tool call.* The stop for a `file.write` call shows what will be written. For a
new file it lists every line as an addition; for an existing file it shows the
content, the lines that change against the current file, and a notice when lines
will be removed. The same preview appears in the «Acciones humanas» of
«Ejecuciones». It comes from the read-only
`GET /gui/api/runs/{id}/tool-approval/preview?permission_request_id=<id>`, which
writes nothing. Calls to other tools show no preview.

*Team and plan.* A proposed team version opens as a thread of one stop at
`#new/team/<version id>`, read from `GET /gui/api/threads/teams/{version_id}`. Its
card shows the team mode and, for each position, its rules, permissions, members
and the model that its agent resolves to in the bundle catalog, or the reason
when none can be resolved; **Aprobar** and **Rechazar** use the team routes
described under «Equipos», which show the same card. A first version is compared
with an empty team. A plan proposal opens at `#new/plan/<proposal id>`, read from
`GET /gui/api/threads/plans/{proposal_id}`: its tasks with their inputs, a
message for each bundle whose roles have no approved team (it links to the
proposed team version, or to «Equipos»; **Aprobar** stays disabled and says why),
and, once approved, one message for each task with its run. An open delegation
advisory from the orchestrator shows as a plain card with the reported context use and
threshold; it has no action, the decision stays with the person, and a later report below
the threshold from the same orchestrator session closes it. **Aprobar** and
**Rechazar** send the revision on screen as `expected_revision` to the routes
described under «Planes». Pending runs, team versions and plans in «Pendientes» link to
these threads.

*Message box.* The thread ends with a box that writes to the inbox of the run
(`js/inbox-model.js`, in `js/thread.js`): **Nota** (for the record, the run goes
on), **Ajustar**, **Interrumpir** and **Cancelar**. The last three ask for a
confirmation first. A message is only appended through
`POST /gui/api/runs/{id}/messages` (`GET` lists them), with the actor
(`user:operator`) fixed by the server and an idempotent `message_id`; the run
reads it at the boundary of its next step, never when it is posted: «Cancelar»
ends the run as cancelled, «Interrumpir» and «Ajustar» make it wait for you, and
«Nota» is recorded. None of them approves, accepts or rejects anything: a run
that waits for you is still settled with its cards. The tasks have the same
routes (`/gui/api/tasks/{id}/messages`). The box is part of the opt-in
availability policy (`AVAILABILITY_ENABLED`, off by default): while it is off,
`GET /gui/api/inbox/policy` says so with its reason, the box shows that reason in
advanced mode (in simple mode a disabled box says «You can write when it finishes.»
without linking to «Apps y modelos») and sends nothing, and the server answers `409`
with `availability_disabled`. A run that has ended no longer takes messages.

*Limits.* The cards show text only: nothing the server or a model wrote is
interpreted as HTML or Markdown. The preview of `file.write` appears only when the
arguments rebuilt from the step declaration and the run inputs have the same
fingerprint (`arguments_sha256`) as the pending request; otherwise the card says
why it cannot show them (the approval changed, file tools are not configured, the
step no longer declares the call, or the arguments depend on an earlier step's
output) and the call can still be approved or rejected without it. The thread of
a run reads on stream events, with polling every 4 s as a fallback; the team and plan threads are
read once and reload after a decision. The chat answers nothing by itself: every
approval is a person's click.

When a job is reopened in simple mode, the conversation first says «Checking how your job is going…» until the server answers. If that read fails, it says so and tries again; for a job that has ended it names «Refresh» («Actualizar») under «⋯» to read again, and a job that is gone is said to be no longer available. The message box appears only once the server answer is loaded. Advanced mode keeps its controls and wording.

**Apps y modelos** (`#apps`, the extension `multiagent/gui/static/extensions/apps/`) shows
the same connection status as the picker, in full, and only the step each tool is
missing. The apps come first, one box each, and the models (Gemini, OpenAI, Ollama) after
them. The screen paints at once from
`GET /gui/api/connections?cached=1`, which answers what the server already knows without
detecting any app or reading any quota (a row nobody measured comes as `measured: false`
with its name). The guide, the activations and the composer options load apart and each one
paints when its answer arrives, with its own notice if it fails. Every row that was not
measured, or was measured before the page opened, says **Checking…** (**Updating…** when it
had data) and asks for its own `POST /gui/api/connections/{id}/check`, four at a time; the
row updates by itself, or says "Could not check this app. Try again." and keeps **Volver a
comprobar**. **Actualizar** does the same for every row. The server measures one `list()` at
a time, reads the plan quotas once per `list()`, and does not make the checks of different
rows wait for each other. It spends no model and opens nothing.

**Which rows are the same app (AGE-T01).** Both answers of `GET /gui/api/connections` also carry `agents`: each app once (`id`, `name`) with its `ways` in the order they are shown. A way has a `kind` (`tasks`, `live`, `own_app` or `key`), a `status` (`connected`, `not_yet` or `by_hand`), `recommended` (only the first one) and `connection_id`, the row that holds its state, its button and its permission (`null` unless it is `connected`). The table is `multiagent/services/app_ways.py`; it repeats nothing of the rows, and `POST /gui/api/connections/{id}/check` still answers with one row and no `agents`.

**One box per app (AGE-T01).** Each app appears once, with its state, its quota, its models and its ways of use: **Give it work** («Pedirle trabajos», recommended), **Talk live** («Conversar en vivo»), **Open its own app** («Abrir su propia app») and **Use it with a key** («Usarla con una clave»). Only the ways that app has are listed; one the program cannot connect yet says «Todavía no desde aquí» («Not from here yet»), without a button. The list comes from the table `agents` of `GET /gui/api/connections` (`multiagent/services/app_ways.py`), so a new entry gets its box without a change in the page, and a row that is in no box keeps its own card. Each way keeps its own state, permission, confirmation and button: turning one on or off does not change the other, and the ids of the activations are the same as before. While only the live way was turned on, the box says so and names the way that chats, projects and offices need. The key button leads to the card of that service («Otros servicios» in simple mode, its tab in advanced mode); a key is never written in the box. A box opens by itself when something waits for you, and there is one main button at a time. **Detalles técnicos** (**Technical details**) has one part for each connected way of giving it work or talking live, with the facts and the checks, and **Desactivar** in advanced mode; the names CLI and ACP show only in advanced mode.

**The apps that you add (AGE-T03).** Each agent of your own and each command-line recipe has its box, too: an agent has the way **Talk live** and a recipe has **Give it work**. Simple mode shows the ones that exist, with their state and the buttons to turn them on and off. Advanced mode keeps the program paths, the arguments, editing, removing and the forms to add them. A way says that it does not use your personal connectors only when its adapter declares it for reading and for writing; a recipe never says it.

**Open its own app (AGE-T04).** Claude, Codex and Copilot have the button **Abrir app** (**Open app**) in that line when launching is allowed (`gui_allow_launch`) and the program runs on Windows; otherwise, and always for Antigravity, the line says «Ábrela tú desde tu equipo» («Open it yourself on your computer»). The button opens the person's own app: no job, conversation or folder goes with it, and nothing is turned on or off. The page calls `POST /gui/api/apps/{id}/open` with no more data than the id; the server runs a fixed command with the guards of opening a session (the permission to launch, two seconds between launches, the home folder, a clean environment and the document policy) and writes `app.opened` in the log, without the command. Codex says first that its installer may open if its desktop app is missing.

**Search for apps on this computer.** Until the person answers **Search once** in the card
at the top, the screen starts nothing when it opens: every app row says "Not searched yet"
and no process runs; **Not now** keeps it that way. The answer (`accepted` or `declined`,
with its hour and who gave it) is saved in `gui-settings.json`; the last result of a search
and the names of the models are saved apart, in the local folder; the next start measures again without asking, and
**Withdraw consent** stops it and deletes both.
The consent lets the product run only fixed read-only commands (the version, the
session status and the models of each app) and releases nothing else: no install, no sign-in, no
activation, no credentials, no quota. Once the answer is **Search once**, **Actualizar**
and **Volver a comprobar** measure again without asking, and each install keeps its own
confirmation. The card is the only place that writes the answer. An executor that is
already activated stays activated and available without it.

**The models of each app (MOD-T10).** `GET /gui/api/connections` carries `app_models`: for each app that can say its models, `read_at`, `models` (the first one is where a new chat starts), `new` (for seven days), `retired` (for thirty days), `reason` and `reading`. Opening the page asks, in the background, each app whose list is a day old or was given by another version; after a failure it waits one hour. `multiagent connections` shows the saved lists and asks nobody. `POST /gui/api/connections/models/refresh` asks one app or all of them now. `GET /gui/api/composer/executors` and `GET /gui/api/composer/options` carry `model_retired`, the models that an app no longer has and that its menu leaves out.

**What a box says of its models (MOD-T12).** The box of an app that is in `app_models` shows how many models it offers, when they were read («Read from Codex today, 22:09», or the day and the time), three of them with «and N more», the badge **New** (**Nuevo**) while the server lists the model in `new`, and a line with the retired ones. **Refresh** (**Actualizar**) asks only that app (`POST /gui/api/connections/models/refresh`) and says «Reading…» («Leyendo…») while it waits; the end is also said to a screen reader and the button keeps the focus. A list that was never read says «No models read yet» («Todavía no se han leído los modelos»). A failure always says «Could not read.» («No se pudieron leer.»), keeps the previous list with its date, and adds a sentence only when the person can do something: allow **Search for apps on this computer**, leave the test mode or sign in to the app. While an entry says `reading`, the page asks `GET /gui/api/connections?cached=1` again, with the pause and the limit of `js/renewing-read.js`, and takes only `app_models` from the answer. The levels that Antigravity puts in the names of its models count as one model. Claude has no list to read: its box says that it always uses the current version of each family. An app that is not installed has no reading and no button.

**A chosen model that is gone (MOD-T11).** A chosen model that is in `model_retired` stays chosen, is shown off at the end of its list and has one sentence beside the button: «kimi-k3 is no longer in Copilot. Choose another one.» Nothing is sent with it and what was written stays. One function decides it for every screen (`goneModelText` in `js/new-session-model.js`). In Antigravity a model is gone when none of its levels is offered; when only the chosen level is gone, a new chat uses the nearest one. A name the person typed, which was never in the list, is still allowed as «not checked», also in an office or a project; only Copilot, when it prepares an office, a project or a stage, asks for one of its list. The sentence is about the list the page has read: there are no periodic reads, and the chat reads the list again when an app refuses a model or a try fails. A chat opened from its address reads its app before a message that waits can be sent again.

**A paused app (USO-T21).** When a usage limit pauses an app, its box says until when («Paused by a usage limit · until Jan 4, 09:00», «En pausa por un límite de uso · hasta el 4 ene, 09:00»), or that no end time is available. If the app is installed and active, the box opens and has **Lift pause** (**Quitar pausa**). The button asks first, in the same place: the jobs that waited for that app will be ready to continue, and if the usage limit still applies the app will be paused again. Lifting the pause does not start those jobs. Afterwards the box says how many were waiting, never which ones, and the app is checked again without calling a model. If it could not be done, the box says that the app is still paused. There is no button when a limit was reached without a saved pause, because there is nothing to lift; when the app is not installed or not active, because that comes first; or for an app you added.

**Read the help** is a second question in the same card, shown after **Search once** and saved apart (`app_help_read`, `PUT /gui/api/connections/discovery` with `{"help_read"}`): with its own yes the product runs `codex --help` and `copilot --help` once per new version and keeps only the effort levels the help lists, marked not checked yet; the help text is never saved, shown or sent to a model, and the composer offers the same levels as before.
**Check efforts.** In Apps and models, an active Codex or Copilot executor with unverified effort levels offers Check efforts. The panel lets a person choose a model and review the levels, run count, quota, and read-only scope before requesting a one-use approval. Stop prevents further levels from starting after the current level finishes, and the result of each level appears in the panel.

**What Apps shows while it checks (UX-T23).** The page asks for the activation states at the same time as the saved list, so a measured card shows its real state without waiting for the others. Above the cards, one line counts the checks («Checking your apps · 3 of 5»; a check that fails counts too), names the apps being checked now and, after 10 seconds, the one that takes longer than usual; it goes away at the end. **Activate** appears only on an app measured since the server started and once its activation state was read; if that read fails, a notice says so and the cards show the connection status. **Refresh** keeps the known states until the new ones arrive. The order is: the wait and the notices, the app cards, the search card, «Apps you can install» and the rest. While the search question has no answer it comes first, with all its text in view; once answered, what was allowed and the way to withdraw it are under **Details**. Paths and official commands are in dropdowns, and each app card has one main button.

**Who prepares the drafts (UX-T28, UX-T37).** A draft is a written proposal that you review before anything is created. Apps and models has a section to choose who writes them. First come your active apps; then the catalog models of Ollama, Gemini and OpenAI that can be used, each with where it runs and whether it may cost money; and folded, «Not set up (N)», the ones that cannot be used now, each with its reason. Choosing an app only leaves it marked in advance for offices, projects and stages: it sends nothing, gives no permission and turns nothing on, and each draft still needs its own press. An app without quota can be marked, because a limit ends by itself. A marked app that cannot be used stays marked with its reason and nobody takes its place: the person chooses another one. In simple mode the section names only the uses of that mode; app recipes and the plan of the Coordinator mode are named in advanced mode.

The choice is saved in `gui-settings.json` under two separate keys, `draft_app` and `draft_model`. Marking an app, or taking the mark off, never deletes the model, which keeps preparing everything an app does not. Choosing a model takes the mark off. The model applies from the next draft, without a restart. The mark is read each time the screen of offices, projects or stages opens, also in another window: a new mark moves the choice at that moment and never later, so a button always goes to whom it names. With no model chosen, or if the chosen one left the catalog, `GUI_NEW_SESSION_MODEL` decides; the section says when a choice is ignored. A request reads the model once and ends with it. Choosing a cloud model is not permission to send: each chat still asks first, the yes travels with the model it was for (`cloud_model`) and another model asks again, and a sensitive area never uses a cloud one.

**Apps that give no list of models (UX-T29).** An app that is connected, turned on and not paused can be chosen even when it does not list its models, as Claude does when only its session is known: it works with its own default model, and no model name is made up. Copilot is the exception and always needs a model. Claude shows four short names after its own model (EXA-T26): Opus, Sonnet, Haiku and Fable. Claude Code takes each one for the newest model of that family, so the list does not go out of date; whether your plan includes a model is up to Claude, which says so when it does not. A new chat starts with «App's default». The office draft also checks the connection of the app; the list of New chat (`GET /gui/api/composer/executors`) only says which apps are on and not paused, and the page compares it with `GET /gui/api/connections`.

**The window that «Do it for me» opens (UX-T30).** The window says in your language what to do, how to know that it finished and when you can close it; the setup commands are the same as before. While it is open, the card asks you to finish there and does not offer to start again. When it closes, the app is always checked again, even if another check was running, and it shows as ready only if that check says so; an exit code stays under **Details**, and a missing one is never read as success.

**An app that already has a session (USO-T16, UX-T32).** Copilot counts as signed in with a current reading of the account's quota or with its local quota cache; a failed, expired or not entitled reading still asks you to sign in. Its first-use notice does not send Antigravity (agy) back to sign in: when the app is ready the card offers **Activate**, or **Resume** when it is paused, because turning it on is where you accept the notice. Nothing turns an app on or removes a pause by itself. **Check again** on Copilot or agy forgets the last failed reading and keeps the good ones.

A model, or an app that is in no box, keeps its card. In advanced mode it is a fold: its 44 px summary shows the name, the state in words and,
while folded, the missing step in one line. A tool with a pending step starts open; the
others start folded. In simple mode there are no tabs and every card is closed: it shows the name, one state
(**Lista**, **Falta instalar**, **Falta iniciar sesión**, **Falta probar**, **Falta activar**, **En pausa** or
**Límite alcanzado**), the quota when there is data, the default model and effort, and one secondary step button
(**Cómo instalar**, **Cómo iniciar sesión**, **Comprobar** for the adapter, **Reanudar**) or **Activar**, the only primary
button. The technical data and the other actions sit in **Detalles**; local and cloud models sit in the folded group
**Otros servicios**. The console steps are unchanged; the lines to copy for an executor are gone, see **Activar** below.
*What each card shows.* Whether the app is installed and its version, its session, its
state (enabled, disabled, or for agy also whether the notice is accepted), the
permission templates, the quota the usage plans report, the reason it is not ready, and
when it was checked. For Gemini and OpenAI, the session line says whether a key is saved.
In simple mode it shows no setting or file name; advanced mode may show both. Open the
card to enter a key. The value is never returned to the page after saving. Ollama shows
whether its local service answers. The templates line is read only: it says whether the template of Claude Code
(`docs/permissions/claude-settings.template.json`) or of Codex
(`docs/permissions/codex-config.template.toml`) is present and whether it is active
(`.claude/settings.json`, `.codex/config.toml`), and that Copilot uses options for each
run and agy its supervised modes. See [Permission profiles](PERMISSIONS.md#what-the-gui-shows).

*Activar (executors).* The card of an executor has one of five states, read from
`GET /gui/api/executors/activations`, and its chip says it:

| State | Chip | What the card offers |
| --- | --- | --- |
| `not_installed` | No instalado | the official instructions, as before |
| `no_session` | Instalado, sin sesión | the guided console to sign in (Windows) |
| `ready` | Listo para activar | **Activar** |
| `active` | Activo | «Activado por ti el …» and **Desactivar** |
| `paused` | En pausa | what changed («Cambió la versión 2 → 3», or «En pausa: la apagaste con "Apagar todos"») and **Revisar y activar** |

**Activar** (and **Revisar y activar**) asks the server for the activation (`POST /gui/api/executors/{id}/activation`) and
shows its fixed note as text; the note is never HTML. The button of the note, **Activar Codex** (or the name of that
executor), is the approval: the page asks for the one-use code (`POST /gui/api/approvals/{id}/challenge`), decides it
(`.../decision`) and then calls `POST /gui/api/executors/{id}/activate`. The page takes the approvals session when it
loads, as the approvals view does; `extensions/apps/activation.js` calls the approval routes itself and does not import
the approvals extension. An expired code, an application that changed between the note and the click, or a page without
the approvals session each give a message that says what to do; **Cancelar** closes the note without deciding.
**Desactivar** turns one executor off at once. **Apagar todos**, above the list in advanced mode and at the foot of the view in simple mode, asks «Detiene lo que esté corriendo y
pone todos en pausa» and then calls `POST /gui/api/executors/stop-all`. If agy was switched off by a file the app did
not write, the card says «Antigravity está apagado por un archivo que no puso la app; quítalo tú para activarlo» and offers no
**Activar**. Both modes show these buttons; the manual line, «También puedes encenderlo a mano en `catalog/models.yaml`»,
is only in the advanced mode. Help keys: `apps.activate`, `apps.activation_note`, `apps.deactivate`, `apps.stop_all` and
`apps.paused`. The rules are in [Only a person turns an executor on](EXECUTORS.md#only-a-person-turns-an-executor-on).

*Codex ACP in «Apps y modelos».* Codex ACP is the way **Talk live** («Conversar en vivo») of the box of Codex, and its part of «Detalles técnicos» (**Technical details**) shows five facts apart:
installed, compatible, authenticated (empty until a session has opened), activated and the default transport, which is
CLI. The adapter version and protocol show only while they belong to the executable that is installed now. The step
that is missing comes first:

- **Install.** “Install” opens a panel with the exact command (copyable), its version, its license and its source as
  an ordinary link. The app never runs the command: you run it in your own console and then press “Check again”. In
  simple mode this step only says it belongs to advanced mode.
- **Check.** “Check” (or “Check again”) asks the installed adapter to introduce itself and nothing else. It never
  activates or signs in. “Activate” does not appear until the check is done; if the executable changes later, that part
  asks for a new check and the saved activation is not paused for that. Until an adapter answers, “Compatible” says
  “Not checked yet”; “No” means it answered with a protocol version the app cannot use. If the check fails, that part
  says why beside the button (it did not answer in time, it closed without answering, it could not be opened).
- **Activate.** “Activate” works as for every executor: a fixed notice, its fingerprint and the one-use approval that
  only you can press. No agent accepts the notice.

Once Codex ACP is activated, choose an office and area (the same ones the sidebar lists). **Area consent** is read per
package and, until it is configured, that part offers “Configure area consent” with the switch “Allow file writes in
this area”. The server finds the office and area from the package; the page never sends them. The note beside it is
fixed: consent does not activate executors, allow paid usage, or expand the working folder.

The consent for file writes is a switch with its visible label. With the area chosen, “Start conversation with Codex
ACP” is a link that only navigates to the conversation view for that package (`#new/acp-new/<package>`); Apps has no
text field. There you see the package, the permissions notice if the area has no consent, and the box for your first
message. “Start conversation” sends it and replaces that entry with the live thread (`#new/acp/<id>`), so Back does
not return to an empty form. If ACP is not available, either that part or that view says “ACP unavailable” with the
reason and keeps “Choose CLI” visible; it never changes transport by itself. In simple mode Codex ACP uses the name
“Codex live” («Codex en vivo»), and those two texts are “Live conversation unavailable” and “Use the installed app” (USO-T19).

*The ACP thread.* The header has “Refresh” and the usual shortcuts. Messages, thoughts (folded), tools with their
status, changes, plans, session usage, the end of each turn and errors appear in order and continue from the last one
received after a reconnection. Everything the agent writes is plain text: paths are shown whole and nothing is opened
or run. “Cancel turn” appears while a turn runs; otherwise a box and “Send” start another turn. If the area has no
consent, the thread says once that permissions are denied and links to «Apps y modelos». The agent session lives in memory: a
restart ends it, and the thread says so without retrying. The live conversation warns when the app offers no recognized read-only mode. If the app refuses a requested mode, the start page explains whether reading or bounded writing was requested. When a mode switch stops a turn, the same explanation appears in the live and saved conversation and tells the person to start another one.

**A message that looks like it has a secret (SEC-T22).** Before the first message opens the app, and before each next one, the program looks for passwords and keys. If it finds one, nothing is sent or saved: the page says so, names who would have received it, shows a masked sample and links to that request in «Aprobaciones». The text stays in its box, only in the memory of the page. After you approve, press “Send” or “Start conversation” again: nothing is sent by itself. The approval is used once and is for that exact text, app and area. With `EGRESS_DEFAULT=block` there is no approval: take the secret out of the text.

*Saved ACP conversations.* The Codex ACP section in Codex's box lists the conversations saved on this device, with their area, date and
number of messages, and marks a file that cannot be read. It also holds the switch “Keep the history of this area”,
which shows what the server reports: areas classified non-sensitive save by default, and every other area saves only
after you turn the switch on. The switch can be set before the area consent and is saved apart from it: it creates no
consent and gives the agent no permission. Changing the switch closes the area's open conversations. Turning it off
stops saving and offers to delete what the area already saved; nothing is deleted unless you press the button.
“Delete all conversations” there and “Delete this conversation” in the thread ask first, and cannot be undone.
A saved conversation opens read only: you can read it and delete it,
but not continue the agent session, and a link starts a new conversation in the same area. History shows for
30 days and is deleted from this device at a start at least one day later; the app neither shares nor encrypts it. Recognized secrets are redacted before saving, but
detection uses patterns and cannot guarantee that every secret is found. The thread says when secrets were redacted,
when the last turn did not finish, and when a turn was not saved or the 2 MB limit was reached.

*Your own ACP agents.* In advanced mode, «Apps y modelos» has **Add an agent**: a name, the full path of the program
and its arguments, one per line. In simple mode a line says it is an advanced option and links to «Ajustes». A
fixed note under the form says that adding an agent does not turn it on, that whoever wrote the program decides what
it does, that ACP is a protocol and not isolation, and that the framework only lets it read and write what the area
allows. Arguments are literal and the text of your tasks is never one of them; when the server refuses a field, the
form says why and names the argument by its position. A new agent is listed as “Disabled” with “Check”, “Edit” and
“Remove”. “Activate” appears after a compatible check and uses the same fixed notice and one-use approval as every
executor; nothing presses it for you. Changing the program or an argument pauses the activation and clears the check,
and the form says so before saving; changing only the name does not. If the program file is replaced or modified, the
activation pauses and the card says what changed. “Remove” asks first, closes the agent's open conversations and
deletes its activation; its saved conversations stay. An entry that no longer passes the rules is shown as not valid,
with its reason, and can only be edited or removed. “Start a conversation” appears on an active, valid and checked
agent and opens the same ACP thread, titled and labelled with the agent's name. The agent serves conversations in the
app only, never workflow steps. A saved conversation of your own agent is listed in the saved-conversations list of Codex ACP and opens under
that agent's name, or as a generic agent if it was removed; conversations saved before this change still open as Codex
ACP until they expire.

*Command-line recipes.* In Apps and models, advanced mode offers Add a command-line app below Add an agent. The person names the recipe, chooses the program through the native file dialog, explicitly reads its help, optionally requests an AI draft, reviews arguments, models, effort levels and each flag's help line, saves, then activates with a one-use approval note. Help stays in memory; changing the recipe or program pauses activation.

*Probar conexión and the provider certificates.* A model card has **Probar conexión**
(`POST /gui/api/connections/{id}/probe`). It makes one request that generates no text:
the model list of Gemini or OpenAI, or Ollama's health. It runs only when the person
presses it; **Volver a comprobar** and the list still make no call to Gemini or OpenAI.
An antivirus or a proxy that inspects TLS makes a provider fail with a certificate error
(`reason: tls_certificate`, for every provider). The row then carries
`tls_fix: {"trust": "system", "label": ...}` and the card shows **Usar los certificados de
Windows** (**Usar los certificados del sistema** outside Windows), in both modes.
Pressing it sends `POST /gui/api/connections/{id}/tls-trust` with `{"trust": "system"}`:
the server writes `provider_tls_trust` in `gui-settings.json`, records the event
`provider.tls_trust_changed` (`connection_id`, `from`, `to`), drops the cached provider
clients and probes again. It is the person's decision about whom to trust; nothing in the
framework presses it. **Volver a los certificados de siempre** writes `certifi`. The GUI
never takes a file: `file:<path>` (a PEM of your own) goes in `.local/.env`, in the
advanced mode, and the server answers `422` to it. The setting covers the HTTP clients of
Gemini, OpenAI and Ollama, not the executors; see
[Provider certificates](BACKENDS.md#provider-certificates).

*The step that is missing.* Each card gives one step, never the whole list:

- **Install or sign in.** **Abrir consola** asks for confirmation first. The
  confirmation names the fixed, dated official command (winget or npm, never a remote
  script) and its source, and only **Confirmar y abrir consola** sends
  `POST /gui/api/setup/console`; **Cancelar** sends nothing. The server opens a visible
  Windows console that shows the command and waits for the person to press Enter in it,
  so nothing runs hidden. The request does not wait for the console: the server answers
  `202` with a console id as soon as the console opens, and the view asks
  `GET /gui/api/setup/console` every 4 seconds until the state is `closed` (the card then
  shows the exit code and the app is measured again) or `failed`. Only one console can be
  open at a time, and the lock is held until it closes. After installing Claude, the
  console also checks its publisher signature. The view never reads what is typed in the
  console.
- **Copy instead of open.** Where the console is not available, the card shows the same
  command with **Copiar** to run in your own terminal: on a system that is not Windows,
  when `GUI_ALLOW_LAUNCH` (`gui_allow_launch`) is `false`, and after a refusal.
- **Key.** In simple and advanced modes, open the Gemini or OpenAI card, enter the
  provider key, and select **Save key**. The GUI saves it in the local `.env` file read by
  `Settings`; the API never returns its value. Restart the app before checking the
  connection. OpenAI keeps its current enabled setting unless you explicitly select
  **Enable OpenAI** when saving. Advanced users may still edit `.local/.env` directly.
- **Enable.** The card shows the exact lines to add, with **Copiar**: for an executor,
  `enabled: true` under `executor_routing` in `catalog/models.yaml` and, for agy, the
  notice line in `.local/.env` with the notice text; for OpenAI, `OPENAI_ENABLED=true`.
  **Copiar** writes nothing to any file: pasting them and restarting is the person's step
  (see [Choosing and launching from the GUI](EXECUTORS.md#choosing-and-launching-from-the-gui)).
- **Information only.** agy has no install button and no sign-in command: the card says
  to install it from its official distribution and to sign in yourself, because its
  session cannot be checked without spending quota. A Copilot session is known only
  through its quota cache (see [Limits](#limits-sin-comprobar-and-copilots-cache)), so
  its card offers the sign-in console as optional.

**Volver a comprobar** measures that one tool again through
`POST /gui/api/connections/{id}/check`, without generating with any model, and is the
step to use after installing, signing in or restarting. When a console closes, the
card rechecks that tool by itself; a path added to `PATH` by an install can show only in consoles
opened afterwards. That recheck also waits for the consent: until the answer is **Search
once**, the console closes without measuring the tool again and the row keeps saying
"Not searched yet".

*Limits.* The GUI installs nothing by itself and signs in to nothing: it opens a console
for the person, who presses Enter. The consoles enable no executor; only the person turns
one on, with **Activar**, and that is the only way agy's notice is accepted by the app. The GUI
never writes a key or token, or touches the apps' own settings or the Google account. The console
exists only on Windows. The reasons and the quota text come as the services report them,
so one can appear in English. See [Install and sign in](EXECUTORS.md#installing-and-signing-in-to-an-executor)
for the command line.

**Sessions** is the advanced-mode view; in simple mode it is **All conversations**.
Both show the same read-only, paginated list of Claude Code, Claude Desktop,
Codex, GitHub Copilot, and framework-run sessions. A single search applies as
you type across titles, office names and IDs for runs from office bundles,
project names, titles and IDs for runs and linked tasks, folders, source apps,
and linked task IDs when available; it never searches conversation messages.
The same server-side `text` filter is used by
`multiagent sessions list --text`, so the CLI and GUI stay in parity. The other
session filters remain under a collapsed **Filters** section in both modes.
Details include subagents; keyboard navigation and live follow over
server-sent events (SSE) are supported.

**Folders whose chats are shown.** With no folder allowed, the list shows «Choose the folders whose chats you want to see» and a **Choose folder** button. The button opens the folder window of the computer; the list is read again when a folder is chosen, and canceling changes nothing. With folders, the same button is **Add folder**, under the filters. The folder is also added as a project folder in «New chat», with read permission only (one that was already there keeps its permission), and any warning about it (for example, that it is too broad) is shown. The `gui_session_roots` setting still works: its steps and example are in the folded **Details for administrators**, which opens by itself when the computer cannot show a folder window. The sidebar links to this screen when there are no app chats to show.

**Session titles and simple mode.** Each session shows a short title. When the framework launched the session from a task, the title is the task's own: the first line of what the person wrote, cut at 60 characters on a word boundary. An app keeps the first prompt it received as its title, and for a framework task that prompt is written by the framework, so it is never shown: a chat that has only that prompt reads «Task from the framework». In simple mode, opening a session shows the title, state, app, folder name (the full path is in the tooltip) and how long ago it changed, then the conversation: what the person asked and the answers. IDs, models, tokens, system notes, usage records and unknown records stay out; a closed line counts the hidden records and the reading notices, and tells the person they show in advanced mode. The prompt the framework wrote for an app is a closed line that opens to show its text. Advanced mode shows everything as before.

**Sessions of a draft (UX-T31).** The sessions an app opens to prepare a draft are internal. Simple mode leaves them out of the sidebar, the list, the recent conversations and the search; advanced mode lists them as «Internal draft». Nothing is deleted.

**Shortcuts in the conversation header.** The header of a session and the
header of a run thread share one row of links to the views that hang from the
conversation: *Agent tree* (advanced mode, when the conversation has agents),
*Project* (when the conversation is known to belong to a project), *Usage*,
and *Map* (advanced mode). Each one is a normal link (keyboard, middle click
and Back work). A link whose view does not exist in the current mode, or that
has no destination, is not drawn. On a narrow screen the row folds into a
*More* button. *View the run*, *Refresh details* and *Open in app* stay where
they were.

The **agent tree** is available at `#tree/<session-id>` from a session's
«Árbol de agentes» link. It places the session above its children, shows
available status, model, level, elapsed time and token data, and offers a
filter for active agents, a selected-node detail and a short change log. It
refreshes from `GET /gui/api/sessions/{id}` and
`GET /gui/api/sessions/{id}/children`, follows the children SSE stream, and
polls every 10 seconds as a fallback. The tree supports arrow-key navigation,
Home/End, Enter/Space to select and Esc to clear the selection. It does not
claim to show every delegation or review relationship.

**Agent tree.** Above the tree, three figures summarise the session: how
many agents are active out of all the orchestrator launched, the tokens used
by the orchestrator plus its agents, and the share of the input that came
from the apps' cache. When some app does not report tokens the total is
marked «partial»; when none reports cache reads the share says «no data».
Each level (T1 to T4, or «Level unavailable») shows a bar with its share of
the agents' tokens; the shares add up to 100 %, and the percentage is always
written next to the bar. «Back to orchestrator» returns to the root
conversation. For a framework run whose steps the session reader does not
list, the tree draws the run's steps as nodes; steps do not report tokens,
so those show as unknown. The per-agent effort is not shown.

The **Uso** view (`#usage`) has **Planes**, **Global** and **API y presupuesto**
tabs. It reads `GET /gui/api/usage/plans`, `/gui/api/usage/tokens` and
`/gui/api/usage/costs` for plan measurements, token totals by app, model, level
and role, and estimated framework provider costs with price evidence. Missing
and reset measurements stay unavailable rather than becoming zero. The budget
and its Warn or Cut mode are set in **API y presupuesto**, described below; the
view does not calculate budget percentages.

**Usage.** The Usage screen has four sections: Plans, Overall, API and budget,
and Continuity. Both modes show all of them. Above the sections, one sentence
per app with a plan compares what you have used with the time that has passed
("On track", "Going fast", "Little left"), or says "no data". It is worked
out from two percentages, without a model and without predicting a date. In the
simple mode the sections are folded under "See details"; in the advanced mode
they are tabs. Each section has an address: `#usage/plans`, `#usage/global`,
`#usage/costs` and `#usage/continuity`. `#usage` alone opens the first tab in
the advanced mode and leaves every detail folded in the simple mode.

**Usage and Jobs at once.** The Usage page has two tabs: **Usage** (`#usage`) and **Jobs at once** (`#usage/at-once`, the same card as before, under one name in its tab, title and help). The tab is in the address, so Back returns to the other one, and the sidebar keeps Usage marked on both; the old `#concurrency` address opens the second tab. Each app is one card with its windows (for example Codex with «Five hours» and «Week»), each with its reset: «today at 18:00» or the date. A line above the cards names the window closest to its limit, only when it is past 50 %. «More detail» is a button that opens the plans, overall and cost sections. In the advanced mode, **Jobs at once** lists the budgets for API keys, each with its provider or project and whether it covers a month, a whole project or one run. It only reads them: they are changed in **Usage**, under **API and budget**. When a limit is reached, a job can move to another app without asking you only if **Continuity** allows it; there you can choose to always ask first.

**Fast to reopen, careful with the pace.** The page keeps what it read from each local chat and reads only the part added since, so opening Usage again does not reread unchanged chats. A window says that it is too early to calculate the pace before 10 % of its period has passed, gives a plain warning instead of a figure when the projection goes past 100 %, and shows no pace once the limit is reached.

In API and budget you set a monthly amount in USD for each API provider and
choose Warn or Cut. An empty amount means no budget; 0 means do not spend. Cut
pauses a call that would go over the amount, or while its cost or the cost of
earlier calls is not known, until a person approves it. The page of the pause
tells every reason, and an approval covers only that call; for earlier calls
with no known cost, the same job does not ask again until there is one more
or you change the budget. Where there is no job to pause, as in a draft or a
new chat, the call is not made and the message says whether a higher amount
helps or only Warn does. In Continuity
you choose what happens when a limit is reached (Manual always asks;
Semi-automatic waits when the limit resets soon and otherwise hands the task to
an app you marked "No prompt", asking you in every other case), how long a wait
is acceptable before another agent is suggested, and which apps may take over.
Below them, the switch "Keep going by itself with another model or app when a
limit is reached" is off until you turn it on. With it on, a task stopped by a
new limit goes at once to the best app you marked "No prompt", without waiting
for the threshold; each hand-off leaves a notice in the Continuity card of the
session ("Codex reached its weekly limit. Claude (Sonnet 5.5) continued without
asking, by automatic continuity, at 12:40."). Turning it off brings back the
saved mode. Each form says where its current values come from (this GUI, the
environment, or the defaults), and sends nothing until something changes. Three
rules are fixed and shown as a note, with no control: at most one hand-off per
run, a running step or an integration is never cut, and it never moves to paid
extra usage or a paid API without asking. These settings do not enable
executors, do not allow paid usage, do not raise the budget and do not add
destinations.

The **Evaluación** view (`#evaluation`) is read only. It lists the evaluation sets
that have saved runs, each with its latest score, whether that run was Mock or
live, and its state against the set's baseline: «Regresión» (the latest run
regressed), «Sin línea base» or «Al día». Opening a set (`#evaluation/<set name>`)
shows its saved runs and compares the latest one with the baseline: each case as
regressed, improved, changed or unchanged, the cases found in only one run, and
what changed in the fingerprint (agent or prompt, workflow, models, or the set).
A regression is a result of the comparison, not an error. The view never runs a
set or sets a baseline; use `multiagent eval` or the API for that. It reads
`GET /gui/api/evaluations`, `/evaluations/runs?set_name=`, `/evaluations/runs/{id}`
and `/evaluations/comparison?set_name=`; the sets are read from the newest 1000
saved runs. See `docs/EVALUATION.md`.

The **Equipos** view (`#teams`) lists the bundles that define a team (`team.yaml`),
each with its approved version and its latest pending proposal. Opening one
(`#teams/<bundle>`) shows its organization chart as a nested list, one item per
position with its purpose, its occupants and its state written out («Ocupado»,
«Vacante» or «Pendiente de aprobar»; a position the proposal removes is marked),
the reviews and delegations apart from the hierarchy, and a notice when the team
has several roots. The Mermaid text of the chart sits in a code block with a
«Copiar» button; the view draws no diagram and loads no Mermaid library. The
versions table opens the diff of each version. A pending proposal can be approved
or rejected, each behind a confirmation with an optional note; the server records
the decision as `user:operator` on the `gui` channel (the page cannot choose
either), and the view then reloads and shows the result or the service error as it
came (for example `invalid_state` when the proposal was already decided). Proposing
a version stays in `multiagent team propose` and the API. It reads
`GET /gui/api/teams`, `/teams/{bundle}/versions`, `/teams/versions/{id}` and
`/teams/{bundle}/org-chart?version_id=`, and decides with
`POST /gui/api/teams/versions/{id}/approve` and `/reject` (body `{"note"?}`). See
[`TEAMS.md`](TEAMS.md).

The **Planes** view (`#plans`) lists saved plan proposals (filterable by
status: proposed, approved or rejected) with their group, revision, task count
and creator. Opening one (`#plans/<id>`) displays its tasks, dependencies,
workflow/bundle, `preferred` assignee and revision history. While a proposal is
still `proposed`, an operator can edit its tasks, reassign one task
(`preferred`, `workflow` or `bundle`), approve the visible revision (creating
the group/tasks and advancing ready ones) or reject it, each behind a
confirmation box with an optional note; the server sets the actor to
`user:operator` and the channel to `gui`. Edits, reassignments and approvals send
the displayed `revision` as `expected_revision`: on a `409` conflict (stale
revision, closed proposal or existing task id) the view notifies the operator
and reloads the proposal. It reads `GET /gui/api/plan-proposals` and
`/plan-proposals/{id}`, and acts via `POST /gui/api/plan-proposals/{id}/edit`,
`/reassign`, `/approve` and `/reject`.
An approved proposal shows **Avanzar plan**. After a confirmation it calls
`POST /gui/api/plan-proposals/{id}/advance` (no body; the server fixes the actor
and channel as above) and says which tasks moved, or that there was nothing to
advance, which is not an error. It advances once: press it again after a task's
run finishes. If a bundle's tasks use `role:` steps and its team is not approved,
approval is refused with `team_not_approved` and nothing is created; approve the
team first (see [planning](PLANNING.md#approve-the-team-first)).
See [planning](PLANNING.md) for proposal creation, approval, execution, and
current limits.

The **Mapa** view (`#map`) combines projects, stages and tasks with linked
sessions and their children. `GET /gui/api/map?project=<id>&only=active|all`
returns the read-only map; the project filter is optional and `only` defaults
to `active`. The view offers tree and list presentations, active-only and
finished-item folding, and a manual refresh. It follows the child streams of up
to 300 sessions, coalesces refresh requests and polls every 10 seconds as a
fallback; stable node identities let it reconcile new snapshots while keeping
unchanged rows. It shows only allowlisted titles and state, never private child
labels. Nodes and relation chips are keyboard-focusable and have text labels,
reduced motion is respected, status is not conveyed by color alone, and the
palette is checked for text contrast of at least 4.5:1 in light and dark themes.

**Work map.** The map opens as a list with a summary line on top: active
projects, tasks in progress, in review and blocked, tasks done out of the
total, and tokens (shown only when a session reports them). Filter by
project, stage or app with the selects above the list; the choice is kept in
the page address, so you can share the link or go back with the browser's
Back button. "What is left" keeps only unfinished tasks and, in the list,
puts first the ones that hold up the most other tasks. The "Tree" button
draws the map with its relations, with the same filters. The layout you pick
is remembered in this browser.

**Projects view.** The Projects view follows sequence-only change notices
for the selected active project and reloads its existing read route at
most once per second. Network failures and timed stream closures trigger
a 10-second polling fallback while the stream reconnects with its latest
sequence cursor. Polling stops when the stream reconnects or the project
becomes unavailable. Leaving the view or selecting another project closes
the stream. Refresh remains available.

**Projects: Overview.** The Overview opens with a strip of figures
(stages, tasks done out of those that count, weighted progress, tasks in
review, blocked tasks, and what is left), a bar with one equal piece per
task (one per stage when a project has more than 60 tasks), and the usual
count by state. "What needs your attention" starts every row with its
verb: Review, Verify, Reply or Unblock. A table lists each stage with its
state, a small bar, and "n of m" tasks done; advanced mode adds the
weighted progress, the plan and the date of the last change.

**Segmented work progress.** When a project or a task group has two or
more tasks, a read-only view reads `GET /gui/api/work-progress` (with
`project=<id>` or `group=<id>`) and shows the goal, one piece per task, the
weighted percent, what runs now (its app and elapsed time), what waits for
the person, up to five next tasks, and a short note per task. In Overview it
replaces the older bars only when it has segmented data; "What needs your
attention" and its actions stay. Task groups show the same view above their
task list. The project view refreshes on change notices; Tasks reads it every
10 s while it is visible and does not redraw an unchanged sequence. Its links
open Tasks or Approvals; the view never approves or starts work.

**Hiding stages.** In long projects, each stage has a Hide button in the
table and in the Stages tab. "Hidden stages (n) · Show" brings them all
back, and "Hide finished stages" hides the closed ones in one tap. The
choice is kept per project in this browser only; nothing is stored on the
server. Hiding a stage does not delete it or change any figure, and a task
in a hidden stage that waits for you still appears under "What needs your
attention".

**Shared bar.** The bar is a shared component (`js/segment-bar.js`): one
image with a spoken summary, equal pieces, and the state also given in
words.

**Progress bar in threads and Context.** A run thread, a plan thread, the
"In progress" group of the Context panel and the project card there use the
same bar. It is drawn only from data the view already has, with at least two
pieces; nothing is requested for it and no percentage is invented. Finished
pieces are filled, pieces not started are outlined, and the line under the
bar names the current step and its state ("Step 3 of 7 · Failed"). A plan
thread has its bar once the plan is approved, one piece per task. A run
thread gets the run's list of steps with every page it reads, so a run that
never stops has its bar too. A step that had a stop counts as done only once
it has finished after that stop, or when you approved its result in that
thread; after a decision taken elsewhere the bar hides until the next stop.
The project card counts tasks by state, finished ones first, and also shows
the weighted progress, the same figure as the Summary, when the project has
one.

**Cost and timeline.** The project Summary adds two figures, Tokens and API
cost, summed from the calls the framework recorded for the project. A call
that reported no tokens makes the figure "Partial", and a call with no price
evidence is "No known price"; each currency is shown on its own and the quota
of an app's plan is never added. In advanced mode the table of stages adds a
tokens and cost column. "Timeline" is folded by default: one row per stage
with its planned start and end and its real closing; a stage that closed after
its planned end says how many days late. Without planned dates only the real
closings show. It is not a forecast and promises no end date.

**New project.** **Proyectos** has a **Nuevo proyecto** button that opens an
empty box: it offers no ready-made project. Say what you want to achieve,
choose who prepares it, and it is drafted once as stages with tasks.
Before a remote model gets the text, the box names the model, says that the
text leaves this computer and that the project will be private, and names a
local model if the catalog has one; nothing changes by itself. The box asks
once while it stays open, and asks again if the model changes or the box is
closed. The card shows the stages and tasks, what the project rules could not
verify, and two buttons. **Crear proyecto** is the only thing that creates
anything, and only the draft on screen. **Cambiar algo** drafts again with
your correction, as many times as you want. If no app is turned on to do the
tasks, the card says so and links to **Apps y modelos**. To add a stage to an
open project, see **Add a stage** below. See
[Planning](PLANNING.md#create-a-project-by-talking).

**Add a stage.** An open project shows **Add a stage**. It opens the same
conversation box as **New project**, empty; the only choice is who prepares it, and the
stage always goes to the project on screen, whose id travels only in the route.
Say what the new stage should cover; the request, the project title and the
titles of its stages go to whoever you choose, which drafts
one stage with its tasks, and a remote model asks first, as in **New project**.
The card shows the stage and its tasks, what could not be verified, and two
buttons. **Add this stage** is the only thing that writes, with the preview's
fingerprint and the project revision; **Change something** drafts again with
your correction, as many times as you want. The new stage goes at the end of
the project and starts unauthorized: its tasks stay pending until you authorize
it. If the project changed meanwhile, nothing is added: the card stays, and the
stage is checked again once, without a model, against the new version of the
project; **Add this stage** is still yours to press. If a stage or task with
the same id already exists, nothing is added and the card shows the problem;
use **Change something** to fix it. A run thread has no **Add a stage** of its
own; its **Project** link leads to the project view.

**Who prepares a project or a stage (PRY-T17).** Both boxes ask **Who prepares it?**, with the same
chooser as **Create an office**: the AI model set up here or one of your installed apps. What cannot
be used now stays in view, off, with its reason. Choosing sends nothing. With an app, the button
names it (**Draft the project with Claude**) and a note says which text it receives and what that
does not allow: it cannot see your folders, change files, create anything or start a task. Each
press is one run and counts toward your usage limit. **Stop waiting** lets you go on, but the app
finishes on its own. With an app, a project has at most 20 tasks in total and a stage at most 12; an
answer that does not fit, does not have the expected shape or looks like it has a password is left
out with its reason. **Draft again** sends the draft and your correction to whoever is chosen then.

**Project page of a folder** (UX-T12, simple mode). The name of a group in **Proyectos** opens
`#folder/<folder id>`; a group with no registered folder still opens **Nuevo chat**. The header has the folder's
name, whether agents may only read or may edit there, **+ Nuevo chat aquí** (it opens `#new` with that folder
chosen, and is the one main button) and a **⋯** menu. **Chats** is always there and lists the folder's chats with the
same rows and routes as the sidebar, with the earlier chats, reviews and analyses under the chat they belong to.
**Avance** shows only when the folder's project name is the key of a board that
has at least one stage; it draws the board's own view without its project selector. **Tareas** shows only when the
folder has at least one task group; it draws the tasks view, and **Aprobar** and **Pedir cambios** work as they do
at `#tasks`. **Vincular un tablero**, in the **⋯** menu, saves the board's key as the folder's project name with the
same `PATCH /gui/api/project-folders/{id}` that saves its office and area, and **Quitar el vínculo** saves none. It is
the person's click and no agent changes it. A Coordinator chat started in the folder uses that name as its project
name too. An unknown folder shows «No se encontró esta carpeta» and a link to **Nuevo chat**. `#project/<id>` and
`#tasks/<folder id>` open as before.

The token-protected GUI routes these views use:

| Route | Purpose |
| --- | --- |
| `GET /gui/api/sessions/counts` | Session totals by source and status. |
| `GET /gui/api/sessions/{id}/children` | Child agents for the right panel, tree and map. |
| `GET /gui/api/stream?session=<id>&only=children` | Lightweight child-change notices. |
| `GET /gui/api/stream?project=<id>` | Sequence-only change notices for one active project. |
| `GET /gui/api/map?project=<id>&only=active\|all` | Project, task and linked-session map. |
| `GET /gui/api/work-progress?project=<id>` or `?group=<id>` | Read-only progress for segmented work (two or more tasks). Requires the GUI token. |
| `POST /gui/api/projects/draft`, `/projects/plan`, `/projects/create` | Draft a project from a request (`gui_new_session_model` or, with `executor_id`, an active app; once per draft), preview it with `projects.plan` and its `plan_sha256`, and create it only with that hash; the actor (`user:operator`) is fixed by the server. See [the API](API.md#gui-routes-local-token-protected). |
| `POST /gui/api/offices/draft` | Draft an office from a request or a correction. With an optional `executor_id`, `model` and `effort` (UX-T33), an active app prepares it instead of the drafting model (OFA-T12): the route checks the app, refuses secrets and texts that are too long before the click, and needs a one-use launch click bound to that app, model and exact input (`approval_id`). The app runs read-only in a task folder of the framework for at most 180 seconds (360 with `xhigh` and 540 with `max` or `ultra`); its answer is only text and is checked before it can be staged for the usual installation approval. A limit says when it resets, and a correction returns the areas and rules it left out (`missing_areas`, `fewer_rules`) |
| `POST /gui/api/offices/{office_id}/export/draft`, `/export/preview`, `/export/download` | Draft a screened export of an office from a request, check the chosen package, and build the `.zip` only on download. See [the API](API.md#gui-routes-local-token-protected). |
| `GET /gui/api/offices/stage/{stage_id}/checks`, `POST /gui/api/offices/stage/{stage_id}/explain`, `/rehearse` | Read the fixed report of a staged package, ask a model to explain it from screened text, and rehearse its flows once in Mock in a disposable folder. While a package whose tools write files has not been rehearsed, `POST …/install` answers `409 rehearsal_required`. See [the API](API.md#gui-routes-local-token-protected). |
| `GET /gui/api/usage/plans`, `/usage/tokens`, `/usage/costs` | Plan measurements, token totals and estimated costs for Uso. |
| `GET /gui/api/evaluations`, `/evaluations/runs`, `/evaluations/runs/{id}`, `/evaluations/comparison?set_name=` | Evaluation sets, saved runs and the latest run against the baseline (read only). |
| `GET /gui/api/teams`, `/teams/{bundle}/versions`, `/teams/versions/{id}`, `/teams/{bundle}/org-chart` | Team bundles with their approved and pending versions, versions with their diff, and the org chart with its Mermaid text. |
| `POST /gui/api/teams/versions/{id}/approve`, `/reject` | Decide a proposed team version with an optional `note`; the actor (`user:operator`) and channel (`gui`) are fixed by the server. |
| `GET /gui/api/plan-proposals`, `/plan-proposals/{id}` | List saved plan proposals (optional `status`, `group_id`) and read one proposal with its tasks and history. |
| `POST /gui/api/plan-proposals/{id}/edit`, `/reassign`, `/approve`, `/reject` | Edit tasks, reassign one task, approve or reject a plan proposal; `user:operator` and `gui` are fixed by the server. |
| `POST /gui/api/plan-proposals/{id}/advance` | Advance the plan of an approved proposal once («Avanzar plan»); a proposal that is not approved is a conflict, and nothing to advance is not an error. |
| `GET /gui/api/threads/runs/{run_id}` (`?after=<cursor>`) | The conversation of a run for «Nuevo chat» (`#new/run/<id>`): launch, steps, messages, stops with the actions the server accepts, and the final output, rebuilt from the stored events (read only). |
| `GET /gui/api/threads/teams/{version_id}` | The thread of a team version (`#new/team/<id>`): its card and one stop with Approve and Reject (read only; the decision uses the teams routes). |
| `GET /gui/api/threads/plans/{proposal_id}` | The thread of a plan proposal (`#new/plan/<id>`): tasks and inputs, bundles without an approved team, and the run of each task once approved (read only; the decision uses the plan-proposal routes). |
| `GET /gui/api/runs/{id}/messages` (`?after=`, `?limit=`), `POST /gui/api/runs/{id}/messages` | The messages of the person's inbox for a run, and writing one (`{message_id, kind: note\|adjust\|interrupt\|cancel, text}`). The actor (`user:operator`) is fixed by the server, the post is idempotent by `message_id` and only appends; it answers `409` `availability_disabled` while the availability policy is off. It never approves anything. |
| `GET /gui/api/tasks/{id}/messages`, `POST /gui/api/tasks/{id}/messages` | The same for a task, read by its background attempt. |
| `GET /gui/api/inbox/policy` | Whether the availability policy is on and, when it is not, the reason (read only). |
| `GET /gui/api/pending/background` | Runs that are `running` or `queued`, for «En fondo» in «Pendientes» (read only). |
| `GET /gui/api/runs/{id}/tool-approval/preview?permission_request_id=` | Content and diff of a pending `file.write` approval, only when the rebuilt arguments match its fingerprint; writes nothing. |
| `GET /gui/api/connections`, `POST /gui/api/connections/{id}/check` | Connection facts for the seven model providers and executor apps (`?cached=1` returns only what is known, without measuring), or a fresh check of one; no model is called and no key value is returned. |
| `GET /gui/api/connections/discovery`, `PUT /gui/api/connections/discovery` | The person's answer to **Search for apps on this computer** (`{answer, at, by}`, read only), or saving it (`{"answer"}`, `accepted` or `declined`, GUI token only; with `"measure": false` it answers at once and the page checks each app itself, showing the progress); saving `accepted` makes the first measurement and answers it with the connections. No `/api/v1` route or CLI command writes it. |
| `POST /gui/api/connections/models/refresh` | Ask one app (`{"app": "<id>"}`) or every app that can say it (`{}`) which models it offers, now and without spending quota. GUI token only. |
| `POST /gui/api/connections/{id}/lift-pause` | Lift the saved pause of Claude, Codex, Copilot or Antigravity, with an optional `{"reason"}` (up to 200 characters); any other id answers 404. It answers whether there was a pause (`lifted`), how many jobs waited (`held_tasks`, only the number) and the app read again (`connection`, `null` when it could not be read). No model is called. GUI token only. |
| `GET /gui/api/setup/status` | For «Apps y modelos»: whether launching is allowed (`gui_allow_launch`) and the console is supported, the read-only presence of each permission template, and the fixed, dated install and sign-in plans (read only; no template file is read, only checked for presence). |
| `POST /gui/api/setup/console` | Open the visible Windows console for a fixed `install` or `login` step of a tool; the body is only `{"id", "step"}` (any other field is 422, an unsupported step 400). It answers `202` with a `console_id` as soon as the console starts, without waiting for it to close (`200` when the step has nothing to open). It answers `403 launch_disabled` when `gui_allow_launch` is off, `409 console_already_open` while another console is open and `409 launch_unsupported` outside Windows. |
| `GET /gui/api/setup/console` | State of the latest console: `none`, `open`, `closed` (with the exit code and the new measurement) or `failed` (read only). |
| `POST /gui/api/executors/launch` | Launch a «Sesión única» task with an executor; the body needs `confirmed: true` (otherwise 409 `confirmation_required`) and Copilot needs a `model`. It creates the task and calls the executor service with its checks. An optional `launch_ref` (32 lowercase hex) names the task `gui-executor-<launch_ref>`; a reused one answers 409 `launch_ref_used` and creates nothing, a malformed one 422. It grants nothing. Besides the token and `confirmed: true`, every launch needs the person's one-use click (SEC-T09): without `approval_id` the route answers 409 with `reason` `user_click_required`, `cause` `executor_launch_click` and an `approval_id`, and creates nothing; the browser session records the decision and the same body goes again with that `approval_id`, within 120 seconds. See [Executor applications](EXECUTORS.md#choosing-and-launching-from-the-gui). |
| `GET /gui/api/executors/launch/{task_id}` | Status of that task and its attempts, for the follow-up in the chat, also while the launch request is open (404 until the task exists; read only). It also returns `request`: the title (a short one from the text when the task kept the old fixed title), the objective, and the `executor_id`, `model`, `effort` and `folder_id` the launch used, so its chat can be opened again. It also returns `review`: the newest reviewer of the task (`task_id`, `state`, `executor_id`, `verdict`), or `{reviews: <task id>}` on a reviewer, else `null`. |
| `POST /gui/api/executors/launch/{task_id}/review` | Ask another app, or the same app with another model, to review the result of a launch (ORQ-T71b). The body needs `confirmed: true` and `executor_id` (Copilot also needs a `model`); `model`, `effort`, `launch_ref`, `accept_quota_warning`, `analyze`, `rounds` and `approval_id` are optional and nothing else is accepted, no actor. It needs the same one-use click as a launch (409 `user_click_required` with an `approval_id` first, nothing created), and with `analyze: true` that one click covers the whole chain. That click is also bound to what the chain's plan freezes: the folder with its path and permission, the Continuity and the two agy quota settings (`chain_quota_warning` and `chain_quota_accept_scope`). If one of them changes before the click is sent, the click is refused with `cause` `approval_not_valid`; a setting changed later does not enter the plan, and a folder or permission changed after the click was spent is the same 409 with `cause` `request_changed` (as is a new revision of the author), with no plan saved and nothing started (SEC-T14). It makes the reviewer task with `request_review` (read only, in the author's group) and launches it with the same checks as a launch. The same app and model as the author is a 422 `same_model_review` and nothing is created; what is known before the start (the app is off, not activated or paused) is refused and nothing is created either. A refusal inside the start cancels only the reviewer, and asking again makes a new one (`-2`, `-3`…, up to 20); with `analyze: true`, a reviewer that agy did not start because it is under its pause floor is kept paused for «Accept the warning and go on» (ORQ-T73b), with the same 409 `limit_reached`. Only the author's current attempt counts: a reviewer of it that already ran or runs is returned, not launched again (`launch: null`), and a reviewer another request already started is never cancelled. With `analyze: true` it also records a review chain (ORQ-T72a): when the reviewer finishes, the author analyzes the review in read-only mode. `rounds` (0 to 5, 0 by default) allows that many automatic rounds of changes and review again and needs `analyze` (otherwise 422, ORQ-T72b). A server that does not coordinate review chains answers 409 `chain_coordinator_busy`. This refusal and the next ones come before any click is asked or spent, and are checked again after it (SEC-T14). A plan is saved only when the author is `submitted` with a result of its current attempt (otherwise 409 `invalid_state`, with `reason` `author_not_submitted` or `no_result`), and while a chain of that task is still open (it runs, or it waits at a quota warning) and that attempt has no reviewer that already ran or runs (which is returned as above, with nothing launched), asking for another reviewer, model or number of rounds, for a review without `analyze`, or for a chain with other frozen values is a 409 with `reason` `chain_plan_differs` (ORQ-T75, SEC-T14). After a chain that stopped or ended, the request saves a new plan that names the reviewer that will really run (ORQ-T76). The launch status returns the chain as `chain`, and each item of `/executors/launches` carries `parent_task_id` and `role` (`review`, `analysis` or `null`). |
| `POST /gui/api/executors/launch/{task_id}/chain/stop` | Stop the review chain of that author task (ORQ-T72a). The stop is saved first; then the chain's open or running steps here are cancelled. `running_elsewhere: true` means a step runs on another server: it finishes and keeps its result, but nothing starts after it. 404 `chain_not_found` when the task has no chain. |
| `POST /gui/api/executors/launch/{task_id}/chain/continue` | Accept the agy quota warning that stopped one step of the review chain and launch that step once (ORQ-T73a). The body is `confirmed: true` and, after the browser confirmation, the `approval_id` of SEC-T09; `seen` is optional and nothing else is accepted. `seen` is the warning that was on the screen, with exactly `task_id`, `attempt_seq`, `pause_seq` (or `null`), `round` and `remaining_percent` (or `null`): the first three are the ones of `chain.quota_warning` in the launch status, `round` is `chain.round`, and `remaining_percent` is `chain.quota_remaining_percent`, the percent of quota left, `null` when it was not recorded. Another warning than the one of now is a 409 `chain_step_changed` before any click is asked or spent (SEC-T14). Without `confirmed` it is a 409 `confirmation_required`; a chain that does not wait for a quota warning is a 409 `chain_not_waiting` (with its `stop`) before any click is asked or spent, and 404 `chain_not_found` when there is no chain. The click is bound to the author's revision, the round, the paused task, its attempt, its pause, the step, the band, the percent left and whether `seen` was sent: a click asked for another stop is refused (`user_click_required`) and continues nothing. The chain checks the same stop again under its lock (409 `chain_step_changed` otherwise) and, when the folder or its permission changed meanwhile, stops with `out_of_plan` or `permission` instead (the same 409, with that `stop`); the same `out_of_plan` when the author is no longer `submitted` at the attempt the waiting step reads. An app that cannot start now is a 409 with its cause (`executor_paused`, `executor_disabled`…) and the chain keeps waiting (ORQ-T75). These refusals, and 409 `chain_coordinator_busy`, also come before any click is asked or spent, and are checked again after it; before the click, a folder that cannot be reached now is a 409 with `reason` `folder_unavailable` and the chain keeps waiting (SEC-T14). If that step already delivered because it was resumed outside the chain, the chain goes on from it and the step is not launched again (ORQ-T76). Answers 202 with the chain and the launch status; the step runs in the background. |
| `POST /gui/api/executors/launch/{task_id}/review/decision` | The person's decision once the reviewer of the author's current attempt has answered (ORQ-T71b): `action` (`accept` or `request_changes`), `expected_revision` (the author's) and `cause` (up to 500 characters, required to request changes). `accept` accepts the reviewer and then the author; `request_changes` accepts the reviewer and sends the author back with the reviewer's result as feedback. A stale revision, an unfinished reviewer or an author that is not `submitted` is a 409 and changes nothing; if the second step fails the answer says `reviewer_accepted`. Always as `user:operator`. |
| `POST /gui/api/executors/launch/{task_id}/stop` | Stop only this task's active executor attempt (EXA-T22), with the GUI token and an empty JSON body; nothing else is accepted, no actor. Answers `{"stopped": true}` when its program is cancelled, otherwise `{"stopped": false}`. It does not pause the app, grant anything or change agy's kill switch. |
| `GET /gui/api/executors/launches` | The «Single session» launches, newest first (`limit` 1–100, default 50; 422 above 100): `task_id`, `title`, `state`, `status`, `folder_id`, `executor_id` (the app the last attempt was routed to), `executor_label` (the name of a CLI recipe, or its id once the recipe is removed; `null` for the other apps), `created_at`, `updated_at`. A launch refused before it started is left out. Read only; only the launch groups are read. |
| `GET /gui/api/composer/executors` | Models and efforts that each enabled executor admits, for the executor choice. |
| `GET /gui/api/runs/{id}/usage` | Token and cost details for the right panel. |
| `GET /gui/api/runs/{id}/steps/{step_id}/attempts` | Completed attempts of one step (producer, input, output, review, tokens). |
| `GET /gui/api/runs/{id}/steps/{step_id}/attempts/compare?a=1&b=2` | Field-by-field and unified line diff between two completed attempts. |
| `POST /gui/api/runs/preview` | Validate and preview a workflow without creating a run. |
| `POST /gui/api/runs` | Create the confirmed framework run. |

These are local GUI routes under `/gui/api`, not additions to the public
`/api/v1` contract.

**Ejecuciones** creates a framework run using the selected workflow's inputs.
Workflows may declare inputs with a name, label, description, example,
required flag and type (`text`, `long_text` or `choice`); the form shows the
description and example, and uses a selector for choices. Workflows without
declared inputs continue to derive them from prompt placeholders. The GUI
previews the rendered prompt before creating the run. An optional **Modo**
selector defaults to «Sin modo» (same behavior as before, inheriting any
`mode` from the bundle's approved `team.yaml`) and sends `operating_mode`
(`supervised` or `autonomous`) to `POST /gui/api/runs` only when a mode is
chosen.
Run details show skipped steps, counters, and human-action history. Each action
shows who took it and through which channel, as the event recorded them: the GUI
records `user:operator` and `gui` (shown as «Operador · gui»), and an approval
sent through the API or the CLI shows `api`. The text is what the caller declared,
not a verified identity, and an event written before actors were recorded shows
«Sin dato». When a run
has an `operating_mode_set` event, the run detail header shows the effective
mode and whether it came from the run or the bound team; when no mode is set,
nothing extra is shown (see [Run operating modes](PERMISSIONS.md#run-operating-modes)). When a
step runs under a role from the bound approved team, both the step list and its
completed attempts show the role, member, and team version. Results are
grouped by step with each completed attempt's producer, review status, tokens,
and output; when a step has two or more completed attempts, **Comparar** lets
the operator pick two attempts and inspect field-by-field differences (with
unified line diffs for multi-line or long text fields). Attempts that failed
before producing an output and the full prompt sent to a model attempt are not
stored today, so they are not shown. Available
human actions include approve, request changes, reject, regenerate, cancel,
and submit a human-produced result.
Under «Pedir cambios», the operator can add up to 20 comments alongside or
instead of free text. Each comment has a part of the output (General, a
top-level field, or a typed path), a change type, required text, and an
optional quote. Comments appear in the attempt review and action history.

The detail of a run shows its summary first and puts the rest in three tabs
(`js/runs-layout.js`, `js/run-detail.js`; arrows, Home and End move between them):
**Pasos** (the default: steps and counters), **Resultados** (outputs by step and attempt,
with **Comparar**) and **Detalles** (the human history, the inputs and the technical
events). The summary, errors, the limit notice and the human actions stay above the tabs
while the run waits for a person, and below them otherwise. The tab goes back to «Pasos»
when another run is chosen and is not written to the hash, so `#runs/<id>`, `#run=<id>`
and «Abrir en el chat» do not change.
**Ejecuciones on a phone** (`js/runs-layout.js`). At 900 px or more the list of
runs and the selected run sit side by side. At 899.98 px or less they go one after
the other: the list first, then the selected run, or the create form, alone, with
«← Volver a la lista» at the top. Each row of the list shows the run's status, so
a run waiting for a person says so. When a run waits, «Acciones humanas» is
marked with the reason for the wait («Esperando tu revisión · paso …»), and on a
phone the pending action stays in a fixed bar at the bottom of the run: the
reason, «Aprobar» or «Aprobar llamada» for a review or a tool call, and a button
that jumps to the full set of actions. The bar leaves the screen once the run no
longer waits.

**Pendientes** (`#pending`) is a screen, not a popover. Its sidebar row is a link with the
number of items that wait for a person: runs in review, proposed team versions and plans,
continuity decisions and tasks that wait for the user. The count is also in the tab title,
as `(2) Multiagent`.

In **simple mode** the screen is one list, with no tabs, most urgent first: approvals; then
runs and tasks that wait for you; usage limits; proposed team versions and plans; document
alerts last. Within a type the oldest item comes first. When the list has more than one
type, chips above it filter by type («Todo» and one chip per type). Each row says its
type, its title, its reason in plain words and its age, and has **Revisar**, which opens
the item. A title is the item's own readable name (`subject`); without one the row says
what it is («Ejecución sin nombre», «Aprobación pendiente»), never an id. A reason is never
a raw code: each approval kind a person can see and each wait of a run has its own words,
and an unknown code gets a plain sentence for its type. A team version reads «Equipo cafe
purchasing, versión 1»: the teams service gives no visible name for a bundle, so the name
is the bundle id with `_` and `__` as spaces. There is no
«Actualizar»: the list reloads by itself, and the line «Actualizado hace … ↻» says when it
was last read; «↻» reads it again. A view's own address (`#approvals/<id>`, `#continuity`,
`#task_waiting`, `#document_alerts/<run>`, where «Revisar» leads) shows that view alone.
The document alerts in the list are the open ones of `GET /gui/api/document-alerts` (a
review that waits for a person), read each time the list is read and only when their view
is installed; a quarantine let the work go on, so it is not in the list, and the sidebar
count stays the one of the pending API. **En fondo** is drawn only when the
availability policy is on or something runs; with the policy off it says in plain words
that apps work while you wait for their answer, so a run cannot be cancelled from there.
The notifications switch is not on this screen: it is in «Ajustes › Avisos». When
something waits and notifications are off, one line invites you there once, with a link
and **Entendido**; it is not drawn when the browser cannot notify or refused the permission.

In **advanced mode** the screen has tabs: **Todo**, **Aprobaciones**, **Decisiones**,
**Alertas de documentos** and **Esperan tu decisión**. The tabs after «Todo» are the views
that register with `group: "pending"`; a tab shows a count when its view declares a
`pendingType` (`approval`, `continuity` or `task`) and the pending API counts that type
(«Alertas de documentos» has no count). The arrows, Home and End move between tabs and
change the hash. The old addresses still open their tab: `#approvals`, `#approvals/<id>`
(the card), `#continuity`, `#document_alerts` and `#task_waiting`. These views are not rows
of «Más».

One poll serves the sidebar row and the screen: `GET /gui/api/pending`, read-only and
protected by the token, every 5 s while the browser tab is visible and every 30 s while it
is hidden; it stops when nothing reads it. Each item carries a `reason_code` that the GUI
words in the person's language: a run's waiting reason (such as `review`) or
`human_review`, `team_proposed`, `plan_proposed`, `usage_limit`, `question`,
`user_decision`, or the kind of an approval (`memory_conflict` for a note that contradicts
one the person confirmed). In advanced mode an unknown code shows the server's `reason`,
which keeps its English text («Proposed plan», no longer «Plan propuesto»). Each item also
carries a `subject`, its readable name or `null` when it has only an id, and a team version
its `bundle` and `version`. In advanced mode **Todo** is the list: each item
says its kind and why it waits and links to the run's thread, or to the team, plan,
continuity or task view. The link only changes view: it approves and starts nothing.
**Actualizar** reads the list again. **Activar avisos** (`js/notifications-switch.js`, here
in advanced mode and in «Ajustes › Avisos» in both modes) is off by default. Pressing it asks the browser for
permission, and only then does the browser on this PC raise a notification for each new
item. The choice is kept in this browser, and **Desactivar avisos** turns it off. Nothing
is sent to another device.

Under the list, **En fondo** shows the runs that are `running` or `queued`
(`GET /gui/api/pending/background`, read only; it does not change the count or the
contract of `GET /gui/api/pending`), each with its state and a link to its thread.
**Cancelar** asks for a confirmation and then writes a `cancel` message to the
run's inbox (`POST /gui/api/runs/{id}/messages`): the run stops at its next step
boundary, not at once, and nothing is approved. With the availability policy off,
the section says so and the button is disabled.

**Ctrl+K** (Cmd+K on a Mac), or the «Buscar» row of the sidebar (the magnifier beside «Multi-Agent» in
simple mode), opens one native dialog with a search field. It finds screens («Nuevo chat» and every row of
the sidebar and of «Más», also in simple mode, where «Más» is not drawn), the tabs of
«Pendientes», sessions, runs and help titles, matching without accents. Up and Down move,
Intro opens the entry, and one Esc closes the dialog, also with text typed; the focus goes
back to where it was. On a phone, choosing a route closes the drawer. A help entry shows
its text inside the dialog. The dialog only navigates and explains: it never approves,
allows or launches anything, and it talks to no server.

**Ajustes** (`#customize`, reached from «Más» in advanced mode, the gear in the sidebar footer and
Ctrl+K) starts with «Modo simple / avanzado»: a line that says what the mode changes and the
**Modo avanzado** switch. Below it there are three blocks that fold (UX-T24). The first one starts open,
and each block stays as the person left it while the screen is open; nothing about it is stored.

**Idioma y aspecto**:

- *Idioma*: «Automático», «English» or «Español».
- *Aspecto*: «Neutro» (the default), «Azul», «Verde» and «Violeta», each a radio with its
  swatch. A palette changes only `--accent`, `--on-accent` and `--accent-soft`, in the
  light and the dark theme (`.app[data-accent]` in `app.css`); backgrounds, text and the
  warning tones do not change, and every palette keeps 4.5:1 contrast.
- *Ayuda*: «Mostrar siempre los «?»», the same state as F1, and **Guía rápida**.

**Avisos y uso**:

- *Avisos*: the browser notifications switch of «Pendientes» (`js/notifications-switch.js`).
  When the browser refused the permission or cannot notify, the switch is disabled and a
  line says so.
- *Cuando a Antigravity le queda poco uso* (ORQ-T73a, both modes) asks one question, «Cuando
  otra app revisa tu trabajo y le queda poco uso, ¿aviso antes?»: «Preguntar en el chat antes de
  seguir (recomendada)», the default, or «Seguir sin preguntar: al confirmar la revisión se aceptan
  los avisos de Antigravity». «Más información», folded right below, says what each option implies, that it
  covers only agy's warning (less than 15 % or 10 % left), that the other apps' limits do not
  change, that 0 % always stops and that folder permissions and secrets do not change. It is a
  server setting (`/gui/api/settings/chain-quota-warning`). Until it is read no option is marked. If the read
  fails (GUI5-T59), no option is marked either, a line says that the one already in place still
  applies and «Volver a leer» reads it again; any option can be saved meanwhile, the default one
  too, and a save that fails goes back to what is known. A read or a save that fails opens the
  block, so its line is in view; the person can fold it again.
  In the same block (ORQ-T73b), «Cuando aceptas un aviso de Antigravity con menos del 10 % de uso»:
  «Vale solo para ese paso (recomendada)», the default, or «Vale también para lo que Antigravity haga
  después en esa misma revisión». Its «Más información» says it applies only inside that review, while
  it runs and to the agy quota of that warning (ORQ-T79), that the other agy tasks that wait keep waiting,
  that 0 % always stops and that the Continuity does not change. It is a server setting too
  (`/gui/api/settings/chain-quota-accept-scope`) and behaves the same when its read or its save
  fails.

**Organizar la pantalla**:

- *Más herramientas*: one link per screen, each with its icon and one line: «Paquetes»,
  «Tareas», «Plano» and «Trabajo a la vez». A link is drawn only when its screen exists
  and the current mode shows it.
- Only in advanced mode, *Barra lateral*: which sections are pinned to the sidebar
  (**Fijar**); the rest stay in «Más» and in Ctrl+K. And *Contexto*: when each card of
  the panel is drawn, «Automática», «Siempre» or «Nunca». Simple mode does not draw these
  two and does not change what they keep.

The *Modo* switch is in no block, so an error when it changes is always in view. The usage chip in the
sidebar footer has one small ring per app with the name of the app beside it, two per line; when the bar is narrow they go under
its title.

**Restablecer** goes back to the defaults (see
[What this browser remembers](#what-this-browser-remembers)). Choices apply without a
reload.
**Salida externa** (HIL2-T02) appears in the run detail while a run waits for a
human step or a review. Paste the JSON output, optionally pick evidence files
(the page reads them and sends them as base64), and press **Vista previa**: it
shows the normalized output, each file with its type, size and SHA-256, and when
the preview expires; the run does not change. **Confirmar** asks once more and
then shows the receipt (id, SHA-256 of the manifest and of each file, who, channel
and time). The routes are `POST /gui/api/runs/{id}/external-output/preview` and
`POST /gui/api/runs/{id}/external-output/confirm`; they call the same services as
the API, and the server fixes the actor (`user:operator`) and the channel (`gui`):
a body that carries an `actor` is rejected. Confirm returns the run view plus a
`receipt` field. An error shows its code and reason (`details.reason` or
`details.problems`) and keeps what was typed; an expired or used preview says so
and lets the operator prepare another. The page never shows evidence content.

Contextual help is available throughout the GUI: controls have a short hint
and a «?» disclosure with a concise explanation (shown in help mode, see Layout). The
disclosures are accessible by keyboard and can be closed with Esc.

Stop either GUI server with Ctrl+C. The `multiagent gui` command prints
«GUI detenida.» after clean shutdown.
On Windows, a batch launcher may additionally prompt `Terminate batch job
(Y/N)?`; answer `Y`.

## Offices

**Oficinas** (`#offices`) lists installed offices. Each card says one thing about the office: offline, loading,
working, how many teams wait for approval, how many other steps are missing, or ready. It is ready only when every
team is approved and nothing else is missing. One notice lists everything that is missing: each team has its own link
to its team conversation (nothing approves several at once), a missing capability links to Apps y modelos, and a
changed or missing area offers to import the office again. The main button is the next step, or «Pedirle un trabajo»
when the office is ready; asking for a job stays available either way.

Areas are folded in both modes. Inside, an area shows its data level, what it can work with and its members. «⋯» holds
export, the export assistant, import again, privacy and remove. Advanced mode adds **Detalles** to each area, with
internal names, package, diagnostic codes and the model of each member. Team permission declarations are shown as
declarations, not as runtime guarantees.

The view reads the office list, then the area requirements and the scene of every office at the same time. The cards appear together once each of those first reads arrived or failed, or after three seconds: an office that takes longer says that its status is still being read, and only its card changes when it answers. When you come back to Offices, or after creating, importing or removing, the last list stays in view until the new one is ready. While
the view is open, each scene is refreshed every four seconds and when the page becomes visible again. If a refresh fails,
the last scene stays visible with a reconnect notice. With no installed offices, the page says what an
office is and shows its buttons; nothing opens by itself and no scenes are requested.

**Create an office.** «Create an office» is the main button of Offices when there are none; «Import an office» stays beside it. Tell what you do and which work you want the team to handle, and press «Prepare draft». The draft shows the name, what the office is for and one card per area: what you ask it for, what it gives you, its rules, and a clear mark on the areas that handle private data. «What would you change?» corrects the draft as many times as you want; a correction never removes a private mark. When areas are marked as private, a short question above «Use this draft» names them and says that apps such as Codex or Claude cannot work there: «Yes, keep it private» or «No, there is no private data» (OFA-T24). It blocks nothing, and without an answer the mark stays; each area also has its own button, «Mark as private» or «Remove the private mark». Only your press removes a mark. Your «No, there is no private data», or the button of an area, also counts for the next corrections while the area keeps its name and what you ask it for, whichever app or model prepares them (OFA-T28). The question comes back only for an area that is new, that is now asked for something else, whose name is repeated or that you had not spoken about; in the first three cases it says why. Going back to the previous draft or editing an area by hand keeps your answer; a new draft starts without it. «Use this draft» opens the same installation card as an import, with «Explain this office», «Try with example data» and one approval; «Back to the draft» installs nothing. Before a remote model receives the text, the page names it and asks; the answer also covers the corrections until the panel is closed. A possible secret links to Approvals, and a missing model or a usage limit links to Apps and models; no model is switched by itself. The conversation is kept in memory while the app is open, also when you visit another tab, and a reload clears it.

**Who prepares it (OFA-T13).** Choose the AI model set up here or one of your installed apps; the model row names the model and says whether it runs on this computer or in the cloud, and what is not ready stays in the list with its reason and a link to Apps and models. Choosing sends nothing. With an app, the button names it («Prepare with Claude») and each press is one read-only run that counts toward your usage limit; Copilot also needs you to choose its model, and the others keep it under «More options». The app receives only the texts of this panel and does not see your folders. It uses the effort of UX-T33, which the panel also lets you change. It can take up to 3 minutes, or up to 9 with a lot of effort; «Stop waiting» does not stop the app. If an app reaches its limit, is busy or cannot answer, the panel says so and you choose what to do. When a correction by an app leaves out areas or rules, a notice names them before you install, with «Go back to the previous draft»; going back sends nothing.

**The conversation and the office (OFA-T18).** Once there is a draft, the conversation is on the left and the office on the right; on a narrow screen they are two tabs, «Conversation» and «Office», with its number of areas. Each answer says what was added, removed or changed, or «Nothing changed», what the app says it did not do, and which areas seem to promise more than a text. The office shows the coordinator first and then the areas, with «New» or «Changed» in words. «Edit» opens the texts of an area; saving them sends nothing, and the next correction starts from them. If a request fails, the draft and what you wrote stay. When the package has no code, the installation card is one sentence and one row: «Install office», «Try with example data» and «Back to the draft»; it also names the areas without a privacy level, which you choose in Privacy before using an app. A package with code keeps the full card with its warnings. After installing, «Open» takes you to the office, ready to write, and «Create an office» starts another one.

**What the draft brings (OFA-T16).** The created office offers all its areas and does not make up an order between them. Its fixed texts follow the language of the draft when it is clear, otherwise the language of the screen. When you ask for changes to the text of an area, your comment reaches the next attempt.

**Ask for another opinion (OFA-T20).** You can choose another ready app and press **Ask for another opinion**. The app receives your request and the current draft, counts toward its usage limit, and returns up to six suggestions in the conversation; the draft does not change. Each suggestion starts with the name of its area, or has no name when it is for the whole office. **Apply** adds the suggestion below what is already written in the correction box, so several can go in one correction; sending it takes a separate press. The model chosen for the opinion does not change the one used for corrections. A draft with more than 6 areas or 16 rules is too big to send. The secret screening and the one-use approval work as they do for drafts, and an approval given for a correction never starts a review.

The view can also import an office from a `.zip` and shows its single review card before installation. The card starts
with three lines: what it is, which areas it brings and which data it touches. Warnings about code, the scan and data
stay in sight; members, coverage, declarations, functions and contracts are under **Ver detalles técnicos**. When required,
the person can allow one OSV query and then install the office; installation approves the teams listed on the card.
In simple mode the card, its details, its help and «Explain this office to me» (UX-T40) use plain words: jobs, and what
each result must bring, without file names, formats or settings. The warnings are the same and as strong: the office
brings its own code, what could not be verified, and that no scan was done. When the work folder is not set, the card
says which jobs will not work; no page sets that folder, and in advanced mode the technical details name the setting.
What the author of the office wrote and what a model answers are shown as they are.
Reimport shows only added, changed or removed areas, and an individual area can be added to an installed office. Offices
and individual areas can be exported as `.zip` files or removed from the list; removal keeps their data. Code export is
available only in advanced mode.

**Prepare the export with the assistant** on an office card opens a box where the person says what to do with the
office. The assistant drafts a card with a summary, the files that will be included, the files left out and why, what
could not be checked, and its questions. **Download the package** is the only button that creates the file; **Change
something** drafts again with a correction. Simple mode shows data and instructions only; advanced mode adds **Include
code**, which needs the risk checkbox before download, and the detailed lists. Before a remote model is used, the box
names it, says that it receives screened text and may cost money, and asks; no model is switched by itself. A request
held for a secret review is kept in memory while the person decides it in «Pendientes», and the next attempt sends the
same approval. A fixed note says that pattern checks cannot guarantee that no sensitive data remains. The direct
export still downloads, and warns when the file may contain personal data. Your yes to a remote model is for that
text only: if you change the text, a correction or the choice to include code, the box asks again.

**Explain this office to me** sits under the card of a staged package. The conversation says what each area does, what
each tool reads, writes and asks permission for, which inputs nobody asks for, which data is missing and what could not
be verified; the person can ask as often as they like. A model only describes: it reads screened text with secrets and
personal data masked, never code, and it never changes a finding, the risk checkbox or the one approval per version.
Before a remote model is used, the box names it and lists the files it would receive, and asks; protected offices and
offices that do not allow remote models get a fixed summary with no model. Your yes is for that question only: if you
change it, the box asks again. **Try with example data** runs the flows once in a
temporary folder with made-up data and deletes it when it ends; it shows which steps ran, which were not tried (code the
person has not accepted, steps that need a person), which inputs were missing and which files it would have written. One
trial runs at a time. If the office's tools write files, Install asks for a trial first; a trial that fails does not
block, and its result stays on the card. In simple mode the conversation shows counts; advanced mode adds tool
identifiers, code files, finding paths and the folder. The open card, its assistant and a question held for a secret
review are kept in memory while the person decides it in «Pendientes»: back in «Oficinas», the same card is already
there, with the assistant and the question as you left them, and the next attempt sends the same approval. If the
question changed meanwhile, the approval of the earlier one is not sent.
Reloading the page starts clean.

Each office card links to «Nuevo chat» with «Pedirle un trabajo». Each area also has «Pedir a esta área»,
which opens that office's area-scoped, single-session workflow list.

Floor plan (`#floor_plan/<office>`): the office as a drawing. Each area is a box with its positions and a privacy label; lines show the coordinator's assignments and the hand-off, review and question relations, which you can hide by layer. On narrow screens, the coordinator appears above one column of areas at a readable size; scroll the page to see the whole plan. The zoom buttons sit above the drawing. It opens fitted; use the zoom buttons, Ctrl and the wheel, a pinch or the keys +, - and 0. When zoomed in, drag the drawing to move it. Turning the phone or changing the width fits the plan again and keeps the selected position. It reads the office scene every few seconds and changes nothing.

## What this browser remembers

The GUI keeps a few choices in `localStorage`, only in `js/shell-state.js`, and only on
this PC. Every read and write is guarded: when storage is blocked (a private window, site
data cleared) the page works with the defaults and the choices last only while it stays
open. «Ajustes» says so when the browser does not remember.

| Key (`multiagent.gui.…`) | What it keeps | Default |
| --- | --- | --- |
| `right-panel` | «Contexto» open or closed at 900 px or more (below that it starts closed and is not saved) | closed |
| `context-cards` | the mode of each card (`auto`, `always`, `never`) | each card's own default |
| `pinned-sections` | the sections pinned to the sidebar | none |
| `more-notice` | that the note under «Más» was seen | not seen |
| `help-mode` | help mode on or off | off |
| `accent` | the colour palette (`neutral`, `azul`, `verde`, `violeta`) | `neutral` |
| `new-session-mode` | «Orquestador» or «Sesión única» | orchestrator |
| `pending-notifications` | whether browser notifications are on | off |
| `notify-invite` | that the invitation of «Pendientes» to turn on notifications was closed | not closed |

**Restablecer** in «Ajustes» goes back on five of them: the pinned sections, the
card modes, help mode, the colour palette and the invitation of «Pendientes». It does not touch the panel, the note
under «Más», the new-session mode or the notification switch. A value that is not valid
is ignored, and an unknown palette reads as «Neutro». None of these keys holds a secret
or any run content.

## Packages

«Paquetes» (`#packages`, in «Más» in advanced mode and in «Ajustes › Más herramientas», available in simple mode) lists the installed packages and installs
new ones without a console. Each row shows the package name, its level (`data` or `code`), its version,
its origin and its state. The origin is the `source_label`, the name of the file you picked, never a path.

- **Install from a `.zip`.** Pick the file in the file selector and press «Instalar». The browser sends the
  file as JSON with the bytes in base64 (`POST /gui/api/packages/zip`, `{name, filename, zip_base64,
  trust_functions}`), so `application/json` stays the only body the GUI routes accept. The name is taken
  from the file name (without `.zip`, any character outside letters, digits, `_` and `-` becomes `-`, at
  most 120) and you can change it.
- **Limits.** The `.zip` may be 25 MB at most. The server reads `content-length` before the body and answers
  `413` with `details.reason = "zip_too_large"` above the limit. Extracted it may hold 50 MB and 2000 files;
  the real bytes are counted while writing, not the sizes the archive declares.
- **What is refused** (`422`, `details.reason`): `zip_unsafe_entry` for an absolute path, a drive letter, `..`,
  a backslash in a name, a symbolic link and a repeated name (also one that differs only by case);
  `zip_invalid` for a file that is not a `.zip`, a damaged or encrypted one, or one whose content does not
  match what it declares; `zip_too_large` for too many files or too many bytes. A `.zip` with one folder on
  top, like the one Windows makes with «Enviar a › Carpeta comprimida», is unwrapped. The `__MACOSX` entries
  are ignored. The archive is extracted into `installed/.staging/<id>/`, copied and checked like a folder
  install, and the staging folder is removed whether it works or not.
- **Simple mode.** A package of level `code` answers `409 advanced_mode_required` with
  `action: "install_code"`; a package of data only installs. The folder route
  (`POST /gui/api/packages/folder`, `{name, folder, trust_functions}`) and `trust_functions: true` also need
  the advanced mode (`install_folder`, `trust_functions`), checked in the order `trust_functions`,
  `install_folder`, `install_code`. In advanced mode the view also offers «Instalar desde una carpeta» and
  the box «Confiar en las funciones de este paquete»; a package whose copy is new is never trusted
  unless you tick it at that moment.
- **The example package.** «Instalar el paquete de ejemplo» (`POST /gui/api/packages/example`) registers
  `examples/bundles/general` by reference: `source: "shipped"`, name `general`, no copy. It stays exempt
  from the scan because it is code of the product, and it is only offered in a checkout of the product
  (`409 example_not_available` otherwise). It works in simple mode.
- **A package that changed or is missing** is shown degraded, with «Reinstalar desde un archivo»
  (`POST /gui/api/packages/NAME/reinstall-zip`, `{filename, zip_base64}`) and «Quitar». Reinstalling builds
  a new version and switches only if it validates; it is never trusted again by itself.
- **«Quitar»** asks first: «Se quita de la lista. Se conservan sus datos». It takes the package out of the
  registry and out of the running process (`POST /gui/api/packages/NAME/remove`); the installed copy and the
  data of its runs stay on disk, and a package with runs in progress answers `409 bundle_busy`.

`GET /gui/api/packages` answers `{packages, example_available, mode}`. Every route needs the local token and
`application/json`; the actor is `user:gui` and the channel `gui`. `/api/v1/installed` is unchanged and
still takes no `trust_functions`.

## Simple and advanced mode

The GUI has a simple mode and an advanced mode. The mode belongs to the installation, not
to a browser: it lives on the server, in `<local_dir>/gui-settings.json`, and it is the
same in every browser. It starts as `simple`.

```json
{"schema": "maf.gui-settings/1", "mode": "simple", "updated_at": "…", "updated_by": "user:gui@gui"}
```

- A missing or broken file reads as `simple` and is not rewritten until the first change.
- The file is written atomically (a temporary file in the same folder, then `os.replace`),
  so a crash never leaves a half-written file or a `.tmp` behind.
- The keys are a closed list (`ALLOWED_VALUES` in `multiagent/services/gui_settings.py`).
  A key or a value outside it is a 422 `invalid_request`. A key that was never written
  does not appear in the answer.
- Each change keeps `updated_at` and `updated_by` in the same file. There is no event.

| Route | What it does |
| --- | --- |
| `GET /gui/api/settings` | the settings: `schema`, `mode`, the keys written, `updated_at`, `updated_by` |
| `POST /gui/api/settings/mode` | body `{"mode": "simple" \| "advanced"}`; answers like the route above |
| `GET /gui/api/settings/chain-quota-warning` | ORQ-T73a: `{"mode": "ask" \| "accept_on_confirm", "source": "default" \| "gui"}` (with `at` and `by` once written); reading never writes the file |
| `PUT /gui/api/settings/chain-quota-warning` | body `{"mode": …}` and nothing else; only the GUI person (`user:gui@gui`) writes it, atomically, with its hour and actor; another value is a 422 |
| `GET /gui/api/settings/chain-quota-accept-scope` | ORQ-T73b: `{"mode": "one_step" \| "whole_chain", "source": "default" \| "gui"}` (with `at` and `by` once written); reading never writes the file, and a value in the file that is not one of the two reads as `one_step` |
| `PUT /gui/api/settings/chain-quota-accept-scope` | body `{"mode": …}` and nothing else; only the GUI person (`user:gui@gui`) writes it, atomically, with its hour and actor; another value is a 422 |
| `GET /gui/api/settings/draft-model` | UX-T28, UX-T37: `{"model", "source": "gui" \| "config", "configured", "ignored", "models": [{"id", "name", "provider", "tier", "may_cost", "available", "reason"}], "app": "<app id>" \| null}`; `app` is only the app left marked, and the connections say whether it can be used now. Reading never writes the file |
| `PUT /gui/api/settings/draft-model` | body `{"model": "<catalog id>" \| null, "app": "<app id>" \| null}`, with one part or both; a part that is not sent stays as it was, and an empty body is a 422. `null` goes back to the configured model or takes the mark off. Only the GUI person writes it; an unknown model or app is a 422 and a model that cannot be used is a 409 with its reason |
| `GET /gui/api/session` | `{"mock", "version", "mode"}` |

These `/gui/api/settings` routes need the local token, and the `POST` and the `PUT` need `application/json`.

**What the server enforces.** Only two things depend on the mode, installing code and
trusting a package's functions. They call `services.gui_settings.require_advanced_mode(action)`,
which in simple mode answers 409 `invalid_state` with
`details = {"reason": "advanced_mode_required", "action": …}`. The actions are
`install_code`, `install_folder` and `trust_functions`. No other route changes, and
`/api/v1` is the same in both modes. What each mode shows is decided by the browser.

**What each mode shows** (SIM-T02). The browser decides it, from the `mode` of `GET /gui/api/session`;
nothing about the mode is kept in `localStorage`. `js/gui-mode.js` holds the value of the page
(`currentMode`, `setCurrentMode`, `onModeChange`, `visibleIn`) and `saveMode(token, mode)` posts the change.
The switch **Modo avanzado** in «Ajustes» changes it and the GUI draws again without reloading.

- **Advanced** shows everything, as it always did.
- **Simple** shows only a closed list. The sidebar has «Nuevo chat», the magnifier of Ctrl+K,
  «Pendientes», «Oficinas», «Apps y modelos», the «Proyectos» section and the list of sessions; it
  draws no «Más» (see Layout for where its sections are). The footer's «?» menu has «Guía rápida»,
  «Mostrar ayudas» (it turns help mode on, it is not a view) and «Primeros pasos» (it opens `#start`). The panel «Contexto» stays in both modes.
- With no address, simple mode opens «Nuevo chat»; while a setup step is missing, its welcome screen
  shows the «Primeros pasos» card (up to three steps; «Ver todos los pasos» opens `#start`). Advanced
  mode opens «Sessions». Explicit and shared addresses keep their route.
- Ctrl+K searches only what the mode shows: sections, the tabs of «Pendientes», sessions and help texts.
- «Pendientes» is one list without tabs in simple mode; the view of a tab (for example `#approvals`)
  still opens alone, from «Revisar» or from Ctrl+K.
- In simple mode a run of the list opens its thread (`#new/run/<id>`), not `#runs/<id>`.
- A waiting manual step can be submitted from the simple run thread; the links to the advanced run
  detail and agent tree are shown only in advanced mode.
- A section you pinned that is advanced is hidden in simple mode, not released: it is pinned again
  when you go back to advanced.
- A route of an advanced view in simple mode (for example `#runs` from a link) shows the line
  «Esta vista es del modo avanzado» with the button «Activar modo avanzado». The address does not change.

`registerView` has a `mode` key, `"simple"` or `"advanced"`. **A view with no `mode` is advanced**, so a
new view stays out of simple mode until it says `mode: "simple"`; any other value is refused. The built-in
sections declare it in `SECTIONS` (`js/main.js`): `sessions`, `usage`, `customize` and `packages` are simple, and
`runs`, `evaluation`, `teams`, `plans`, `map` and `tree` are advanced.

**What each screen hides in simple mode** (SIM-T03). Each screen reads `currentMode()` when it draws. Advanced mode
draws what it always drew; the pure decisions live in `js/thread-model.js` (`showRawOutput`, `threadLinksFor`),
`js/new-session-model.js` (`plusMenuEntries`, `cardOrigin`) and `extensions/apps/model.js` (`missingAction`).

| Screen | Simple mode hides | Simple mode keeps |
| --- | --- | --- |
| Run thread | «JSON completo», «Llamadas a modelo», «Ver pasos anteriores» and the earlier attempts, «Ver detalle» (`#runs/<id>`), the links «Ver plan» and «Ver equipo», the model or function of a step, the attempt number of a stop, and the JSON text of a final object output | the readable output of a review, the final object output as readable fields, the decision buttons |
| Session | «Tokens de este mensaje»; a run event with no known text shows its type, not its JSON | the messages, tools and the rest of the items |
| «Nuevo chat» | the line «Origen: …» of the suggested cards and of the summary, and «Ver como formulario» in the «＋» menu | «Usar un ejecutor» |
| «Apps y modelos» | the lines to paste (`OPENAI_ENABLED=true`, the key name), «Copiar», the command text of the console steps and the manual way to enable an executor | the console buttons (install, sign in), **Activar**, **Desactivar**, **Apagar todos**, «Volver a comprobar», «Probar conexión» and the certificate buttons |

**Names in simple mode.** Each office member line says "Working with {app}" (or "Working") while it works, and "Works with {app}" (or "Agent") the rest of the time, not the model id; unnamed offices show "Unnamed office"; tasks do not show their id; the work folder (Context panel) and the ACP folder show their name, with the path on hover; environment budgets show without id.

**Plain app and task texts.** In simple mode: unavailable-app reasons say what to do; «Aprobaciones» names the app (not the executor id) and shows a task group's title; a waiting task shows only its title and a state in words. One app-name map lives in `js/app-names.js`.

In Apps and models, the Gemini and OpenAI key form is available in both modes and uses
plain language in simple mode. The steps to enable a model or install the ACP adapter
remain available only in advanced mode, where their file lines and commands can be shown;
in simple mode they are one line, «Este paso se hace en modo avanzado» (help key
`apps.advanced_step`). Simple mode shows no setting names, file names, or copy commands
for these steps.

**Apps and models loads fast; Usage limits shows bars (GUI5-T46).** Apps and models paints the cached connection snapshot immediately. Rows being checked show Checking until each check finishes. Recent checks less than 60 seconds old are reused when the page opens; Refresh and Check again always check again. Executor cards wait for activation status before offering Activate. If activation status cannot be loaded, the page says so and shows the connection based fallback. The Usage limits popover shows each app's usage bars, with five hours above weekly and grouped bars for agy. Bar names and reset times are available to assistive technology and on hover. View all shows the details.

**One ring per app (UX-T35).** The footer chip has a small ring for each app that says how much of its limit it has used. The ring has the colour of that app (the same one as in the app picker) and fills up; there is no percentage on screen, because one figure for all the apps read as if every app were at its limit. The name of each app is seen beside its ring, two per line, and is never cut (USO-T19). The figure («86 % usado (queda 14 %)») is the name of the ring for screen readers and on hover, and Usage shows it. In the open list each bar shows its own figure («73 % usado»). A ring is the most-used window of its app; when an app has groups of models with a limit each, as Antigravity does, its ring is the group with the most room; the week of one model is not a group. At the limit the ring is red with «!». The list names each bar («5 horas», «Semana», «Mes») in the colour of its app, and only the window that is used up is red and says when it comes back («Vuelve a las 16:25», with the day when it is not today). A page left open reads again at that time, so the ring does not stay red.

**Apps and models also loads fast the first time (GUI5-T54b).** When the server starts and the person already said yes to searching for apps, it measures the apps once in the background (it never delays the start). Each app gets its row as soon as its own measurement ends; the slowest app no longer holds the others back. A request for an app that is being measured (the page's own check, the composer options, the activation status, and the check or answer that comes right after the person gives the search permission) waits for that measurement instead of starting another one, so the apps are measured once. Every app has a time limit (12 seconds): an app that does not answer in time reads **Did not respond in time** with **Retry**, and it keeps what the activation knew of it (a slow app never changes a fingerprint, so it never pauses or resumes an activation, and the activation never measures the apps again for it). An app is never probed twice at once (a probe cut off by the time limit that still runs, a running measurement or another check of that app holds the next one back, and a Retry keeps showing **Checking…** until it ends). A measurement that was running when the person withdrew the search permission is dropped: nothing of it is stored, saved or shown, and the server's end cancels it. The last result is saved in the local folder (`apps-last-result.json`: only the rows the GUI already shows, never the raw facts of the detector). After a restart, the snapshot draws those rows at once with their own age (**Checked 2 h ago · checking…**) and the page measures them again. A saved app row is never shown while the search permission is withdrawn.

**Set an app up without technical steps (GUI5-T54a).** In «Apps y modelos», a card that needs a step (install, sign in, or agy's notice) shows **Do it for me** and **Guide me**, in simple mode too, and no command on screen: the command, its official source and its date are under **Technical details**. **Do it for me** opens a visible console on this PC that shows the command and its source and runs it only after the person presses Enter; the server takes no command from the page. The commands are fixed and dated in `multiagent/setup/guided.py`: package installs (winget, npm), each app's own sign-in command and, only where the vendor documents no package, its official install script (agy: Google's script from its Quickstart page). Ollama has no **Do it for me**: **Guide me** opens its official Windows page to download its installer. When agy is signed in but its notice is not accepted yet, the card says **One step left: open Antigravity once and accept its notice**, never that a sign-in is needed; **Do it for me** opens agy in a visible window and the person accepts the notice there. If the page gets no answer about the open window five times in a row (about 20 seconds), it stops watching it, says so and frees the buttons: finish in the window if it is still open, and use the refresh button at the top of the page to check again. “Apps you can install” lists Claude Code, agy, Copilot CLI, Codex CLI and Ollama with their free or paid plan and the account each needs. Dates on the page (**Activated by you on …**, the end of a pause) are in local time.

## Adding a view, a panel section or help texts

Tasks that add to the GUI in parallel do not edit shared files (`index.html`,
`main.js`, `route.js`, `help-text.js` and its parts, `right-panel.js`, `tests/test_gui_help.py`).
Each one adds a folder, `multiagent/gui/static/extensions/<name>/`, where `<name>`
is lowercase letters and `_` (`projects`, `doc_alerts`):

| File | Role |
| --- | --- |
| `index.js` | Required entry module. Calls the register functions of `js/extensions.js` when it loads, passing its folder name as `owner`. |
| `style.css` | Optional stylesheet. The page adds it; `index.html` gets no line. Every selector starts from a class or id prefixed with the name (`.doc-alerts-card`), and colours come from the `app.css` variables. |
| `help.js` | Optional help texts: `export const HELP = { ... }` as strict JSON, like the parts of `js/help-text.js` (`js/help-text-<part>.js`), with every key under `<name>.`. The entry module passes it to `registerHelp(HELP, "<name>")`. |
| anything else | Helpers of the extension (components, models). Import only from the folder itself, `../../js/` and `../../vendor/`. |

```js
// extensions/projects/index.js
import { html } from "../../vendor/htm-preact-standalone.module.js";
import { registerHelp, registerView } from "../../js/extensions.js";
import { registerSlot } from "../../js/panel-slots.js";   // the same function, re-exported
import { Help, helpFor } from "../../js/help.js";
import { HELP } from "./help.js";

registerHelp(HELP, "projects");
function ProjectView({ token, status, mock, route }) { /* route = { section, id } */ }
function ProjectCard({ token, route, sessionId }) { /* one section of the right panel */ }
registerView({ id: "projects", owner: "projects", label: "Proyectos", component: ProjectView, topic: "projects.view", order: 40,
  group: "primary", icon: "folder" });  // sidebar row + "#projects/<id>"
registerSlot("projects", ProjectCard, { title: "Proyecto", topic: "projects.card", owner: "projects", order: 40 });
```

- `registerView({ id, owner, label, component, topic, order, group, icon, pendingType, mode })` adds
  a sidebar row and the route `#<id>` or `#<id>/<item>`. The ids of the built-in screens are reserved.
  `topic` is optional and is a help key of the extension (`"projects.view"`, in the same
  `name.topic` form as the slot topics). `main.js` draws the page heading from `label` and
  places the «?» button of `topic` beside it, so the view must not draw a heading of its
  own: the name would show twice. A `topic` that is not a help key is refused.
  `label` is 1 to 30 characters: a fixed text, or a function that returns it, such as
  `label: () => t("ext.projects.view")`. The function is read each time the name is drawn, so
  the name follows the language; a fixed text stays as it was registered. The `title` of
  `registerSlot` and the `label` of `registerUsageSection` work the same way.
  The last four fields are optional and are checked at registration:
  - `group`: `"primary"` (a fixed row of the sidebar), `"pending"` (a tab of «Pendientes»,
    not a row) or `"more"` (under «Más»; the default).
  - `icon`: the name of one of the drawn icons of `js/ui/icon.js` (`folder`, `apps`,
    `shield`, `file`, `clock`, …); the default is `dot`. Any other name is refused.
  - `pendingType`: `"approval"`, `"continuity"` or `"task"`, for a view of `group: "pending"`;
    it says which items of `GET /gui/api/pending` the tab counts. Without it the tab has no
    count.
  - `mode`: `"simple"` or `"advanced"` (SIM-T02). Simple mode shows only the views that say
    `"simple"`; without it the view is advanced. Any other value is refused.
- `registerSlot(name, component, { title, topic, owner, order, defaultMode })` adds a section
  after the four fixed ones of the «Contexto» panel, with its title and its «?» help
  (`topic` is a key of the extension's own help). The names of the fixed sections are
  reserved. `defaultMode` is `"auto"` (the default), `"always"` or `"never"`: when the card
  is drawn until the person chooses in «Ajustes». The component receives `onContent`
  and calls `onContent({ has, urgent })` to say whether it has something to show and
  whether that is urgent (urgent shows in every mode); a card that never calls it counts as
  having content.
- `registerUsageSection({ id, owner, label, component, order })` adds a tab to the «Uso»
  screen after Planes, Global and API y presupuesto (`component` gets `token`). The
  ids `plans`, `global` and `costs` are reserved. `usage.js` draws the registered tabs
  and knows no extension by name.
- Every registration passes the folder name as `owner`; `registerHelp` takes it as its
  second argument. If a module throws after registering, the loader removes its
  views, slots, Uso sections and help texts by that owner.
- Topics are plain strings, every control uses `helpFor("<name>.<topic>")` and every
  section heading is followed by its `<${Help} topic=... />`, as in the built-in views.
  Heading ids start with the name (`doc-alerts-title`): ids are shared by the page.
- The folder is found by `GET /gui/api/extensions` (token required) on every call,
  so a new folder needs no restart and no list anywhere; the page loads the entry
  modules before the first render, but never waits longer than 3 s in all: if the
  list hangs, fails or is not valid, or a module is slow or throws, the core screens
  draw anyway and the page lists what is missing («No se pudo cargar: ...»). An
  extension that arrives after that registers late and the page draws again.
- Nothing changes in the CSP: modules come in with `import()` and sheets as
  `<link>` elements, both same-origin, so `script-src 'self'; style-src 'self'` and
  Trusted Types stay as they are. The wheel ships the folders (`pyproject.toml`).
- `tests/test_gui_help.py` and `tests/test_gui_extensions.py` find the folders
  by this convention and check the help, code and stylesheet rules above; the
  test of a new extension goes in its own file (`tests/test_gui_<name>.py`).

The built-in screens still list their stylesheets in `index.html`; new views do not.

## Start screen steps (server)

The **Inicio** screen follows five steps. The server computes each one from the real state of the installation, never
from a click: `GET /gui/api/start` returns them, and the screen only draws them. Its answer also carries `discovery`,
the person's answer to **Search for apps on this computer**: until it is `accepted`, the `connect` step measures
nothing and says so, with a link to «Apps y modelos».

| Step | Done when |
| --- | --- |
| `connect` | `connections.list()` has an available row that is not a stand-in (only the rows are read, never a token) |
| `activate` | `executor_activations.active_ids()` has an app that does jobs. One turned on only for live conversations does not count, and when no installed CLI app that does jobs is detected (for instance when only a live-only app is installed), the step does not apply |
| `install` | `installed.list()` has an entry with `state: "ok"` (an installed office area or package counts) |
| `try_mock` | A `completed` run created by this process, in Mock, whose document renders |
| `real_run` | A `completed` run created by this process with real models, whose document renders |

- **Who can work now (UX-T38).** `who_can_work` travels apart from the steps, because a done step stays done and an
  app can be paused later. It is computed on each answer and never saved: `ready` (an active app or CLI recipe that
  does jobs, an app enabled by hand in `catalog/models.yaml`, or an available model row), `paused` (nobody is ready,
  an activation is paused, and no app is active for live conversations), `none` (nobody, including when an app is only
  active for live conversations) or `unknown` (the connections could not be read or are not yet measured). It reads
  only the saved activations, the catalog executor status and the connection rows (for models); it searches for
  nothing, turns nothing on and spends no quota.
- **Only the runs of this process count.** `try_mock` and `real_run` look at `completed` runs whose `created_at` is not
  before the start of the process (`FirstRunServices.started_at`), and at the mode of the process
  (`settings.mock_mode`). A Mock run never marks `real_run`.
- **A done step stays done.** The first time a step is seen done, its hour is written to
  `<local_dir>/primer-recorrido.json` (`maf.first-run/1`, atomic write). That file stays on the computer: it is not an
  `/api/v1` resource and no export carries it.
- **Times.** The clock starts at `primer-recorrido-inicio.txt`, written by the launcher, or at the first
  `status()` when that file is missing. `status().times` gives each done step with its hour and the minutes since the
  start, and `times_text` (in the `GET /gui/api/start` answer) gives the same as plain text to copy. The person who
  watches the test subtracts the downloads with their own stopwatch.
- **Models.** `offer_real` is `true` when `try_mock` is done and the process is in Mock. `POST /gui/api/settings/models`
  with `{"models": "mock" | "real"}` writes the `models` key of the server-side settings and answers
  `{models, restart_required: true, text}`: the change applies the next time the person opens Iniciar. Any other value
  is a 422.

### Start screen

**Inicio** (`#start`, simple mode, `js/start.js` and `js/start-model.js`) draws only the steps that are still missing, in
order. In simple mode it is not a row of the bar: the «Primeros pasos» card of the welcome screen shows up to three
missing steps, each with its first action (the same model, the same confirmations), and the footer's «?» menu always has
«Primeros pasos». In advanced mode it leads the sidebar while a step is missing and moves to «Más» when none is left. The
screen stays in Ctrl+K and at `#start`. «Tiempos» (the technical times with «Copiar») is drawn in advanced mode only.
Done steps never come back: the server keeps them, and the screen reads `pending` and `steps`.

While `who_can_work` is `none`, the «Primeros pasos» card shows one step, «Elige quién va a trabajar contigo», with a link
to «Apps y modelos»: «Buscar apps» until the person allows the search, «Activar una app» when one that does jobs was
found, «Conectar una app» otherwise. While it is `paused`, the card says «Tus apps están en pausa» with «Revisar y
activar» linking to «Apps y modelos», also when no step is missing. Chats, documents, settings and help stay open in
both cases, and the other steps stay in «Ver todos los pasos» (`#start`). `ready`, `unknown` and an answer without the
field change nothing.

In simple mode the texts say «modo de prueba» («Hacer una prueba», «Volver al modo de prueba»); advanced mode keeps
«Mock» («Probar en Mock», «Volver a Mock»).

| Step | Actions |
| --- | --- |
| `connect` | «Conectar una app» (link to «Apps y modelos») |
| `activate` | «Activar una app» (link to «Apps y modelos»; the activation itself is there, never here), only when the step applies |
| `install` | «Instalar la oficina de ejemplo» (`POST /gui/api/offices/example`, only when the offices answer says `example_available`) and «Crear o importar una oficina» (link to `#offices`) |
| `try_mock` | «Hacer una prueba» in simple mode / «Probar en Mock» in advanced mode (opens the example office's «Menú» area when it is installed, otherwise links to `#new`), with the line «Cuando termine, verás el documento en la conversación» («… en el hilo» in advanced mode) |
| `real_run` | «Pasar a modelos reales», only with `offer_real`; then «Correr con tus datos» (link to `#new`) |

- **«Pasar a modelos reales»** first shows the fixed note «Los modelos reales pueden costar dinero o usar tu cuota.
  Puedes volver al modo de prueba después, en «Primeros pasos».» in simple mode («Puedes volver a Mock aquí mismo» in
  advanced mode) and waits for a second click. It then posts `{"models": "real"}` and shows
  «Cierra esta ventana y vuelve a abrir el iniciador para aplicar el ajuste de modelos». «Volver al modo de prueba» («Volver a Mock» in
  advanced mode) posts `{"models": "mock"}`.
- **Tiempos** (advanced mode only, UX-T06) shows `times_text` as plain text, and «Copiar» writes exactly that text to the clipboard. It is the only
  «Copiar» of the screen, and it copies the hours, never a setting.
- **Refresh.** The screen asks again every 4 seconds while it is open and when it is opened again. It never sends a
  request while the previous one is still running (the first answer of a process can take several seconds, and the
  screen says «Comprobando…» meanwhile). The sidebar shares the same request.
- **Plain text.** Titles, hours and `times_text` are printed as text, never as HTML.

## Result document

A completed run shows a «Documento» footer inside the final message of its thread, in the simple and in the advanced
mode. It holds the result of the run as Markdown and a «Guardar como Markdown» button.

- **What the document is.** The title is the first line of the workflow's `description`
  (120 characters at most), or its `id`. The body is the output of the result step
  (`result_step`, or the last completed step) rendered by `multiagent/documents.py`
  from the step's contract: `<`, `>` and `&` in values are escaped.
- **How it is shown.** As plain text in a `<pre>`. The Markdown is not drawn and no HTML is
  injected, so the card works under the GUI's CSP and Trusted Types.
- **How it is saved.** The browser builds the file: a `Blob` of type
  `text/markdown;charset=utf-8` and a temporary link with `download`. The server writes to no
  path. The file name is the title as a slug (lowercase, no accents, `-` between words, 60
  characters at most), the first 8 characters of the run id and `.md`, for example
  `resumen-de-documento-3f2a9c1b.md`.
- **When there is no document.** A run that has not completed answers 409 `invalid_state` with
  `details.reason` `run_not_completed`; a completed run with no step output answers `no_result`.
  The card is not shown and the thread shows no error.

| Where | Route or command |
| --- | --- |
| Thread card | `GET /gui/api/runs/{run_id}/document` (token): `{schema: "maf.run-document/1", run_id, title, step_id, filename, markdown}` |
| API | `GET /api/v1/runs/{run_id}/document.md`: the Markdown, with `Content-Disposition: attachment` |
| CLI | `multiagent run-document RUN_ID [--output FILE.md]`: prints the Markdown, or writes it and refuses to overwrite an existing file |

## Plan from «Nuevo chat»

When the free text of «Nuevo chat» needs more than one workflow (for example "Summarize this text,
then draft an email"), the server answers `plan_suggested` and the chat shows a **Borrador
del plan** card instead of one workflow. It is built from `plan_draft` of `POST
/gui/api/new-session/interpret` (see [Planning](PLANNING.md#gui)).

- **What the card shows.** The tasks in order, each with its title, what its workflow does (the
  description), the inputs it would receive as plain text and the tasks it goes after. If a bundle
  has `role:` steps and no approved team, the card says which team will be proposed. Every text is a
  text node: no `innerHTML`, so a title such as `<img onerror>` is shown as characters.
- **Simple and advanced mode.** Simple mode shows no workflow ids and no JSON. Advanced mode adds
  each task's `workflow` and `bundle`.
- **«Guardar el plan».** Sends `POST /gui/api/new-session/plan/save` with `{draft, confirmed:
  true}` and goes to the `href` the server returns (`#new/plan/<id>`), the plan thread, where
  **Aprobar** and **Rechazar** are. Saving approves nothing, creates no task or run, and proposes
  (never approves) the team versions the plan lacks. Approving the plan before its team still
  answers `team_not_approved`, and the thread says so.
- **«Cancelar».** Drops the draft in the browser; the server is not called.
- **Cloud and secrets.** The same confirmations as any message of the chat: `interpret` asks
  `cloud_confirmation_required` (`confirm_cloud`) and `secret_review_required` (with its
  `approval_id`) before the draft is made, and the chat resends after the person decides.

| File | Role |
| --- | --- |
| `js/plan-draft-model.js` | `planDraftRows`, `teamRows`, `planSaveBody`, `PLAN_SAVE_LABEL`: pure, tested with Node |
| `js/plan-draft.js` | `PlanDraftCard({ token, draft, catalog, onSaved, onCancel })` |
| `js/new-session.js` | Mounts the card for an answer with `reason: "plan_suggested"` |
| Help | `chat.plan_draft`, `chat.plan_save` |

## Continuity in the GUI

A task that hits a usage limit waits (`continuity.hold`, `docs/EXECUTORS.md`). The extension
`static/extensions/continuity/` (CNT-T06) shows that wait and lets a person decide; the data
comes from `multiagent/gui/continuity_api.py`, under the GUI token like every `/gui/api` route.

- **Decision card.** Who reached which limit (app and model), when it resets in local time
  and from which source (the app's notice, the plan's rule or the operator's fixed pause,
  marked as an estimate), the saved work (a patch of N files, or why there is none) and the
  hand-offs used (`0/1`). Choices: «Esperar hasta HH:MM», «Delegar a <app · model · level>»
  (with what would be sent) and «Decidir después». The card never acts for the person: each
  choice opens a confirmation that says what will be saved, and «Decidir después» saves
  nothing. A limit with no reset time (no credits) offers no «Esperar».
  If the app reported a time for such a wait, the card shows it only as information and says
  that the person has to resume the task. There is no «Cancelar».
  This hand-off never sends the conversation to the other app. To go on with another app and
  choose what it receives, switch from the chat itself (see «What travels when you switch»).
- **Where it shows.** The screen «Decisiones» (`#continuity`, the tasks that wait, until the
  project view brings «Qué tienes que hacer»), the right-panel section «Continuidad» (the card
  of the task held on the open session) and the node «En espera · hasta HH:MM» of the agent
  tree (the children of the session carry one `kind: "task"` node per held task, with
  `note: "waiting_limit"` and `reset_at`; the tree already draws that state).
- **Uso → Continuidad.** The mode, the wait threshold, the hand-off limit, «never during an
  integration», «automatic only per project» and the candidate apps with their state and
  policy. Read only: they are the contract defaults until the policy of CNT-T05 is configurable.
- **Routes.** `GET /gui/api/continuity/policy`, `GET /gui/api/continuity/decisions`,
  `GET /gui/api/continuity/session/{session_id}` and
  `POST /gui/api/tasks/{task_id}/continuity/decision` with `{decision_id, decision: "wait" |
  "delegate", executor_id?, expected_revision}`. A stale revision is a 409; repeating a
  `decision_id` returns the first result.
  What a candidate would receive (`sends`) is data, `{has_patch, files_total}`: the page
  writes the sentence in its language.
- **What a decision does.** It writes `hold.decision` and the event `continuity.decided`
  (`ref` is the `decision_id`). `wait` accepts the wait; the task resumes by itself at the
  reset. `delegate` records the chosen candidate and sets `hold.blocked` to
  `delegation_requested`, so `resume_due` leaves the task for a person; it starts no other
  executor and changes no assignee (the hand-off is CNT-T05), and `wait` takes it back. The
  GUI never acts for the person and never reads or writes an application.

## Open a session in its application

- **Codex:** follows a `codex://threads/<id>` link.
- **GitHub Copilot:** follows a `ghapp://sessions/<id>` link; the application
  asks the user to confirm.
- **Claude:** after confirmation in the page, the server starts
  `claude --desktop --resume <id>` in a new visible console from the user's
  home folder, with a cleaned environment. Set `GUI_ALLOW_LAUNCH=false` to
  disable launch; the page then shows the command to copy.

Claude and Copilot show new content after reopening the application. Codex
blocks writes while the application has the thread open; the GUI viewer only
reads the session.

## Limits, «Sin comprobar» and Copilot's cache

«Nuevo chat» and «Apps y modelos» say what is connected, what is unverified and what
has reached its limit, without spending any quota.

**How each tool is measured without spending.** Nothing here generates with a model.
The plan card asks Codex, Copilot and Claude for their current quota first. The commands run in
an empty temporary folder, with bounded output and a time limit. A failed live reading is
kept for one minute (three for Claude) and becomes a note; the saved source remains the fallback.
Claude is asked only from version 2.1.346, whose `/usage` answers without a model; if a model
ever answers it, the app is not asked again until the server restarts.

| Tool | Source | What it gives |
| --- | --- | --- |
| Claude | `claude -p /usage`; the `statusLine` JSON (`usage_claude_statusline_file`) and its own session files as fallback | Current 5-hour and weekly percent (all models) and reset; tokens per message and the reset when a limit was hit. The weekly limit of a single model is not shown |
| Codex | `codex app-server` account rate limits; session `token_count` events as fallback | Current 5-hour and weekly percent and reset; session tokens |
| Copilot | `copilot --headless --stdio` account quota; local quota cache (below) as fallback | Current premium interactions left, percent and monthly reset |
| agy | `agy -p /usage --output-format text` | The percent left and the reset of each window |
| Gemini | None: the API reports no quota | The card says «La API de Gemini no informa la cuota.» |

Connection verification keeps its own checks, and session tokens keep their existing readers.
Mock mode starts none of them unless `apps_signals_real` is enabled.

**What is read from Copilot's cache.** The file is `copilot-user-cache.json` under
`%LOCALAPPDATA%\copilot`, or the path in `USAGE_COPILOT_CACHE_FILE`
(`usage_copilot_cache_file`); a Mock server never looks for the default path. The
reader (`multiagent/sessions/usage_sources.py`) opens it read-only, skips the `//`
comment lines the file starts with, and takes the newest entry (`retrievedAt`) of the
current UTC month. From it, and only from it, it reads these fields:

- `quota_reset_date_utc`;
- inside `quota_snapshots.premium_interactions`: `entitlement`, `remaining` (or
  `quota_remaining`), `percent_remaining`, `unlimited`, `overage_permitted` and
  `timestamp_utc`.

Every other field is never read and never stored, whatever it holds: the account login,
tracking identifiers, endpoints and the rest of the JSON. The file is read only up to
256 KB and to three levels of nesting. Any doubt gives «sin dato»: a missing,
oversized or malformed file, an entry from another month, a reset that already passed,
an entitlement or balance that is missing (unless the plan is unlimited), or a percent
over 100.

A valid cache makes Copilot's row `verification: verified` and its session signed in,
so Copilot becomes selectable; a balance of zero or less shows «Límite alcanzado» even
when paid overage is allowed, because overage is money the framework never spends.

**What «Sin comprobar» means.** Gemini with its key set and enabled is selectable
(`verification: unverified`) and shown as «Sin comprobar»: no probe call is made, since
that would spend quota. The first real message is the probe. Its outcome is kept in the
memory of the process only (`multiagent/model_checks.py`), with no migration, and is lost
on restart, when the row goes back to «Sin comprobar»:

| Outcome | Row says |
| --- | --- |
| `verified` | «Conectado» |
| `key_invalid` | «Clave inválida» |
| `limit_reached` | «Límite alcanzado», with the reset time when the provider gave one |
| `no_access` | «Sin acceso» |

The key is never stored and the provider's own error text is never kept in the error.
**The real Gemini key is tried by the user at the end, never by an agent:** automated
checks use a fake Gemini client.

**«Límite alcanzado».** A limited row, run or launch carries
`limit: {code: "limit_reached", resets_at, target, suggestions}`, with up to three
connected alternatives. The GUI writes «Límite alcanzado · vuelve a las HH:MM» in local
time, or «Límite alcanzado · sin hora conocida» when no reset was observed; the time is
never guessed. Where a limit is shown, the available alternatives appear as buttons that
only change the selection and keep the text already typed.

**A new message and a long task.** A limit does not behave the same for both:

| Entry | Class | With a limit |
| --- | --- | --- |
| «Nuevo chat» free text | new message | Never switches model. Says «Límite alcanzado» and keeps the word search. |
| «Sesión única» with a model | new message | Does not switch; shows the time, suggests the available ones and keeps the text. |
| «Sesión única» with an executor | new message | The task is created with `continuity.mode = manual`, so it asks and never hands off by itself. |
| Planner with a model | new message | Already has no fallback. |
| Workflow runs (GUI, `multiagent run`, `POST /api/v1/runs`, MCP, worker), approved plans, executor tasks by CLI or API | long task | The router moves to the fallback as before; each attempt records `retry_at`. |

A run that exhausts its fallbacks fails as before. Its detail shows «Límite alcanzado»
and **Reintentar**, which opens «Nuevo chat» and relaunches nothing.

**agy's floors are a warning.** When the plan has less than 15 % left in a window that
applies to the chosen model, the connection row stays selectable and carries `warning`
(`reason`, `remaining_percent`, `resets_at`); the picker shows «Quedan X %; bajo el
piso del 15 %». **Aprobar y lanzar** is the person's confirmation (with no reason to confirm, the
send itself is the confirmation): it sends
`accept_quota_warning: true`, valid for that one new launch only (never for a resume or
an automatic one). At 0 % the plan limit always stops the launch as «límite alcanzado»,
and the framework never spends agy's AI credits. See
[`EXECUTORS.md`](EXECUTORS.md#controls-and-launch).

**Each group of models has its own limit (USO-T20).** Some apps have one quota for each group of
models, and a week of its own for some model. The server says which windows count for each model
(`services/quota_groups.py`): a window without a group counts for all of them, the week of one model
counts only for that model, and a model that cannot be placed counts with every window.
`GET /gui/api/composer/options` and `GET /gui/api/composer/executors` give it as `model_quota`, by
model: `state` (`ok`, `low`, `least` or `spent`), `remaining_percent`, `resets_at` and `windows`; only
for the apps that tell their models apart. A model without quota stays in the menu, off, with «sin
cuota» and the time it comes back. If it is the one in use nothing is changed for the person: the
button is off and a line names the models that do have quota. The warning under 15 % and
`accept_quota_warning` are about the chosen model. The app as a whole stops only when none of its models
has quota, when a window of all of them ran out, or when a job paused it; that pause comes as `pause`
(`until`, empty when no time is known) and the menus say «En pausa por un límite de uso».

A generic run that selects a cloud model needs the person's cloud confirmation
(`confirm_cloud` in `POST /gui/api/runs`, `--confirm-cloud` in `multiagent run`); the
server answers `422 cloud_confirmation_required` without it.

## Approvals

«Aprobaciones» (`#approvals`, an extension) is a tab of «Pendientes» (`#approvals` and
`#approvals/<id>` still open it); its cards and the click that decides are unchanged. It
lists the decisions that only a click in the GUI can give, each
as a card. Five kinds exist: a send that carries a secret (`secret_send`), the OSV.dev query of a bundle scan
(`osv_query`), the load of a flagged bundle (`bundle_load`), and the confirmation (`memory_trust`) or the
deletion (`memory_delete`) of a project memory note written as `user:`. The two bundle kinds are described in
[Bundle scans in Approvals](#bundle-scans-in-approvals); the secret send is stopped by the
[secret gate](security/secret-gate.md), which is always on. A memory card shows only the note's title, as
text: **Aprobar** makes the note trusted, or deletes it, which cannot be undone, and **Rechazar** leaves it as
it is. The note stays untrusted, or stays in place, until that click.

A secret card shows why the send was held, the destination (a model, or an executor and its model), where it
came from (a run, a task, «Nuevo chat» or the planner), the secret types and a masked sample. It never
shows the secret. **Aprobar este envío** authorizes that exact text for that destination once; **Rechazar**
closes the request so nothing goes out. There is no «remember» and no «approve all», and a different text
asks again. Opening or refreshing the view only lists the requests; it never decides or spends one.

**Reading an approval.** An approval says, in plain words, what will be sent and to whom (the app and its model, and the chat it came from as a link), why it was stopped, the risk, and how to decide. When the masked sample of a held send fits the start and the end of the path of a file in the project folder, one line says so; this is information only and the approval still waits for your decision. «← Back» returns to the chat you came from, or to Pending. In Pending, the whole card of an approval opens it. Below the pending approvals, «Decided recently» lists the ones decided in the last 7 days, 20 at most, newest first, with the decision, whether it was used and the masked sample, never the full value (read-only `GET /gui/api/approvals/recent`, with the GUI token). Leaving the list does not delete the record of events.

How the click is protected:

- **Startup code.** `multiagent gui` makes a random code at each start. The browser it opens receives it in the
  URL fragment next to the token, and `auth.js` exchanges it once with `POST /gui/api/approvals/session` for an
  `HttpOnly`, `SameSite=Strict` cookie limited to `/gui/api/approvals`. With `--no-browser` the printed URL
  carries the code, so open that URL yourself.
- **One browser.** Only the first exchange works for each start. A second tab or browser, or a page opened
  without the code, sees «Another tab or browser has already taken the approvals; restart the GUI», and the card
  asks you to restart the GUI. Restarting invalidates every cookie and code.
- **One code for each decision.** The card asks for a challenge code tied to that approval, its SHA-256 and the
  browser session (`POST /gui/api/approvals/{id}/challenge`), and sends the decision with it in the same click
  (`POST /gui/api/approvals/{id}/decision`). The code is valid once and for 120 seconds; **Intentar de nuevo**
  asks for another.

What happens next depends on the origin. A run waiting on `secret_review` goes back to the queue when you approve
and fails when you reject. A held executor task is checked right after the decision: if the text is the same, it
launches once; a rejection never launches it. In «Nuevo chat», a held message stays in the box and the card
links to «Aprobaciones»; after you decide, send it again and it goes with its `approval_id`. The tray, the CLI, the
HTTP API and MCP answer `user_click_required` for these approvals.

**On the run's card.** A run's tool call (`tool_approval`), its review before a function step (`function_review`),
a budget cut (`budget_cut_approval`) and an egress review (`egress_review`) are approved only with the same
protected click, given on the run's card in the thread (a tool call and a function review also under «Acciones
humanas»). They are not listed in «Aprobaciones» (hidden kind `run_person_approve`). In one click the approve button gets a one-use approval for
exactly that stop, asks its challenge, sends the decision with the cookie of this browser and approves the run with
it. That approval works once, and only during the 120 seconds after the decision: a later one is closed, approves
nothing (`409` `user_click_required` with the cause `invalid_or_expired_code`) and the run keeps waiting for a new
click. The GUI token alone, the CLI and the HTTP API never approve these waits; a review, an escalation, a content
review or a message stop is still approved with the token. When the click cannot go through, the card says why:
the window has no approvals session (open the GUI from its start link, or restart it), the approval took too long, the
request changed before the approval, or the approval is no longer valid.

The first real **Aprobar** is yours. The tests approve with a test client and seeded values, and no agent or
worker presses the button in the real GUI. The guide to the [secret gate](security/secret-gate.md) says what
the gate does not see and the risk that remains on a PC where programs run as the same user.

## Bundle scans in Approvals

«Aprobaciones» (`#approvals`, the extension `multiagent/gui/static/extensions/approvals/`) shows the two
decisions of a bundle scan as their own cards. Both come from an external bundle that was asked to load; see
[Bundle scan](security/bundle-scan.md) for what the scan does and what each verdict means.

- **Consulta a api.osv.dev** (`osv_query`). It names the bundle, the host `api.osv.dev` and the manifests whose
  package names and versions would leave the computer, or says that none were found. **Permitir la consulta**
  starts the scan; **No permitir** leaves the bundle «sin analizar».
- **Cargar este bundle** (`bundle_load`). It shows the verdict (Seguro, Con avisos, No instalar or Sin analizar),
  the coverage of each folder with the ones left unanalyzed marked, and the top 10 findings as plain text (level,
  rule, file and line, with the message cut at 200 characters) and how many more there are. A note says that the
  scan has no language model and that many high findings are false positives. A partial «No instalar» report keeps
  that recommendation and separately says «Cobertura parcial». The unchecked «Asumo los riesgos de cargar este
  bundle» box keeps **Cargar este bundle** disabled until checked; the server also requires it. **No cargar** stays
  available without the box. The box clears after a decision or when the card becomes stale.
- While a scan runs the card says «Escaneando · unos 25 s por carpeta», and the view polls
  `GET /gui/api/bundles/{name}/scan` every 3 s (every 10 s when idle) and refreshes when the scan ends.
- Each decision is a one-use approval bound to the bundle's fingerprint, like the other approvals of the view: it
  asks for a fresh code and sends the decision in the same click. There is no «remember» or «approve all».
- An edited bundle has a new fingerprint and is scanned again; a result for the old one does not carry over.

Reading the scan status never starts a scan. The cards only appear when a load request (`409
bundle_scan_pending` or `bundle_scan_blocked`) created the approval.

## Configuration

Settings are read from the environment using the uppercase names shown below,
or from the project's normal settings file. Session roots may be supplied as
a JSON list or as values separated by `;`.

| Setting | Default | Purpose |
| --- | --- | --- |
| `GUI_SESSION_ROOTS` | `[]` | Allowed working-folder roots for listing sessions; empty means none are listed. |
| `GUI_SESSION_SOURCES` | `["claude", "codex", "copilot", "antigravity", "framework"]` | Session sources to read. |
| `GUI_CLAUDE_HOME` | unset | Override Claude's session store location. |
| `GUI_CODEX_HOME` | unset | Override Codex's session store location. |
| `GUI_COPILOT_HOME` | unset | Override Copilot's session store location. |
| `GUI_ANTIGRAVITY_HOME` | unset (`~/.gemini/antigravity-cli`) | Override Antigravity's (agy) session store location. |
| `GUI_CLAUDE_DESKTOP_DIR` | unset | Override Claude Desktop's session directory. |
| `GUI_ALLOW_LAUNCH` | `true` | Allow the GUI to launch Claude Desktop sessions and the setup consoles of «Apps y modelos». |
| `GUI_NEW_SESSION_INTERPRET` | `true` | Let a model read the free text of «Nuevo chat» and propose a workflow and inputs; `false` always compares words. |
| `GUI_NEW_SESSION_MODEL` | `local_default` | Catalog model that reads that text, used until a person chooses another in Apps and models (a local model sends nothing out). |
| `GUI_TOKEN_FILE` | `~/.multiagent/gui-token` | GUI access-token file. |
| `GUI_TOKEN_OUTSIDE_HOME` | `false` | Allow the token file outside the user's home folder. |
| `INSTANCE_LABEL` | empty | Short plain-text name of this instance, shown in the header and the tab title. See «Instance label». |
| `GUI_HEARTBEAT_SECONDS` | `20.0` | SSE heartbeat interval. |
| `GUI_POLL_SECONDS` | `0.5` | Poll interval for GUI run/session updates. |
| `GUI_STREAM_MAX_SECONDS` | `0.0` | Maximum SSE connection duration; zero keeps it open until the client leaves. |

When `GUI_SESSION_ROOTS` is empty, the GUI explains how to configure it rather
than listing sessions. The store-location overrides are optional; unset values
use the readers' normal locations.

## Instance label

`INSTANCE_LABEL` names the instance you have open, for example `Prueba A`. When it is set:

- the header shows a badge with the label next to «Multi-Agent» and the «Test» badge;
- the browser tab title becomes `Prueba A · Multi-Agent Framework`, or `(3) Prueba A · Multiagent` while three items wait in «Pendientes».

Empty, the default, leaves the header and the title as they were.

The label is at most 40 characters and cannot contain control characters (a newline, a tab). Anything else stops the
start with an `ERROR:` line. It is plain text: it is never used in a path, a file name or a log, and the GUI shows it as
text even if it looks like HTML. A long label is cut with an ellipsis in a narrow header.

The label only names an instance. To run two instances side by side, give each its own `LOCAL_DIR` and `APP_PORT`; the
label then tells their windows apart. The GUI reads the label from `GET /gui/api/session` (`instance_label`).

## Security model

Every `/gui/api/*` request requires the local token in an
`Authorization: Bearer <token>` header. The API middleware also enforces a
Host allow-list and same-origin checks to mitigate DNS rebinding and CSRF.
State-changing requests accept JSON only. The GUI uses a strict Content
Security Policy with Trusted Types; its Preact and htm dependencies are
vendored under `multiagent/gui/static/vendor/`, with their licenses alongside.
SSE events use a resumable cursor.

The GUI pages (`/gui`, `/gui/`) and the files under `/gui/static/` are sent with
`Cache-Control: no-cache`: the browser may keep a copy but revalidates it, so after an
update it does not run stale scripts. `StaticFiles` still answers `304` with `ETag` and
`Last-Modified` when nothing changed. A response that already sets `Cache-Control`, such as
the `no-store` event stream, keeps its own, and `/gui/api/*` is unchanged.

The token is a local access credential, not an account or network access
mechanism. Keep the server on loopback and the token file private. Allowing a
token path outside the home folder is an explicit operator choice and is
refused by default.

## Read-only sessions and limitations

Session readers in `multiagent/sessions/` do not write or persist data.
SQLite stores are opened read-only, lines larger than 1 MB are skipped,
reasoning is never shown, and all session content is rendered as plain text.
Only sessions whose working folder is under a configured
`GUI_SESSION_ROOTS` path are listed.

Copilot desktop-only data is not read. The Antigravity (agy) reader lists conversations
from `~/.gemini/antigravity-cli/conversation_summaries.db` (metadata only: no models, no tokens, no messages).
Framework-run status is reduced to
active or idle. Long sessions do not have a "jump to end" control. The session
viewer is read-only; the separate Runs view is where the GUI creates and
manages framework runs.

The GUI HTTP routes live under `/gui/api`, are token-protected, and are not
part of the public `/api/v1` contract. The equivalent local, read-only session
commands are `multiagent sessions list`, `multiagent sessions show`, and
`multiagent sessions items`.

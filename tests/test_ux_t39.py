# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T39: one state and clear names for a job in every list.

While an app writes, every list says «Working»; «Waiting for your review» is only for a result that is there to be read, and a
job that cannot go on says «Waiting for your decision». The words come from one rule in the server (``services/job_state.py``)
and one in the page (``js/job-state.js``), each with its table of cases here. Part A: the sidebar, the recent conversations, the
jobs of an area and «Runs» with its detail. Part B: Offices, the floor plan and «Pending», which read the scene of the office and
the list of what waits."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from multiagent.contracts import RunStatus, WaitingReason
from multiagent.db.database import Database
from multiagent.gui import STATIC_DIR, runs as runs_api
from multiagent.run_request import RunRequest
from multiagent.services.job_state import JOB_STATES, REVIEW_REASONS, job_state
from edge_gate import needs_edge
from test_ofa_t15 import approved, waiting, world  # noqa: F401
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_ofa_t19 import kit
from tests.test_ofa_t19a import page as job_page

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
LANGS = ["en", "es"]
PLACE = "Pilot office · Writing"
WORDS = {"en": {"working": "Working", "review": "Waiting for your review", "decision": "Waiting for your decision", "done": "Complete"},
         "es": {"working": "Trabajando", "review": "Espera tu revisión", "decision": "Espera tu decisión", "done": "Completada"}}


def uri(name: str) -> str:
    return (JS / name).as_uri()


def extension(name: str, file: str) -> str:
    return (STATIC_DIR / "extensions" / name / file).as_uri()


def run_node(script: str) -> dict:
    done = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# --- the rule of the server ----------------------------------------------------------------------------------------------

def wait(reason: str | None) -> dict:
    return {"status": "waiting_human", "waiting_reason": reason}


SERVER = [
    # an app writes the text the run waits for: only the memory of this server knows it
    (wait("execute_step"), "working", "working"),
    (wait("execute_step"), "delivered", "working"),            # the list was read a moment before the text arrived
    # nobody has started, the app failed, or the server started again and forgot the app
    (wait("execute_step"), "idle", "decision"),
    (wait("execute_step"), "failed", "decision"),
    # there is something to read
    *[(wait(reason), "idle", "review") for reason in ("review", "approval_pending", "budget_exhausted", "", None)],
    (wait("review"), "delivered", "review"),
    (wait("review"), "working", "review"),                     # the text is there and the app is only being closed
    # the person has to choose, to allow or to repair something: nothing was made yet, whatever the reason is called
    *[(wait(reason), "idle", "decision") for reason in (
        "function_review", "content_review", "secret_review", "tool_approval", "research", "recovery", "reconcile", "escalation_approval", "limit_reached", "user_message",
        "budget_cut_approval", "egress_review", "function_failure", "a_reason_of_tomorrow")],
    ({"status": "running"}, "idle", "working"),
    ({"status": "queued"}, "idle", "queued"),
    ({"status": "paused"}, "idle", "paused"),
    ({"status": "completed"}, "delivered", "done"),
    ({"status": "failed"}, "idle", "failed"),
    ({"status": "interrupted"}, "idle", "failed"),
    ({"status": "cancelled"}, "failed", "cancelled"),
    ({"status": "rejected"}, "idle", "cancelled"),
    ({"status": "a_status_of_tomorrow"}, "idle", ""),
]


@pytest.mark.parametrize("run, app, expected", SERVER)
def test_the_state_of_a_job(run, app, expected):
    assert job_state(run, app) == expected


def test_the_table_has_every_status_and_every_reason_to_wait():
    assert {status.value for status in RunStatus} <= {run["status"] for run, _, _ in SERVER}
    assert {reason.value for reason in WaitingReason} <= {run.get("waiting_reason") for run, _, _ in SERVER}
    assert {state for _, _, state in SERVER} == {*JOB_STATES, ""}


def test_the_steps_of_a_run_and_its_job_share_what_a_review_is():
    assert runs_api.REVIEW_REASONS is REVIEW_REASONS


# --- the same job, moment by moment, in the list and in its detail --------------------------------------------------------

def listed(world, run_id: str) -> dict:
    answer = world.client.get("/gui/api/runs?limit=50", headers=world.headers)
    assert answer.status_code == 200, answer.text
    return next(row for row in answer.json() if row["id"] == run_id)


def detail(world, run_id: str) -> dict:
    answer = world.client.get(f"/gui/api/runs/{run_id}", headers=world.headers)
    assert answer.status_code == 200, answer.text
    return answer.json()


def app_is(world, run_id: str, state: str, **more) -> None:
    run = world.services.runs.get(run_id)
    world.services.office_app_step._remember(run_id, state=state, executor_id="claude_cli", step_id=run["waiting_step"],
                                             attempt=run["waiting_attempt"], **more)


def job_views(world, run_id: str) -> tuple[dict, dict]:
    return listed(world, run_id), detail(world, run_id)


def moments(world, read=job_views) -> dict:
    """What the real server answers (`read`) about one job of an office, at each moment of its life."""
    run_id, seen = waiting(world), {}

    def look(name: str) -> None:
        seen[name] = read(world, run_id)

    look("not_started")
    app_is(world, run_id, "working")
    look("working")
    world.services.office_app_step._statuses.clear()          # the program started again: nobody knows of that app any more
    look("restarted")
    app_is(world, run_id, "failed", reason="timeout")
    look("failed")
    assert approved(world, run_id, {"executor_id": "claude_cli"})[0].json()["reason"] == ""
    look("review")
    world.services.runs.approve(run_id)
    look("done")
    return seen


STATE_OF = {"not_started": "decision", "working": "working", "restarted": "decision", "failed": "decision", "review": "review", "done": "done"}


def test_the_list_and_the_detail_say_the_same_at_every_moment(world):  # noqa: F811
    seen = moments(world)
    assert {name: (row["job_state"], view["job_state"]) for name, (row, view) in seen.items()} == {
        name: (state, state) for name, state in STATE_OF.items()}
    for row, view in seen.values():
        assert row["display_name"] == view["display_name"] == PLACE
        assert (row["workflow_id"], row["bundle"]) == (view["workflow_id"], view["bundle"]) == ("draft", "pilot-office__writing")


def test_the_list_reads_no_job_again_to_know_whether_an_app_works(world, monkeypatch):  # noqa: F811
    run_id = waiting(world)
    app_is(world, run_id, "working")
    monkeypatch.setattr(world.services.runs, "get", lambda *args, **kwargs: pytest.fail("the list reads one job again"))
    assert listed(world, run_id)["job_state"] == "working"


def test_the_chat_of_the_job_still_names_the_app(world):  # noqa: F811
    run_id = waiting(world)
    app_is(world, run_id, "working")
    status = world.client.get(f"/gui/api/runs/{run_id}/app-step", headers=world.headers).json()
    assert (status["state"], status["executor_id"]) == ("working", "claude_cli")


def plain_run(world) -> str:
    return world.services.runs.create(RunRequest(workflow_id="ask_once", project_name="Notes", inputs={"task": "Say hello"}))["id"]


def test_a_job_without_an_office_or_whose_office_is_gone_stays_in_the_list(world, monkeypatch):  # noqa: F811
    run_id, plain = waiting(world), plain_run(world)
    assert "display_name" not in listed(world, plain) and detail(world, plain)["display_name"] == ""
    with monkeypatch.context() as gone:
        gone.setattr(world.services.offices, "list", lambda *args, **kwargs: [])       # the job is there, its office is not
        row, view = listed(world, run_id), detail(world, run_id)
        assert "display_name" not in row and view["display_name"] == ""
        assert (row["bundle"], row["job_state"], view["job_state"]) == ("pilot-office__writing", "decision", "decision")
    # Really removed, once its work ended: the server closes its record too, and the rest of the list is as it was.
    approved(world, run_id, {"executor_id": "claude_cli"})
    world.services.runs.approve(run_id)
    world.services.offices.remove("pilot-office", actor="user:local")
    assert listed(world, plain)["workflow_id"] == "ask_once"


# --- the rule of the page ------------------------------------------------------------------------------------------------

PAGE = [
    # what the server says of a job; its state here; the words, in Spanish and in English; whether it asks something of the person
    ({**wait("execute_step"), "job_state": "working"}, "working", "Trabajando", "Working", False),
    ({"status": "running", "job_state": "working"}, "working", "Trabajando", "Working", False),
    ({**wait("review"), "job_state": "review"}, "review", "Espera tu revisión", "Waiting for your review", True),
    ({**wait("execute_step"), "job_state": "decision"}, "decision", "Espera tu decisión", "Waiting for your decision", True),
    ({"status": "queued", "job_state": "queued"}, "queued", "En cola", "Queued", False),
    ({"status": "paused", "job_state": "paused"}, "paused", "Pausada", "Paused", False),
    ({"status": "completed", "job_state": "done"}, "done", "Completada", "Complete", False),
    ({"status": "failed", "job_state": "failed"}, "failed", "Falló", "Failed", False),
    ({"status": "interrupted", "job_state": "failed"}, "failed", "Interrumpida", "Interrupted", False),
    ({"status": "cancelled", "job_state": "cancelled"}, "cancelled", "Cancelada", "Cancelled", False),
    ({"status": "rejected", "job_state": "cancelled"}, "cancelled", "Rechazada", "Rejected", False),
    # an answer without the new field: what waits is never called a review
    (wait("review"), "decision", "Espera tu decisión", "Waiting for your decision", True),
    ({"status": "running"}, "working", "Trabajando", "Working", False),
    ({"status": "completed"}, "done", "Completada", "Complete", False),
]

NAMES = [
    # a job; its name, in Spanish and in English
    ({"display_name": "Panadería Luz · Menú", "bundle": "bakery__menu", "workflow_id": "draft"}, "Panadería Luz · Menú", "Panadería Luz · Menú"),
    ({"display_name": "", "bundle": "bakery__menu", "workflow_id": "draft"}, "Bakery · Menu", "Bakery · Menu"),       # the office was removed
    ({"bundle": None, "workflow_id": "ask_once"}, "Sesión única", "Single session"),
    ({"bundle": None, "workflow_id": "weekly_report"}, "Weekly report", "Weekly report"),
    ({"bundle": "general", "workflow_id": "review-flow"}, "Review flow", "Review flow"),        # a package that is not an office
    ({}, "r1", "r1"),
]


@needs_node
def test_the_words_and_the_names_of_a_job_in_the_page():
    out = run_node(f"""
      const {{ jobState, jobInfo, jobTitle, someWorking }} = await import({json.dumps(uri("job-state.js"))});
      const {{ setLanguage }} = await import({json.dumps(uri("i18n.js"))});
      const said = {{}};
      for (const lang of ["es", "en"]) {{
        setLanguage(lang);
        said[lang] = {{ states: {json.dumps([case[0] for case in PAGE])}.map((run) => [jobState(run), jobInfo(run)]),
          names: {json.dumps([case[0] for case in NAMES])}.map((run) => jobTitle({{ id: "r1", ...run }})) }};
      }}
      console.log(JSON.stringify({{ ...said, working: [someWorking([]), someWorking([{{ status: "queued" }}, {{ status: "completed" }}]),
        someWorking([{{ status: "queued" }}, {{ status: "waiting_human", job_state: "working" }}]), someWorking(null)] }}));
    """)
    for at, (run, state, es, en, asks) in enumerate(PAGE):
        for lang, word in (("es", es), ("en", en)):
            got, info = out[lang]["states"][at]
            assert (got, info["state"], info["label"], info["asks"]) == (state, state, word, asks), (run, lang)
            assert info["help"] and info["tone"], (run, lang)
    for at, (run, es, en) in enumerate(NAMES):
        assert (out["es"]["names"][at], out["en"]["names"][at]) == (es, en), run
    assert out["working"] == [False, False, True, False]


# --- the screens, with what the real server answers -----------------------------------------------------------------------

SCREENS = DOM_PRELUDE + r"""
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  // The clocks of the page only move when the test says so.
  const beats = new Map(); let lastBeat = 0;
  globalThis.setInterval = (run, ms) => { beats.set(++lastBeat, { run, ms }); return lastBeat; };
  globalThis.clearInterval = (id) => { beats.delete(id); };
  // Those of the lists: the counter of «Pending» has a clock of its own, which never reads the runs.
  const every = (ms) => [...beats.values()].filter((item) => item.ms === ms && !String(item.run).includes("polls"));
  const { setCurrentMode } = await import(__MODE__);
  const { setLanguage, t } = await import(__I18N__);
  const { render, html } = await import(__PREACT__);
  const { Sidebar } = await import(__SIDEBAR__);
  const { NewSession } = await import(__NEW_SESSION__);
  const { Runs } = await import(__RUNS__);
  const { CreateRun } = await import(__CREATE_RUN__);
  const { announceJob } = await import(__JOB_STATE__);
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => JSON.parse(JSON.stringify(payload)) });
  const refuse = (status = 422, code = "invalid_request") => reply({ detail: { code, message: "raw server text", details: {} } }, status);
  const W = { runs: [], views: {}, routes: {}, ...__WORLD__ };
  const calls = [];
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path).split("?")[0], method = options.method || "GET";
    calls.push(String(path));
    const own = W.routes[method + " " + url];
    if (own) return own(options.body ? JSON.parse(options.body) : null);
    if (url === "/gui/api/runs") return reply(W.runs);
    if (url === "/gui/api/runs/preview") return reply({ routing: { steps: [], catalog_models: [] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
    if (url.endsWith("/human-next")) return reply({ step_id: "write_draft", attempt: 1, prompt: "Write", prompt_id: "draft", prompt_version: "1", expected_schema: {}, prompt_sha256: "x" });
    if (url.startsWith("/gui/api/runs/")) return reply(W.views[url.split("/").pop()]);
    if (url === "/gui/api/sessions") return reply({ sessions: [], hint: null });
    if (url === "/gui/api/executors/launches") return reply({ launches: [] });
    if (url === "/gui/api/offices") return reply({ offices: [] });
    if (url === "/gui/api/projects") return reply({ projects: [] });
    if (url === "/gui/api/connections") return reply({ connections: [] });
    if (url === "/gui/api/composer/options") return reply({ options: [] });
    if (url === "/gui/api/composer/executors") return reply({ executors: [] });
    if (url === "/gui/api/project-folders") return reply({ folders: [] });
    if (url === "/gui/api/bundles" || url === "/gui/api/workflows") return reply([]);
    return reply({});
  };
  const words = (node) => (!node ? "" : node.nodeType === 3 ? node.data : node.childNodes.map(words).join(""));
  const allByClass = (root, name) => allElements(root).filter((node) => hasClass(node, name));
  const byClass = (root, name) => allByClass(root, name)[0];
  const byId = (root, id) => allElements(root).find((node) => node.id === id);
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const put = (node, value) => { node.value = value; node.emit("input", { target: node, currentTarget: node }); node.emit("change", { target: node, currentTarget: node }); };
  const tick = (node) => { node.checked = true; node.emit("change", { target: node, currentTarget: node }); };
  const draw = (view) => { const root = document.createElement("div"); render(view, root); return root; };
  const close = (root) => render(null, root);
  // Preact runs the effects of a draw in the next frame.
  const settled = () => pause(260);
  const sections = [];
  const sidebar = async (mode) => { const root = draw(html`<${Sidebar} token="fake" status="connected" route=${{ section: "home", id: null }} sections=${sections} mode=${mode} />`);
    await waitUntil(() => allByClass(root, "side-meta").length === W.runs.length, 5000, "the sidebar"); await settled(); return root; };
  const sideRows = (root) => allElements(root).filter((node) => node.localName === "a" && hasClass(node, "side-item") && byClass(node, "side-meta"))
    .map((node) => ({ title: words(byClass(node, "side-title")), meta: words(byClass(node, "side-meta")), dot: byClass(node, "status-dot").getAttribute("title") }));
  const recents = async () => { location._hash = "#new"; const root = draw(html`<${NewSession} token="fake" mock=${true} />`);
    await waitUntil(() => allByClass(root, "ns-recent-card").length > 0, 5000, "the recent conversations"); await settled(); return root; };
  const cards = (root) => allByClass(root, "ns-recent-card").map((node) => ({ title: words(allElements(node).find((item) => item.localName === "strong")),
    state: words(byClass(node, "ns-recent-status")), all: words(node) }));
  const runsPage = async (id = null) => { const root = draw(html`<${Runs} token="fake" status="connected" mock=${true} initialRunId=${id} />`);
    await waitUntil(() => Boolean(byClass(root, "run-list")) && (!id || Boolean(byId(root, "run-title"))), 5000, "Runs"); await settled(); return root; };
  const runRows = (root) => allElements(byClass(root, "run-list")).filter((node) => node.localName === "button")
    .map((node) => ({ title: words(byClass(node, "run-title")), state: words(byClass(node, "status-chip") || byClass(node, "badge")), all: words(node) }));
"""


def screens(steps: str, *, lang: str = "es", mode: str = "simple", **world_values) -> dict:
    paths = {"MODE": uri("gui-mode.js"), "I18N": uri("i18n.js"), "SIDEBAR": uri("sidebar.js"), "NEW_SESSION": uri("new-session.js"),
             "RUNS": uri("runs.js"), "CREATE_RUN": uri("create-run.js"), "JOB_STATE": uri("job-state.js"),
             "PREACT": (STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri()}
    script = SCREENS
    for name, path in paths.items():
        script = script.replace(f"__{name}__", json.dumps(path))
    script = script.replace("__WORLD__", json.dumps(world_values))
    return run_node(script + f"\n  setLanguage({json.dumps(lang)}); setCurrentMode({json.dumps(mode)});\n" + steps)


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("lang", LANGS)
def test_every_list_says_the_state_and_the_place_of_the_job(world, lang, mode):  # noqa: F811
    seen = moments(world)
    out = screens("""
      const said = {};
      for (const [name, [row, view]] of Object.entries(W.moments)) {
        W.runs = [row]; W.views = { [row.id]: view };
        const bar = await sidebar(__MODE_NAME__), home = await recents(), page = await runsPage(row.id);
        said[name] = { side: sideRows(bar)[0], card: cards(home)[0], row: runRows(page)[0], title: words(byId(page, "run-title")),
          chip: words(byClass(page, "status-line")), summary: words(byClass(page, "summary")), step: words(byClass(page, "steps")),
          meta: words(allElements(byClass(page, "run-detail")).find((node) => node.localName === "header")) };
        [bar, home, page].forEach(close);
      }
      console.log(JSON.stringify(said));
    """.replace("__MODE_NAME__", json.dumps(mode)), lang=lang, mode=mode, moments=seen)
    every = WORDS[lang]
    for name, state in STATE_OF.items():
        said, word = out[name], every[state]
        places = {"sidebar": said["side"]["meta"] if state != "done" else said["side"]["dot"], "recent": said["card"]["state"],
                  "runs": said["row"]["state"], "detail": said["chip"]}
        assert [place for place, text in places.items() if word.lower() not in text.lower()] == [], (name, places)
        others = [every[other] for other in ("working", "review", "decision") if other != state]
        assert [place for place, text in places.items() for other in others if other in text] == [], (name, places)
        assert said["side"]["title"] == said["card"]["title"] == PLACE, name
        assert said["row"]["title"].startswith(PLACE) and said["title"].startswith(PLACE), name
        # the id of the program stays in the background, only in advanced mode
        for text in (said["side"]["meta"], said["card"]["all"], said["row"]["all"], said["meta"]):
            assert ("draft" in text) is (mode == "advanced"), (name, text)
    working = out["working"]
    ask = every["review"].split(" ")[0]                       # «Espera…» / "Waiting…"
    assert ask not in working["summary"] and ask not in working["step"] and ask not in json.dumps(working["side"], ensure_ascii=False)


@needs_node
def test_a_job_without_an_office_and_one_of_a_removed_office_have_a_readable_name(world, monkeypatch):  # noqa: F811
    run_id, plain = waiting(world), plain_run(world)
    monkeypatch.setattr(world.services.offices, "list", lambda *args, **kwargs: [])
    rows = [listed(world, run_id), listed(world, plain)]
    views = {run: detail(world, run) for run in (run_id, plain)}
    out = screens("""
      const said = {};
      for (const mode of ["simple", "advanced"]) {
        setCurrentMode(mode);
        const bar = await sidebar(mode), home = await recents(), list = await runsPage();
        const titles = [];
        for (const row of W.runs) { const page = await runsPage(row.id); titles.push(words(byId(page, "run-title"))); close(page); }
        said[mode] = { side: sideRows(bar), cards: cards(home), rows: runRows(list), titles };
        [bar, home, list].forEach(close);
      }
      console.log(JSON.stringify(said));
    """, lang="en", runs=rows, views=views)
    for mode, said in out.items():
        side = {row["title"]: row["meta"] for row in said["side"]}
        assert set(side) == {PLACE, "Single session"}
        assert [row["title"].split(" · ")[0] for row in said["rows"]] == ["Pilot office", "Single session"]
        assert [title.startswith(name) for title, name in zip(said["titles"], (PLACE, "Single session"))] == [True, True]
        assert "ask_once" not in "".join(card["title"] for card in said["cards"]) + "".join(row["title"] for row in said["rows"] + said["side"])
        assert [card["title"] for card in said["cards"]] == [PLACE, "Notes"]
        seen = [side["Single session"], said["rows"][1]["all"], said["cards"][1]["all"]]
        assert ["ask_once" in text for text in seen] == [mode == "advanced"] * 3, seen


@needs_node
@pytest.mark.parametrize("lang", LANGS)
def test_the_jobs_of_an_area_say_the_state_of_each_one(lang):
    states = ["working", "review", "decision"]
    runs = [{"id": f"r{at}", "workflow_id": "draft", "bundle": "bakery__menu", "project_name": "Panadería Luz", "status": "waiting_human",
             "created_at": "2026-12-28T10:00:00Z", "display_name": "Panadería Luz · Menú", "job_state": state} for at, state in enumerate(states)]
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ lang: {json.dumps(lang)} }});
      await send("/continuar");
      await waitUntil(() => allByClass("ns-run").length === 3, 5000, "the jobs: " + said().join(" | "));
      const jobs = () => allByClass("ns-run").map((node) => [words(byClass("ns-card-name", node)), words(byClass("badge", node))]);
      const before = jobs(); await pause(260);                    // the effects of that draw
      W.runs = W.runs.map((run) => ({{ ...run, job_state: "review" }}));
      const {{ announceJob }} = await import({json.dumps(uri("job-state.js"))});
      announceJob("r0", false);
      await waitUntil(() => jobs()[0][1] !== before[0][1], 5000, "the list follows the job");
      console.log(JSON.stringify({{ before, after: jobs() }}));
    """, runs=runs)
    assert out["before"] == [["Panadería Luz · Menú", WORDS[lang][state]] for state in states]
    assert out["after"] == [["Panadería Luz · Menú", WORDS[lang]["review"]]] * 3


# --- the lists follow the job, and read only the jobs ---------------------------------------------------------------------

def job(run_id: str, state: str, **more) -> dict:
    return {"id": run_id, "workflow_id": "draft", "bundle": "bakery__menu", "display_name": "Bakery · Menu", "project_name": "Bakery",
            "created_at": "2026-12-28T10:00:00Z", "updated_at": "2026-12-28T10:00:00Z", "job_state": state,
            **({"status": "completed"} if state == "done" else wait("review" if state == "review" else "execute_step")), **more}


@needs_node
@pytest.mark.parametrize("place", ["sidebar", "recents", "runsPage"])
def test_an_open_list_asks_for_the_jobs_every_five_seconds_while_one_works(place):
    out = screens(f"""
      const root = await {place}({'"simple"' if place == "sidebar" else ""});
      const read = () => words(root);
      const idle = every(5000).length;
      const before = read();
      calls.length = 0;
      // The person starts a job in another part of the page: the server does not know of the app yet.
      announceJob("r1", true);
      await waitUntil(() => read().includes("Working"), 5000, "the list says it at once"); await settled();
      const started = {{ calls: [...calls], clocks: every(5000).length }};
      W.runs = [W.job.working]; calls.length = 0;
      every(5000).forEach((item) => item.run()); await settled();
      const during = {{ calls: [...calls], clocks: every(5000).length, text: read() }};
      // The text arrives while another window waits for it: nobody announces it here, only the clock.
      announceJob("r1", false); await settled(); await settled();
      W.runs = [W.job.review]; calls.length = 0;
      every(5000).forEach((item) => item.run()); await settled();
      const after = {{ calls: [...calls], clocks: every(5000).length, text: read() }};
      close(root);
      console.log(JSON.stringify({{ idle, before, started, during, after, left: every(5000).length }}));
    """, lang="en", runs=[job("r1", "decision")], job={state: job("r1", state) for state in ("working", "review")})
    assert out["idle"] == 0 and "Waiting for your decision" in out["before"]
    for name in ("started", "during", "after"):
        assert out[name]["calls"] and all(path.startswith("/gui/api/runs?") for path in out[name]["calls"]), (name, out[name]["calls"])
    assert out["started"]["clocks"] == out["during"]["clocks"] == 1 and "Working" in out["during"]["text"]
    assert len(out["during"]["calls"]) == len(out["after"]["calls"]) == 1
    assert "Waiting for your review" in out["after"]["text"] and "Working" not in out["after"]["text"]
    assert out["after"]["clocks"] == out["left"] == 0            # nobody works: the bar goes back to its minute


@needs_node
@pytest.mark.parametrize("place", ["sidebar", "recents", "runsPage"])
def test_a_page_nobody_sees_reads_nothing_and_goes_on_when_it_is_seen_again(place):
    """In «Runs» the detail is open too: it keeps the same pace, and rests like the lists."""
    out = screens(f"""
      W.views = {{ r1: {{ ...W.runs[0], steps: [], counters: {{}}, history: [], artifacts: [], events: [], cursor: {{}}, waiting: {{ reason: "execute_step", step_id: "a", attempt: 1 }} }} }};
      const root = await {place}({dict(sidebar='"simple"', runsPage='"r1"').get(place, "")});
      const beat = async () => {{ calls.length = 0; every(5000).forEach((item) => item.run()); await settled(); return calls.map((path) => path.split("?")[0]); }};
      const clocks = every(5000).length;
      document.hidden = true; const hidden = await beat();
      document.hidden = false; const seen = await beat();
      close(root);
      console.log(JSON.stringify({{ clocks, hidden, seen, left: every(5000).length }}));
    """, lang="en", runs=[job("r1", "working")])
    reads = ["/gui/api/runs"] + (["/gui/api/runs/r1"] if place == "runsPage" else [])
    assert out == {"clocks": len(reads), "hidden": [], "seen": reads, "left": 0}


@needs_node
def test_a_late_answer_never_undoes_a_newer_one():
    out = screens("""
      const root = await sidebar("simple");
      let first; const held = new Promise((resolve) => { first = resolve; });
      const answers = [() => held.then(() => reply([W.job.working])), () => reply([W.job.review])];
      W.routes["GET /gui/api/runs"] = () => (answers.shift() || (() => reply([W.job.review])))();
      every(60000).forEach((item) => item.run());               // the read of the minute starts, and is slow
      announceJob("r1", false);
      await waitUntil(() => words(root).includes("Waiting for your review"), 5000, "the newer answer");
      first(); await settled();
      const text = words(root);
      close(root);
      console.log(JSON.stringify(text));
    """, lang="en", runs=[job("r1", "decision")], job={state: job("r1", state) for state in ("working", "review")})
    assert "Waiting for your review" in out and "Working" not in out


@needs_node
def test_the_detail_of_a_run_follows_its_job_and_says_how_often_it_looks(world):  # noqa: F811
    seen = moments(world)
    out = screens("""
      const [row, view] = W.moments.working;
      W.runs = [row]; W.views = { [row.id]: view };
      const page = await runsPage(row.id);
      const notice = () => allByClass(page, "notice").map(words).join(" ");
      const working = { notice: notice(), clocks: every(5000).length };
      W.runs = [W.moments.review[0]]; W.views = { [row.id]: W.moments.review[1] };
      every(5000).forEach((item) => item.run()); await settled();
      const review = { notice: notice(), chip: words(byClass(page, "status-line")), row: runRows(page)[0].state, clocks: [every(5000).length, every(10000).length] };
      close(page);
      console.log(JSON.stringify({ working, review }));
    """, lang="en", moments={name: seen[name] for name in ("working", "review")})
    assert "every 5 seconds" in out["working"]["notice"] and out["working"]["clocks"] == 2          # the list and the detail
    assert "Waiting for your review" in out["review"]["chip"] and out["review"]["row"] == "Waiting for your review"
    assert "every 10 seconds" in out["review"]["notice"] and out["review"]["clocks"] == [0, 1]


@needs_node
def test_a_decision_out_of_date_says_why_and_reads_the_run_again(world):  # noqa: F811
    run_id = waiting(world)
    assert approved(world, run_id, {"executor_id": "claude_cli"})[0].json()["reason"] == ""
    row, view = job_views(world, run_id)
    world.services.runs.request_changes(run_id, "Shorter")    # another window asked for a change of the same result
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    out = screens("""
      const id = W.runs[0].id, approve = () => allElements(page).find((node) => node.localName === "button" && words(node) === "Approve");
      const state = () => words(byClass(page, "status-line")), alerts = () => allElements(page).filter((node) => node.getAttribute?.("role") === "alert").map(words);
      W.routes["POST /gui/api/runs/" + id + "/approve"] = async () => { await pause(1); W.views[id] = W.now; return refuse(409, "invalid_state"); };
      const page = await runsPage(id);
      const before = { state: state(), alerts: alerts(), disabled: approve().disabled };
      click(approve());
      await waitUntil(() => alerts().length > 0, 5000, "the message of the refusal");
      await waitUntil(() => state().includes("Waiting for your decision"), 5000, "the run as it is now");
      console.log(JSON.stringify({ before, after: { alerts: alerts(), approve: Boolean(approve()) } }));
      close(page);
    """, lang="en", runs=[row], views={run_id: view}, now=detail(world, run_id))
    assert "Waiting for your review" in out["before"]["state"] and out["before"]["alerts"] == [] and out["before"]["disabled"] is False
    assert out["after"] == {"alerts": ["This action is no longer available."], "approve": False}


# --- who announces it -----------------------------------------------------------------------------------------------------

FOLLOW = f"""
      const {{ JOB_EVENT, jobState }} = await import({json.dumps(uri("job-state.js"))});
      const {{ subscribe }} = await import({json.dumps(uri("bus.js"))});
      const heard = [];
      const asked = () => jobState({{ id: "run-1", status: "waiting_human", waiting_reason: "execute_step", job_state: "decision" }});
      subscribe((event) => {{ if (event.type === JOB_EVENT) heard.push([event.run_id, asked()]); }});
"""


@needs_node
def test_a_job_is_announced_when_it_starts_and_when_it_ends_also_after_a_change():
    out = job_page(FOLLOW + """
      start(); await show(); await waitUntil(() => server.gate, 4000, "the app works");
      const first = heard.splice(0);
      server.deliver("Wi-Fi", "One text."); await has("One text."); await settle();
      const ended = heard.splice(0);
      press("Ask for a change"); await settle();
      await write("Shorter, please"); enter(); await waitUntil(() => server.gate, 4000, "the app works again"); await settle();
      const change = heard.splice(0);
      server.fail("timeout"); await waitUntil(() => heard.length > 0, 4000, "the failure is announced"); await settle();
      done({ first, ended, change, failed: heard });
    """, language="en")
    assert out["first"] == [["run-1", "working"]] and out["ended"] == out["failed"] == [["run-1", "decision"]]
    assert out["change"] == [["run-1", "decision"], ["run-1", "working"]]        # the person decides, and the app starts again


# --- «ready» is never next to something that says otherwise ----------------------------------------------------------------

READY_LINES = {"en": ("Ready to create the run.", "Ready. Nothing runs", "Ready to launch:"),
               "es": ("Todo listo para crear la ejecución.", "Todo listo: nada se ejecuta", "Listo para lanzar:")}
WORKFLOW = """
      const later = () => { let open; const promise = new Promise((resolve) => { open = resolve; }); return [promise, open]; };
      const spec = { id: "write_draft", description: "Write a clear text", inputs: [], steps: [] };
      const good = () => reply({ routing: { steps: [], catalog_models: [] }, steps: [], missing_inputs: [], empty_optional_inputs: [] });
      W.routes["GET /gui/api/workflows"] = () => reply([{ id: "write_draft", description: "Write a clear text" }]);
      W.routes["GET /gui/api/workflows/write_draft/inputs"] = () => reply(spec);
      W.routes["POST /gui/api/new-session/interpret"] = () => reply({ source: "keywords", reason: "no_model", proposal: null });
      W.routes["POST /gui/api/runs/preview"] = good;
      W.routes["POST /gui/api/runs"] = () => refuse();
"""


@needs_node
@pytest.mark.parametrize("lang", LANGS)
def test_the_form_is_ready_only_with_nothing_wrong_nothing_on_its_way_and_the_box_ticked(lang):
    out = screens(WORKFLOW + """
      const said = {};
      const [apps, answer] = later();
      W.routes["GET /gui/api/connections"] = () => apps;
      const open = async (box = true) => {
        const root = draw(html`<${CreateRun} token="fake" mock=${false} onClose=${() => {}} onCreated=${() => {}} />`);
        await waitUntil(() => words(byId(root, "cr-workflow")).includes("write_draft"), 5000, "the workflows"); await settled();
        put(byId(root, "cr-workflow"), "write_draft"); put(byId(root, "cr-project"), "Example"); await settled();
        if (box) tick(allElements(root).filter((node) => node.localName === "input" && node.type === "checkbox").at(-1));
        return root;
      };
      const line = (root) => words(byId(root, "cr-blockers")).trim();
      const settledForm = async () => { await pause(700); };
      const root = await open(false); await settledForm();
      said.unticked = line(root);
      tick(allElements(root).filter((node) => node.localName === "input" && node.type === "checkbox").at(-1)); await settledForm();
      said.checking = line(root);
      answer(reply({ connections: [] })); await settledForm();
      said.ready = line(root);
      const form = allElements(root).find((node) => node.localName === "form");
      form.emit("submit", { target: form });
      await waitUntil(() => allElements(root).some((node) => node.getAttribute("role") === "alert"), 5000, "the error"); await settled();
      said.refused = line(root); said.button = allElements(form).find((node) => node.localName === "button" && node.type === "submit").disabled;
      close(root);
      W.routes["GET /gui/api/connections"] = () => refuse(500, "internal");
      const broken = await open(); await settledForm();
      said.broken = line(broken); close(broken);
      W.routes["GET /gui/api/connections"] = () => reply({ connections: [] });
      W.routes["POST /gui/api/runs/preview"] = () => refuse();
      const wrong = await open(); await settledForm();
      said.preview = line(wrong); close(wrong);
      console.log(JSON.stringify(said));
    """, lang=lang, mode="advanced")
    ready = READY_LINES[lang][0]
    assert out["ready"] == ready and out["button"] is False               # it can be tried again after a refusal
    assert out["checking"] == {"en": "Checking the details…", "es": "Comprobando los datos…"}[lang]
    assert out["unticked"].startswith({"en": "Not ready to create yet.", "es": "No se puede crear todavía."}[lang])
    assert out["refused"] == out["broken"] == out["preview"] == ""


@needs_node
@pytest.mark.parametrize("lang", LANGS)
def test_the_summary_is_ready_only_with_nothing_wrong_nothing_on_its_way_and_the_box_ticked(lang):
    out = screens(WORKFLOW + """
      const said = {}, [first, answer] = later();
      W.routes["POST /gui/api/runs/preview"] = () => first;
      location._hash = "#new";
      const root = draw(html`<${NewSession} token="fake" mock=${false} />`);
      await waitUntil(() => Boolean(byId(root, "ns-composer-input")), 5000, "the box"); await settled();
      const send = async (text) => { put(byId(root, "ns-composer-input"), text); await pause(60); byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") }); };
      await send("Write a clear text");
      await waitUntil(() => Boolean(byClass(root, "ns-card-name")), 5000, "the workflow's card");
      click(allElements(root).find((node) => node.localName === "button" && hasClass(node, "ns-card")));
      await waitUntil(() => Boolean(byClass(root, "ns-question")), 5000, "the project question");
      await send("Example");
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "the summary"); await settled();
      const summary = () => words(byClass(root, "ns-confirm"));
      const boxes = () => allElements(byClass(root, "ns-confirm")).filter((node) => node.localName === "input" && node.type === "checkbox");
      const launch = () => allElements(byClass(root, "ns-confirm")).find((node) => node.localName === "button" && node.textContent.trim() === t("new_session.launch"));
      said.checking = summary();
      tick(boxes().at(-1)); await settled();
      said.checking_ticked = summary();
      answer(await good());
      await waitUntil(() => !launch().disabled, 5000, "it can be launched"); await settled();
      said.ready = summary();
      boxes().at(-1).checked = false; boxes().at(-1).emit("change", { target: boxes().at(-1), currentTarget: boxes().at(-1) }); await settled();
      said.unticked = summary();
      tick(boxes().at(-1)); await waitUntil(() => !launch().disabled, 5000, "ticked again");
      click(launch());
      await waitUntil(() => allElements(root).some((node) => node.getAttribute("role") === "alert"), 5000, "the refusal"); await settled();
      said.refused = summary();
      close(root);
      console.log(JSON.stringify(said));
    """, lang=lang, mode="advanced")
    lines = READY_LINES[lang][1:]
    ready = out.pop("ready")
    assert [line for line in lines if line not in ready] == []
    assert {name: [line for line in lines if line in text] for name, text in out.items()} == {
        name: [] for name in ("checking", "checking_ticked", "unticked", "refused")}


@needs_node
@pytest.mark.parametrize("lang", LANGS)
def test_the_review_of_a_single_session_asks_for_its_box_before_it_says_ready(lang):
    out = screens(WORKFLOW + f"""
      const {{ SingleSession }} = await import({json.dumps(uri("new-session.js"))});
      W.routes["POST /gui/api/runs/preview"] = (body) => reply({{ steps: [], missing_inputs: [], empty_optional_inputs: [], routing: {{
        steps: [{{ step_id: "answer", model_options: body.execution_mode === "cloud" ? [] : ["local_default"] }}], catalog_models: [{{ id: "local_default", provider: "ollama" }}] }} }});
      const nothing = () => {{}};
      const root = draw(html`<${{SingleSession}} token="fake" mock=${{false}} connections=${{{{ connections: [{{ id: "ollama", enabled: true, available: true }}] }}}} task="Say hello"
        onTaskChange=${{nothing}} project="" projects=${{[]}} onProject=${{nothing}} onMode=${{nothing}} onForm=${{nothing}} initialProvider="ollama" />`);
      await waitUntil(() => byClass(root, "ns-send") && !byClass(root, "ns-send").disabled, 5000, "the box is ready");
      byClass(root, "ns-composer").emit("submit", {{ target: byClass(root, "ns-composer") }});
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "the review"); await settled();
      const before = words(byClass(root, "ns-confirm"));
      tick(allElements(byClass(root, "ns-confirm")).find((node) => node.localName === "input" && node.type === "checkbox")); await settled();
      const after = words(byClass(root, "ns-confirm"));
      close(root);
      console.log(JSON.stringify({{ before, after, asks: t("new_session.office_start_confirm_first") }}));
    """, lang=lang, mode="advanced")
    ready = READY_LINES[lang][1]
    assert ready not in out["before"] and out["asks"] in out["before"]
    assert ready in out["after"] and out["asks"] not in out["after"]


# --- part B, the server: the same job in the scene of its office and in «Pending» -------------------------------------------

WAITS = ("review", "decision", "Espera tu decisión", {"drafter", "reviewer"}, "pending")
OFFICE_OF = {
    # the moment: the code of the scene and the field that says more; the words for whoever reads only the server; who is marked
    # in the area (`reviewer` is the person); and the list of «Pending» that has it
    "not_started": WAITS,
    "working": ("doing", "working", "Trabajando", {"drafter"}, "background"),
    "restarted": WAITS,
    "failed": WAITS,
    "review": ("review", None, "Espera tu revisión", {"drafter", "reviewer"}, "pending"),
    "done": ("done", None, "Terminada", {"drafter"}, None),
}


def office_views(world, run_id: str) -> dict:
    """What Offices, the floor plan and «Pending» read, once, about this job."""
    def ask(path: str) -> dict:
        answer = world.client.get("/gui/api" + path, headers=world.headers)
        assert answer.status_code == 200, answer.text
        return answer.json()
    return {"scene": ask("/offices/pilot-office/scene"), "pending": ask("/pending"), "background": ask("/pending/background")}


def test_the_scene_and_pending_say_the_state_of_the_job_at_every_moment(world):  # noqa: F811
    seen = moments(world, office_views)
    for name, (code, field, label, marked, place) in OFFICE_OF.items():
        scene = seen[name]["scene"]
        [area] = scene["areas"]
        assert (scene["schema"], area["state"], area.get("job_state"), area["label"]) == ("maf.office-scene/1", code, field, label), name
        members = {member["id"]: (member["state"], member.get("job_state"), member["label"]) for member in area["members"]}
        assert {who for who, (state, *_) in members.items() if state != "idle"} == marked, name
        assert {members[who] for who in marked} == {(code, field, label)}, name
        found = {at: [item for item in seen[name][at]["items"] if item["type"] == "run"] for at in ("pending", "background")}
        assert [at for at, items in found.items() if items] == ([place] if place else []), name
        assert [item["job_state"] for item in found["pending"]] == ([STATE_OF[name]] if place == "pending" else []), name
        assert [(item["reason"], item["reason_code"]) for item in found["background"]] == ([("Running", "running")] if place == "background" else [])


def test_the_scene_reads_no_more_for_each_job(world, monkeypatch):  # noqa: F811
    first, second = waiting(world), waiting(world)
    reads, connect = [], Database.connect

    def look() -> tuple[str | None, int]:
        with monkeypatch.context() as watched:
            watched.setattr(Database, "connect", lambda self: reads.append(1) or connect(self))
            watched.setattr(world.services.runs, "get", lambda *args, **kwargs: pytest.fail("the scene reads one job again"))
            reads.clear()
            [area] = world.services.offices.scene("pilot-office")["areas"]
        return area.get("job_state"), len(reads)

    state, before = look()
    assert state == "decision"
    app_is(world, first, "working")
    app_is(world, second, "working")
    assert look() == ("working", before)
    waiting(world)                                              # one more job: the same reads
    assert look() == ("decision", before)


# --- part B, the page: one table for the drawing and the list of an office, one for «Pending» ------------------------------

OFFICE_WORDS = [
    # what the scene says; in Offices and in the floor plan, in Spanish and in English; the tone of the drawing
    (("doing", "working"), ("Trabajando", "Working"), ("Trabajando", "Working"), "busy"),
    (("review", None), ("Espera tu revisión", "Waiting for your review"), ("Espera tu revisión", "Waiting for your review"), "wait"),
    (("review", "decision"), ("Espera tu decisión", "Waiting for your decision"), ("Espera tu decisión", "Waiting for your decision"), "wait"),
    (("doing", None), ("En curso", "In progress"), ("En curso", "In progress"), "busy"),               # a plan or its task: it may be waiting
    (("idle", None), ("Sin trabajo ahora", "Not working now"), ("Sin trabajo ahora", "Not working now"), "idle"),
    (("done", "a_state_of_tomorrow"), ("Terminada", "Done"), ("Terminado", "Done"), "ok"),
]
STEPS = {"es": {"review": ("Espera tu revisión: Menú y la oficina", "Abrir la revisión"), "decision": ("Espera tu decisión: Compras", "Abrir Pendientes")},
         "en": {"review": ("Waiting for your review: Menú and the office", "Open the review"), "decision": ("Waiting for your decision: Compras", "Open Pending")}}
LINES = [
    # who wrote the last text and the state of the position; the line under its name, in Spanish and in English
    (("human:app:claude_cli:unspecified", "review"), "Trabaja con Claude", "Works with Claude"),
    (("human:app:codex_cli:gpt-6-luna", "done"), "Trabaja con Codex", "Works with Codex"),
    (("ollama:llama3", "doing"), "Trabaja con Ollama", "Working with Ollama"),
    (("acme-model", "doing"), "Trabajando", "Working"),
    (("acme-model", "review"), "Agente", "Agent"),
    (("human:manual:unspecified", "done"), "Agente", "Agent"),
    (("", "doing"), "Agente", "Agent"),
]


@needs_node
def test_the_words_of_a_job_in_offices_and_in_the_floor_plan():
    areas = [{"id": "a", "name": "Menú", "state": state, **({"job_state": job} if job else {}), "label": "server text",
              "members": [{"id": "m", "kind": "agent", "name": "Ana", "state": state, **({"job_state": job} if job else {}), "label": "server text"}]}
             for (state, job), *_ in OFFICE_WORDS]
    waits = {"orchestrator": {"state": "review"}, "areas": [{"id": "menu", "name": "Menú", "state": "review", "members": []},
                                                            {"id": "shop", "name": "Compras", "state": "review", "job_state": "decision", "members": []}]}
    members = [{"kind": "agent", "name": "Ana", "worker": worker, "state": state} for (worker, state), *_ in LINES]
    out = run_node(f"""
      const {{ setLanguage }} = await import({json.dumps(uri("i18n.js"))});
      await import({json.dumps(extension("offices", "i18n.js"))}); await import({json.dumps(extension("floor_plan", "i18n.js"))});
      const list = await import({json.dumps(extension("offices", "model.js"))}), plan = await import({json.dumps(extension("floor_plan", "model.js"))});
      const areas = {json.dumps(areas)}, said = {{}};
      for (const lang of ["es", "en"]) {{
        setLanguage(lang);
        said[lang] = {{
          rows: areas.map((area) => list.officeRows({{ orchestrator: {{}}, areas: [area] }}, null, "simple").slice(1).map((row) => row.label)),
          plan: areas.map((area) => ({{ info: plan.stateInfo(area.state, area.job_state), node: plan.nodeLabel(area.members[0], area),
            lines: plan.describeScene({{ orchestrator: {{ enabled: true, state: area.state, job_state: area.job_state }}, areas: [area] }}) }})),
          steps: list.officeStatus({{ id: "o" }}, {json.dumps(waits)}, null).steps.map((step) => [step.code, step.text, step.label, step.href]),
          lines: {json.dumps(members)}.map((member) => list.memberLine(member, "simple")),
        }};
      }}
      console.log(JSON.stringify(said));
    """)
    for at, (scene, listed_words, drawn_words, tone) in enumerate(OFFICE_WORDS):
        for lang, word, drawn in zip(("es", "en"), listed_words, drawn_words):
            assert out[lang]["rows"][at] == [word, word], (scene, lang)
            plan = out[lang]["plan"][at]
            assert plan["info"] == {"tone": tone, "text": drawn}, (scene, lang)
            assert plan["node"].endswith(drawn) and all(drawn in line for line in plan["lines"]) and plan["lines"][1].count(drawn) == 2, (scene, lang)
    for lang in LANGS:
        assert out[lang]["steps"] == [[code, *STEPS[lang][code], "#pending"] for code in ("review", "decision")]
    assert out["es"]["lines"] == [es for _, es, _ in LINES] and out["en"]["lines"] == [en for _, _, en in LINES]


PLAN_WAITS = [
    # the areas of an office whose plan is in progress, each as (state, job_state); and the one state of the office
    ([("review", "decision")], "step"), ([("review", None)], "step"), ([("review", "decision"), ("done", None)], "step"),
    ([("review", "decision"), ("doing", "working")], "working"),        # another area is at work
    ([("ready", None)], "working"), ([("done", None)], "working"),      # nothing waits for the person: the plan goes on
]


@needs_node
def test_an_office_whose_plan_waits_for_the_person_does_not_say_that_it_works():
    """The plan stays in progress until its last task ends, also when its job waits and after a restart."""
    scenes = [{"orchestrator": {"enabled": True, "state": "doing"},
               "areas": [{"id": f"a{at}", "name": f"Area {at}", "state": state, **({"job_state": job} if job else {}), "members": []}
                         for at, (state, job) in enumerate(areas)]} for areas, _ in PLAN_WAITS]
    out = run_node(f"""
      const {{ setLanguage }} = await import({json.dumps(uri("i18n.js"))});
      await import({json.dumps(extension("offices", "i18n.js"))}); await import({json.dumps(extension("floor_plan", "i18n.js"))});
      const {{ officeStatus }} = await import({json.dumps(extension("offices", "model.js"))}), {{ describeScene }} = await import({json.dumps(extension("floor_plan", "model.js"))});
      setLanguage("es");
      console.log(JSON.stringify({json.dumps(scenes)}.map((scene) => [officeStatus({{ id: "o" }}, scene, null), describeScene(scene)])));
    """)
    assert [status["kind"] for status, _ in out] == [kind for _, kind in PLAN_WAITS]
    for (areas, kind), (status, lines) in zip(PLAN_WAITS, out):
        assert lines[0] == "La oficina: En curso."
        said = json.dumps([status["label"], lines], ensure_ascii=False)
        assert ("Trabajando" in said) is (kind == "working"), (areas, said)


@needs_node
def test_a_team_to_approve_never_hides_a_job_of_its_area():
    missing = [{"code": "team_not_approved", "fix": {"label": "x", "href": "#new/team/v1", "action": None}}]
    states = [("doing", "working"), ("review", None), ("review", "decision"), ("idle", None), ("done", None)]
    areas = [{"id": f"a{at}", "name": "Menu", "state": state, **({"job_state": job} if job else {}), "degraded": missing, "members": []}
             for at, (state, job) in enumerate(states)]
    out = run_node(f"""
      await import({json.dumps(extension("offices", "i18n.js"))});
      (await import({json.dumps(uri("i18n.js"))})).setLanguage("en");
      const {{ officeRows }} = await import({json.dumps(extension("offices", "model.js"))});
      console.log(JSON.stringify(officeRows({{ areas: {json.dumps(areas)} }}, null).slice(1).map((row) => row.label)));
    """)
    assert out == ["Working", "Waiting for your review", "Waiting for your decision", "Its team needs your approval", "Its team needs your approval"]


def row(code: str, state: str | None) -> dict:
    return {"type": "run", "reason": code, "reason_code": code, **({"job_state": state} if state else {})}


PENDING_WORDS = [
    # a row of «Pending»; its words, in Spanish and in English
    (row("review", "review"), "Espera tu revisión", "Waiting for your review"),
    (row("human_review", "review"), "Espera tu revisión", "Waiting for your review"),
    (row("approval_pending", "review"), "Espera tu revisión · Un paso espera tu aprobación.", "Waiting for your review · A step waits for your approval."),
    (row("execute_step", "decision"), "Espera tu decisión · Un paso espera que lo hagas.", "Waiting for your decision · A step waits for you to do it."),
    # it asks before the function runs, so there is no result to read
    (row("function_review", "decision"), "Espera tu decisión · Una función espera tu aprobación antes de ejecutarse.",
     "Waiting for your decision · A function waits for your approval before it runs."),
    (row("a_reason_of_tomorrow", "decision"), "Espera tu decisión", "Waiting for your decision"),
    # in the background nothing is asked
    (row("running", None), "Trabajando", "Working"),
    (row("queued", None), "En cola", "Queued"),
    # what is not a job keeps its own words
    ({"type": "team", "reason_code": "team_proposed", "job_state": "decision"}, "Revisa y aprueba este equipo propuesto", "Review and approve this proposed team"),
]


@needs_node
def test_the_words_of_a_job_in_pending():
    out = run_node(f"""
      const {{ reasonText }} = await import({json.dumps(uri("pending-model.js"))});
      const {{ setLanguage }} = await import({json.dumps(uri("i18n.js"))});
      const said = {{}};
      for (const lang of ["es", "en"]) {{
        setLanguage(lang);
        said[lang] = {json.dumps([case[0] for case in PENDING_WORDS])}.map((item) => [reasonText(item, true), reasonText(item)]);
      }}
      console.log(JSON.stringify(said));
    """)
    for at, (item, es, en) in enumerate(PENDING_WORDS):
        assert (out["es"][at], out["en"][at]) == ([es, es], [en, en]), item


def test_no_reason_to_wait_says_that_a_result_is_there_when_nothing_was_made():
    """`function_review` waits before the function runs (functions.py): its words cannot speak of a result."""
    for lang in LANGS:
        words = (JS.parent / "i18n" / lang / "pending.js").read_text(encoding="utf-8")
        [line] = [line for line in words.splitlines() if '"pending.reason.run.function_review"' in line]
        assert "result" not in line.split(":", 1)[1], line


# --- part B, the screens, with what the real server answers ---------------------------------------------------------------

OFFICE_SCREENS = f"""
  const {{ OfficesView }} = await import({json.dumps(extension("offices", "index.js"))});
  const {{ FloorPlanView }} = await import({json.dumps(extension("floor_plan", "index.js"))});
  const {{ PendingScreen }} = await import({json.dumps(uri("pending.js"))});
  // The plan measures its canvas; without a width it draws the wide one.
  globalThis.ResizeObserver = class {{ constructor(told) {{ this.told = told; }} observe() {{ if (W.canvas) this.told([{{ contentRect: {{ width: W.canvas }} }}]); }} disconnect() {{}} }};
  let now = W.views.working;
  W.routes["GET /gui/api/offices"] = () => reply({{ offices: [now.scene.office] }});
  W.routes["GET /gui/api/offices/pilot-office"] = () => reply({{ ...now.scene.office, areas: [] }});
  W.routes["GET /gui/api/offices/pilot-office/scene"] = () => reply(now.scene);
  W.routes["GET /gui/api/pending"] = () => reply(now.pending);
  W.routes["GET /gui/api/pending/background"] = () => reply(now.background);
  W.routes["GET /gui/api/inbox/policy"] = () => reply({{ enabled: false, reason: "" }});
  const flat = (node) => words(node).replace(/\\s+/g, " ").trim();
  const officesPage = async () => {{ const root = draw(html`<${{OfficesView}} token="fake" route=${{null}} />`);
    await waitUntil(() => allByClass(root, "offices-area").length > 0, 5000, "Offices"); await settled(); return root; }};
  const planPage = async () => {{ const root = draw(html`<${{FloorPlanView}} token="fake" route=${{{{ section: "floor_plan", id: "pilot-office" }}}} />`);
    await waitUntil(() => allByClass(root, "floor-plan-node").length > 0, 5000, "the floor plan"); await settled(); return root; }};
  const pendingPage = async () => {{ const root = draw(html`<${{PendingScreen}} views=${{[]}} route=${{{{ section: "pending", id: null }}}} token="fake" />`);
    await waitUntil(() => allByClass(root, "pending-item").length > 0, 5000, "Pending"); await settled(); return root; }};
  const officeSays = (root) => ({{ office: flat(byClass(root, "offices-office-state")), notice: flat(byClass(root, "offices-degraded")),
    area: flat(byClass(byClass(root, "offices-area-summary"), "offices-state")),
    members: allByClass(root, "offices-member").map((node) => [flat(byClass(node, "offices-state")), flat(byClass(node, "offices-meta"))]) }});
  const planSays = (root) => ({{ list: words(byClass(root, "sr-only")), zone: allByClass(root, "floor-plan-zone-level").map(flat).at(-1), title: flat(byClass(root, "floor-plan-zone-group").childNodes.find((node) => node.localName === "title")),
    nodes: allByClass(root, "floor-plan-node").filter((node) => !hasClass(node, "is-coordinator")).map((node) => ({{ drawn: flat(byClass(node, "floor-plan-node-state")), said: node.getAttribute("aria-label"),
      tone: ["wait", "busy", "ok", "idle", "bad"].find((tone) => hasClass(node, "is-" + tone)) }})) }});
  // Only the rows of this job: the team of the office waits for its approval too.
  const pendingSays = (root) => allByClass(root, "pending-item").filter((node) => words(node).includes({json.dumps(PLACE)})).map((node) => ({{
    kind: flat(byClass(node, "pending-type")), why: flat(byClass(node, "pending-reason")), back: hasClass(node, "pending-background-item"),
    button: flat(byClass(node, "pending-review")) }}));
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("lang", LANGS)
def test_the_office_its_plan_and_pending_say_the_state_of_the_job(world, lang, mode):  # noqa: F811
    seen = moments(world, office_views)
    out = screens(OFFICE_SCREENS + """
      const said = {};
      for (const [name, view] of Object.entries(W.views)) {
        now = view;
        const list = await officesPage(), plan = await planPage(), pending = await pendingPage();
        said[name] = { list: officeSays(list), plan: planSays(plan), pending: pendingSays(pending) };
        for (const [at, node] of allByClass(plan, "floor-plan-node").filter((item) => !hasClass(item, "is-coordinator")).entries()) {
          click(node); await pause();
          said[name].plan.nodes[at].chosen = flat(byClass(plan, "floor-plan-selected"));
          click(node); await pause();
        }
        [list, plan, pending].forEach(close);
      }
      console.log(JSON.stringify(said));
    """, lang=lang, mode=mode, views=seen)
    every, idle = WORDS[lang], {"en": "Not working now", "es": "Sin trabajo ahora"}[lang]
    people = [member["id"] for member in seen["working"]["scene"]["areas"][0]["members"]]
    for name, state in STATE_OF.items():
        said, marked = out[name], OFFICE_OF[name][3]
        plan = {who: node for who, node in zip(people, said["plan"]["nodes"])}
        rows = {who: text for who, text in zip(people, said["list"]["members"])}
        texts = [rows[who][0] for who in marked] + [plan[who][key] for who in marked for key in ("drawn", "said", "chosen")]
        texts += [said["plan"]["zone"], said["plan"]["title"], said["plan"]["list"]]
        if state != "done":                                                       # a team to approve hides only what has ended
            texts.append(said["list"]["area"])
            assert [text for text in texts if every[state] not in text] == [], (name, texts)
        asks = [other for other in ("review", "decision") if other != state]
        others = [every[other] for other in (*asks, *(() if state == "working" else ("working",)))]
        everything = json.dumps([said["list"], said["plan"], [row for row in said["pending"]]], ensure_ascii=False)
        assert [word for word in others if word in everything] == [], (name, everything)
        # nobody is marked but the ones the job is with: while an app writes, not the person who will review
        for who in set(people) - marked:
            assert rows[who][0] == idle and plan[who]["drawn"].startswith(idle) and plan[who]["tone"] == "idle", (name, who)
        assert [(row["back"], state == "working" or every[state] in row["why"]) for row in said["pending"]] == {
            "pending": [(False, True)], "background": [(True, True)], None: []}[OFFICE_OF[name][4]], (name, said["pending"])
        if mode == "simple":                    # with nothing to read yet, the button of the row does not speak of a review
            button = {"review": {"en": "Review", "es": "Revisar"}, "decision": {"en": "Open", "es": "Abrir"}}.get(state, {}).get(lang)
            assert [row["button"] for row in said["pending"] if not row["back"]] == ([button] if OFFICE_OF[name][4] == "pending" else []), name
    assert out["working"]["list"]["office"] == out["working"]["pending"][0]["kind"] == every["working"]
    assert set(OFFICE_OF["working"][3]) < set(people)


@needs_node
def test_the_open_office_plan_and_pending_follow_the_job_without_a_reload(world):  # noqa: F811
    seen = moments(world, office_views)
    out = screens(OFFICE_SCREENS + """
      const pages = { list: await officesPage(), plan: await planPage(), pending: await pendingPage() };
      const read = () => ({ list: officeSays(pages.list).area, plan: planSays(pages.plan).zone, pending: pendingSays(pages.pending)[0] });
      const paces = [...beats.values()].map((item) => item.ms).filter((ms) => ms <= 5000);
      const said = { paces, working: read() };
      now = W.views.review; calls.length = 0;
      [...beats.values()].filter((item) => item.ms <= 5000).forEach((item) => item.run()); await settled();
      said.review = read(); said.calls = [...new Set(calls)].sort();
      Object.values(pages).forEach(close);
      console.log(JSON.stringify(said));
    """, lang="en", views={name: seen[name] for name in ("working", "review")})
    assert len(out["paces"]) == 3                                                 # Offices, the plan and «Pending», each with its own
    assert (out["working"]["list"], out["working"]["plan"], out["working"]["pending"]["kind"]) == ("Working",) * 3
    assert out["working"]["pending"]["back"] and not out["review"]["pending"]["back"]
    assert (out["review"]["list"], out["review"]["plan"], out["review"]["pending"]["why"]) == ("Waiting for your review",) * 3
    assert not [path for path in out["calls"] if path.startswith("/gui/api/runs")]


@needs_node
@pytest.mark.parametrize("lang", LANGS)
def test_the_box_of_the_coordinator_says_whole_that_a_plan_waits(world, lang):  # noqa: F811
    views = {name: office_views(world, "") for name in ("working", "review")}
    for name, state, done in (("working", "doing", 1), ("review", "review", 0)):
        views[name]["scene"]["orchestrator"] = {"enabled": True, "name": "Coordinator", "state": state, "label": "x", "since": None,
                                              "plan": {"proposal_id": "p1", "status": "approved", "tasks": 3, "done": done, "href": "#new/plan/p1"}}
    out = screens(OFFICE_SCREENS + """
      const said = {};
      for (const [name, view] of Object.entries(W.views)) {
        now = view;
        const plan = await planPage();
        said[name] = flat(byClass(byClass(plan, "is-coordinator"), "floor-plan-node-state"));
        close(plan);
      }
      console.log(JSON.stringify(said));
    """, lang=lang, views=views)
    assert out["review"] == WORDS[lang]["review"]                           # its tasks are in the list that a screen reader reads
    assert out["working"].startswith({"en": "In progress · 1 of 3", "es": "En curso · 1 de 3"}[lang])


# --- the words fit (Edge) -------------------------------------------------------------------------------------------------

FIT = r"""(() => {
  document.querySelectorAll("details").forEach((node) => { node.open = true; });
  const box = (node) => node.getBoundingClientRect(), bad = [], count = {};
  for (const [row, word] of [[".side-item:has(.side-meta)", ".side-text"], [".ns-recent-card", ".ns-recent-status"], [".ns-phone-row", ".ns-phone-age"],
      [".run-list button", ".status-chip, .badge"], [".run-detail header", ".status-chip, .badge"]]) {
    for (const node of document.querySelectorAll(row)) {
      if (node.getClientRects().length === 0) continue;         // a phone draws only the newest card
      const state = node.querySelector(word), outer = box(node), inner = state && box(state);
      count[row] = (count[row] || 0) + 1;
      const inside = inner && inner.width > 0 && inner.left >= outer.left - .5 && inner.right <= outer.right + .5 && inner.bottom <= outer.bottom + .5;
      if (!inside || outer.right > innerWidth + .5 || (!row.includes("header") && outer.height < 44)) bad.push([row, node.textContent, outer.width, outer.height]);
      if (!row.startsWith(".side") && state && state.scrollWidth > state.clientWidth + 1) bad.push([row, "cut", state.textContent]);
    }
  }
  return { bad, count, over: document.documentElement.scrollWidth - innerWidth };
})()"""


@needs_node
@needs_edge
def test_the_words_and_the_names_fit_at_390_and_1280_px_in_edge(world, tmp_path):  # noqa: F811
    shots, pages, seen = os.environ.get("MAF_EDGE_SHOTS", ""), {}, moments(world)
    runs, views = ([{**seen[name][side], "id": f"r{at}", "display_name": "Panadería Luz de la Esquina · Redacción de textos"}
                    for at, name in enumerate(("not_started", "review", "working"))] for side in (0, 1))
    for lang in LANGS:
        for mode in ("simple", "advanced"):
            out = screens(SERIALIZE + f"""
              const bar = await sidebar({json.dumps(mode)}), home = await recents(), list = await runsPage("r0");
              const wide = [bar, home, list].map((root) => root.childNodes.map(toHtml).join(""));
              [bar, home, list].forEach(close);
              window.matchMedia = () => ({{ matches: true, addEventListener() {{}}, removeEventListener() {{}} }});
              const phone = draw(html`<${{NewSession}} token="fake" mock=${{true}} />`);
              await waitUntil(() => allByClass(phone, {json.dumps(mode)} === "simple" ? "ns-phone-row" : "ns-recent-card").length === 3, 5000, "the page of a phone");
              const narrow = phone.childNodes.map(toHtml).join("");
              close(phone);
              console.log(JSON.stringify({{ wide, narrow }}));
            """, lang=lang, mode=mode, runs=runs, views={view["id"]: view for view in views})
            for width in (390, 1280):
                parts = [f'<div class="app" data-drawer="open">{out["wide"][0]}</div>', out["narrow"] if width == 390 else out["wide"][1], out["wide"][2]]
                for part, markup in zip(("sidebar", "home", "runs"), parts):
                    pages[f"{lang}-{mode}-{width}-{part}"] = markup if part == "sidebar" else f'<main class="content">{markup}</main>'
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    cases = _run_edge(f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const [name, markup] of Object.entries(pages)) {{
        const width = Number(name.split("-")[2]);
        await resize(width, width < 600 ? 844 : 900);
        await load(markup, ".app, .content");
        cases.push({{ name, ...(await evaluate({json.dumps(FIT)})),
          shot: {json.dumps(bool(shots))} ? (await send("Page.captureScreenshot", {{ format: "png" }})).data : "" }});
      }}
    """, tmp_path)
    for case in cases if shots else []:
        (Path(shots) / f"{case['name']}.png").write_bytes(base64.b64decode(case["shot"]))
    assert len(cases) == len(pages) == 24
    for case in cases:
        assert case["bad"] == [] and case["over"] <= 0, {name: value for name, value in case.items() if name != "shot"}
        least = {"sidebar": 3, "home": 1, "runs": 4}[case["name"].split("-")[-1]]     # how many cards are drawn depends on the width
        assert sum(case["count"].values()) >= least, (case["name"], case["count"])


OFFICE_FIT = r"""(() => {
  document.querySelectorAll("details").forEach((node) => { node.open = true; });
  const box = (node) => node.getBoundingClientRect(), bad = [], count = {};
  for (const [row, word] of [[".offices-area-summary", ".offices-state"], [".offices-member", ".offices-state"], [".offices-step", "p"],
      [".pending-item:has(.pending-reason)", ".pending-reason"], [".pending-background-item", ".pending-type"],
      [".floor-plan-node", ".floor-plan-node-state"], [".floor-plan-zone-group", ".floor-plan-zone-level:last-of-type"]]) {
    for (const node of document.querySelectorAll(row)) {
      const text = node.querySelector(word), frame = node.querySelector(":scope > rect") || node, outer = box(frame), inner = box(text);
      count[row] = (count[row] || 0) + 1;
      const inside = inner.width > 0 && inner.left >= outer.left - .5 && inner.right <= outer.right + .5 && inner.top >= outer.top - .5 && inner.bottom <= outer.bottom + .5;
      const cut = text.scrollWidth > text.clientWidth + 1 && getComputedStyle(text).display !== "inline" && !frame.ownerSVGElement;
      if (!inside || cut || outer.left < -.5 || outer.right > innerWidth + .5) bad.push([row, text.textContent, inner.left, inner.right, outer.left, outer.right]);
    }
  }
  return { bad, count, over: document.documentElement.scrollWidth - innerWidth, drawn: [...document.querySelectorAll(".floor-plan-node-state")].map((node) => node.textContent) };
})()"""


@needs_node
@needs_edge
def test_the_words_of_the_office_its_plan_and_pending_fit_at_390_and_1280_px_in_edge(world, tmp_path):  # noqa: F811
    shots, pages, seen = os.environ.get("MAF_EDGE_SHOTS", ""), {}, moments(world, office_views)
    style = "".join((STATIC_DIR / "extensions" / name / "style.css").read_text(encoding="utf-8") for name in ("offices", "floor_plan"))
    for lang in LANGS:
        for mode in ("simple", "advanced"):
            for width in (390, 1280):
                out = screens(SERIALIZE + OFFICE_SCREENS + """
                  const said = {};
                  for (const [name, view] of Object.entries(W.views)) {
                    now = view;
                    const parts = { offices: await officesPage(), plan: await planPage(), pending: await pendingPage() };
                    said[name] = Object.fromEntries(Object.entries(parts).map(([part, root]) => [part, root.childNodes.map(toHtml).join("")]));
                    Object.values(parts).forEach(close);
                  }
                  console.log(JSON.stringify(said));
                """, lang=lang, mode=mode, canvas=width - 40 if width == 390 else 900,
                              views={name: seen[name] for name in ("not_started", "working", "review")})
                for name, parts in out.items():
                    for part, markup in parts.items():
                        pages[f"{lang}-{mode}-{width}-{part}-{name}"] = f'<style>{style}</style><main class="content">{markup}</main>'
    stored = tmp_path / "pages.json"
    stored.write_text(json.dumps(pages), encoding="utf-8")
    cases = _run_edge(f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(stored))}, "utf8"));
      for (const [name, markup] of Object.entries(pages)) {{
        const width = Number(name.split("-")[2]);
        await resize(width, width < 600 ? 844 : 900);
        await load(markup, ".content");
        cases.push({{ name, ...(await evaluate({json.dumps(OFFICE_FIT)})),
          shot: {json.dumps(bool(shots))} ? (await send("Page.captureScreenshot", {{ format: "png" }})).data : "" }});
      }}
    """, tmp_path)
    for case in cases if shots else []:
        (Path(shots) / f"{case['name']}.png").write_bytes(base64.b64decode(case["shot"]))
    assert len(cases) == len(pages) == 72
    for case in cases:
        assert case["bad"] == [] and case["over"] <= 0, {name: value for name, value in case.items() if name != "shot"}
        lang, mode, _, part, name = case["name"].split("-")
        assert sum(case["count"].values()) >= {"offices": 3, "plan": 3, "pending": 1}[part], (case["name"], case["count"])
        if part == "plan" and mode == "simple":                               # advanced mode adds the id, and that is what is cut
            assert WORDS[lang][STATE_OF[name]] in case["drawn"], (case["name"], case["drawn"])

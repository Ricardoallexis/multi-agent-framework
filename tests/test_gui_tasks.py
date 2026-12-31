# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T32: the «Tasks» view (``#tasks``) over the routes of ORQ-T68, and its link from the chosen folder of «New session».

The view lists the task groups (of a folder, of a project or all of them, a group with no project included), the tasks of
each group in plain words, the result and short report of a task, its reviews, and «Approve» / «Ask for changes». The
person presses both; «Approve» asks once more before it sends anything. Four things are checked:

* the folder is one self-contained extension that discovery finds and that follows the rules of every extension (code,
  stylesheet, help, English base and Spanish with the same keys);
* the model in Node: the route, the request paths, the review body, the words of states and reviews and the errors;
* the screen in Node over the real answers of ``/gui/api`` (made here by the real services, never typed by hand): the
  folder filter, simple mode without internal ids, the confirmation, ``expected_revision``, a ``409`` that keeps the
  observations, and advanced mode with its technical details. The bodies the page sends are the ones the real API took;
* the «View folder tasks» link of «New session» (``#tasks/<folder id>``), only when the view is there.

No real dialog, browser or screenshot: the orchestrator takes those.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.extensions import discover_extensions
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from test_gui_extensions import check_extension_code, check_extension_styles
from test_gui_help import NODE, check_extensions, extension_help, spanish_help

JS = STATIC_DIR / "js"
TASKS = STATIC_DIR / "extensions" / "tasks"
FILES = ("help.js", "i18n.js", "index.js", "model.js", "style.css")
FOLDER_ID = "fld-0123456789ab"
CAUSE = "Make the title shorter."
TOPICS = {"tasks.view", "tasks.filter", "tasks.refresh", "tasks.groups", "tasks.detail", "tasks.result", "tasks.history",
          "tasks.approve", "tasks.request_changes", "tasks.feedback"}
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def url(path: Path) -> str:
    return json.dumps(path.as_uri())


def run_node(script: str, timeout: int = 90) -> dict:
    # The script goes on stdin: with the real answers in it, it is longer than a Windows command line may be.
    result = subprocess.run([NODE, "--input-type=module"], input=script, capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=timeout)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- 1. one self-contained folder, found by discovery and held to the rules of every extension ------------------------

def test_the_view_is_one_extension_folder_that_discovery_finds_without_a_shared_file():
    assert sorted(path.name for path in TASKS.iterdir()) == sorted(FILES)
    (entry,) = [item for item in discover_extensions(STATIC_DIR) if item["id"] == "tasks"]
    assert entry == {"id": "tasks", "script": "/gui/static/extensions/tasks/index.js",
                     "style": "/gui/static/extensions/tasks/style.css"}
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "extensions/tasks" not in main and '"tasks"' not in main       # main.js is not edited: discovery loads it
    index = (TASKS / "index.js").read_text(encoding="utf-8")
    call = re.search(r"registerView\(\{(.*?)\}\);", index, re.S)[1]
    for field in ('id: "tasks"', 'owner: "tasks"', 'mode: "simple"', 'topic: "tasks.view"', 'label: () => t("ext.tasks.title")'):
        assert field in call, field


def test_code_style_and_help_follow_the_rules_of_every_extension():
    check_extension_code(STATIC_DIR)
    check_extension_styles(STATIC_DIR)
    seen = check_extensions(STATIC_DIR)
    assert seen["extensions"] >= 1
    assert {key for key in extension_help(STATIC_DIR) if key.startswith("tasks.")} == TOPICS
    code = "".join((TASKS / name).read_text(encoding="utf-8") for name in FILES if name.endswith(".js"))
    for banned in ("innerHTML", "dangerouslySetInnerHTML", "style=", "eval(", "new Function"):
        assert banned not in code, banned
    sheet = re.sub(r"/\*.*?\*/", "", (TASKS / "style.css").read_text(encoding="utf-8"), flags=re.S)
    assert "text-decoration: none" not in sheet and not re.search(r"font-weight\s*:\s*(?:bold|[6-9]00)", sheet)
    assert "var(--target)" in sheet and "min-width: 0" in sheet and "overflow-wrap: anywhere" in sheet
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(", sheet)          # neutral: the colours of app.css
    # the only width cuts are the two of app.css
    assert set(re.findall(r"@media\s*(\([^)]*\))", sheet)) <= {"(max-width: 899.98px)", "(max-width: 599.98px)"}


@needs_node
def test_english_and_spanish_have_the_same_words_and_the_help_is_translated():
    out = run_node(f"""
      const dict = (await import({url(TASKS / "i18n.js")})).default;
      const help = (await import({url(TASKS / "help.js")})).HELP;
      console.log(JSON.stringify({{ en: dict.en, es: dict.es, help }}));
    """)
    english = set(out["en"])
    spanish = {key for key in out["es"] if not key.startswith("help.")}
    assert english == spanish and all(key.startswith("ext.tasks.") for key in english)
    for key in english:      # the same placeholders in both languages
        assert sorted(re.findall(r"\{(\w+)\}", out["en"][key])) == sorted(re.findall(r"\{(\w+)\}", out["es"][key])), key
        assert out["en"][key].strip() and out["es"][key].strip(), key
    assert {key.removeprefix("help.") for key in out["es"] if key.startswith("help.")} == TOPICS == set(out["help"])
    translated = spanish_help()
    for topic in TOPICS:
        assert len(translated[topic]["more"]) == len(out["help"][topic]["more"]), topic
        assert translated[topic]["title"] != out["help"][topic]["title"], topic
    for key in ("ext.tasks.label.review", "ext.tasks.label.changes", "ext.tasks.label.done", "ext.tasks.label.verify"):
        assert key in english, key


# --- 2. the model ------------------------------------------------------------------------------------------------------

@needs_node
def test_the_model_reads_the_route_and_builds_the_paths_and_the_review_body():
    out = run_node(f"""
      const {{ setLanguage }} = await import({url(JS / "i18n.js")});
      await import({url(TASKS / "i18n.js")});
      const m = await import({url(TASKS / "model.js")});
      setLanguage("en");
      const routes = [null, "", "{FOLDER_ID}", "project:mkt", "project:", "x".repeat(129)].map(m.routeFilter);
      const paths = routes.slice(0, 4).map(m.groupsPath);
      console.log(JSON.stringify({{
        routes, paths,
        hrefs: routes.slice(0, 4).map(m.filterHref),
        tasks: m.tasksPath("CLI 1/2"), task: m.taskPath("CLI-1/x"), review: m.reviewPath("CLI-1"),
        accept: m.reviewBody({{ revision: 3 }}, "accept", "ignored"),
        changes: m.reviewBody({{ revision: 4 }}, "request_changes", "  {CAUSE}  "),
        problems: ["", "   ", "ok", "x".repeat(500), "x".repeat(501), " ".repeat(10) + "x".repeat(500)].map(m.causeProblem),
        reviewable: [
          {{ state: "submitted", label: {{ key: "review" }} }}, {{ state: "submitted", label: {{ key: "doing" }} }},
          {{ state: "accepted", label: {{ key: "done" }} }}, null,
        ].map(m.canReview),
        empty: routes.slice(2).map(m.emptyText),
      }}));
    """)
    assert out["routes"] == [{"kind": "all", "id": ""}, {"kind": "all", "id": ""}, {"kind": "folder", "id": FOLDER_ID},
                             {"kind": "project", "id": "mkt"}, {"kind": "invalid", "id": "project:"},
                             {"kind": "invalid", "id": "x" * 129}]
    assert out["paths"] == ["/gui/api/task-groups", "/gui/api/task-groups",
                            f"/gui/api/task-groups?folder_id={FOLDER_ID}", "/gui/api/task-groups?project_id=mkt"]
    assert out["hrefs"] == ["#tasks", "#tasks", f"#tasks/{FOLDER_ID}", "#tasks/project%3Amkt"]
    assert out["tasks"] == "/gui/api/tasks?group_id=CLI+1%2F2"
    assert out["task"] == "/gui/api/tasks/CLI-1%2Fx" and out["review"] == "/gui/api/tasks/CLI-1/review"
    assert out["accept"] == {"action": "accept", "expected_revision": 3}
    assert out["changes"] == {"action": "request_changes", "expected_revision": 4, "cause": CAUSE}
    assert out["problems"] == ["empty", "empty", "", "", "long", ""]
    assert out["reviewable"] == [True, False, False, False]
    assert out["empty"] == ["No task groups were launched in this folder yet.", "This project has no task groups yet.",
                            "No groups are listed for this address.", "No groups are listed for this address."]


@needs_node
def test_the_model_says_states_reviews_and_errors_in_plain_words():
    out = run_node(f"""
      const {{ setLanguage }} = await import({url(JS / "i18n.js")});
      const {{ ApiError }} = await import({url(JS / "api.js")});
      await import({url(TASKS / "i18n.js")});
      const m = await import({url(TASKS / "model.js")});
      const reviews = [
        {{ seq: 1, type: "review.rejected", actor: "user:operator", cause: "", attempt: 1, comment: "", created_at: "2026-12-07T10:00:00Z" }},
        {{ seq: 2, type: "task.changes_requested", actor: "user:operator", cause: "{CAUSE}", created_at: "2026-12-07T10:00:00Z" }},
        {{ seq: 3, type: "review.approved", actor: "user:someone", cause: "", attempt: 2, comment: "Fine.", created_at: null }},
        {{ seq: 4, type: "task.accepted", actor: "agent:gate", cause: "", created_at: null }},
      ];
      const errors = [
        new ApiError({{ status: 409, code: "invalid_state", message: "Stale task revision", details: {{ expected_revision: 3, revision: 4 }} }}),
        new ApiError({{ status: 409, code: "invalid_state", message: "Cannot accept", details: {{ status: "accepted", allowed: ["submitted"] }} }}),
        new ApiError({{ status: 404, code: "not_found", message: "Task not found" }}),
        new ApiError({{ status: 422, code: "invalid_request", message: "Server words" }}),
        new ApiError({{ status: 500, code: "http_500", message: "" }}),
      ];
      const out = {{}};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        out[lang] = {{
          labels: [{{ key: "review", text: "Espera tu revisión", tone: "attention" }}, {{ key: "odd", text: "Rara", tone: "neutral" }}, null]
            .map(m.labelWords),
          chip: m.chipOf({{ key: "doing", text: "En curso", tone: "active", detail: "en pausa" }}, "paused"),
          counts: [{{ ready: 1, blocked: 1 }}, {{ accepted: 1 }}, {{}}].map(m.countText),
          simple: m.historyLines(reviews, true), advanced: m.historyLines(reviews, false),
          errors: errors.map((error) => m.failureText(error, "ext.tasks.error.save")),
        }};
      }}
      console.log(JSON.stringify(out));
    """)
    en, es = out["en"], out["es"]
    assert en["labels"] == ["Waiting for your review", "Rara", "No state yet"]
    assert es["labels"] == ["Espera tu revisión", "Rara", "Sin estado todavía"]
    assert en["chip"] == {"status": "doing", "labels": {"doing": {"text": "In progress", "tone": "active"}}, "detail": "paused"}
    assert es["chip"]["detail"] == "en pausa" and es["chip"]["labels"]["doing"]["text"] == "En curso"
    assert en["counts"] == ["2 tasks", "1 task", "No tasks"]
    assert es["counts"] == ["2 tareas", "1 tarea", "Sin tareas"]
    assert [line["text"] for line in en["simple"]] == [
        "Changes asked on attempt 1 by you.", "Task sent back for changes by you.",
        "Attempt 2 approved by a person.", "Task accepted by an agent."]
    assert [line["note"] for line in en["simple"]] == ["", "Observations: " + CAUSE, "Observations: Fine.", ""]
    assert [line["text"] for line in es["simple"]] == [
        "Cambios pedidos en el intento 1 por ti.", "Tarea devuelta para cambios por ti.",
        "Intento 2 aprobado por una persona.", "Tarea aceptada por un agente."]
    assert [line["text"] for line in en["advanced"]][0] == "Changes asked on attempt 1 by user:operator."
    assert en["simple"][0]["when"] and en["simple"][2]["when"] == ""
    assert en["errors"] == [
        "The task changed since you opened it. It was read again: check it before you decide.",
        "This decision cannot be taken now. The task was read again.",
        "This task no longer exists.", "Server words", "Your decision could not be saved. Try again."]
    assert es["errors"][0] == "La tarea cambió desde que la abriste. Se volvió a leer: revísala antes de decidir."


# --- 3. the screen over the real answers of /gui/api -------------------------------------------------------------------

def folder_answer() -> dict:
    return {"folders": [{"id": FOLDER_ID, "name": "site-web", "path": "D:\\Projects\\Example\\site-web", "permission": "read",
                         "office_id": None, "area_id": None, "project_name": None, "mode": "single",
                         "created_at": "2026-12-07T10:00:00Z", "last_opened_at": "2026-12-07T10:00:00Z", "available": True,
                         "unavailable_reason": None, "warnings": []}]}


@pytest.fixture
def real(tmp_path: Path):
    """A GUI over the real services: a group made from the executor view (no project), CLI-1 launched in a folder."""
    settings = Settings(
        _env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True, gemini_api_key="",
        openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token",
    )
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    tasks = services.tasks
    tasks.create_group("CLI", "Launched from the executor view", actor="user", authorized=True)
    tasks.create_task("CLI", "CLI-1", "Change the page", actor="user", objective="Change the landing page.")
    tasks.create_task("CLI", "CLI-2", "Review the page", actor="user",
                      depends_on=[{"task_id": "CLI-1", "requires": "submitted"}])
    tasks._edit_continuity("CLI-1", {"folder_id": FOLDER_ID}, actor="user")
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield SimpleNamespace(client=client, services=services, headers={"Authorization": f"Bearer {token}"})
    services.runs.close()


def deliver(real, task_id: str, summary: str) -> None:
    tasks = real.services.tasks
    tasks.transition(task_id, "claim", actor="agent:a")
    tasks.transition(task_id, "start", actor="agent:a")
    real.services.envelopes.submit_result(task_id, {"summary": summary}, actor="agent:a")


GETS = ("/gui/api/task-groups", f"/gui/api/task-groups?folder_id={FOLDER_ID}", "/gui/api/tasks?group_id=CLI",
        "/gui/api/tasks/CLI-1", "/gui/api/tasks/CLI-2")


def snapshot(real) -> dict:
    answers = {}
    for path in GETS:
        response = real.client.get(path, headers=real.headers)
        assert response.status_code == 200, (path, response.text)
        answers[path] = {"status": 200, "body": response.json()}
    answers["/gui/api/project-folders"] = {"status": 200, "body": folder_answer()}
    return answers


def post(real, task_id: str, body: dict, status: int) -> dict:
    response = real.client.post(f"/gui/api/tasks/{task_id}/review", json=body, headers=real.headers)
    assert response.status_code == status, response.text
    return {"status": status, "body": response.json()}


def real_story(real) -> tuple[dict, dict]:
    """The answers of the real API at each step of the story the screen goes through, and the bodies it accepted."""
    deliver(real, "CLI-1", "Changed the page.")
    deliver(real, "CLI-2", "The title is too long.")
    stages, posts, bodies = {}, {}, {}
    stages["start"] = snapshot(real)
    first = stages["start"]["/gui/api/tasks/CLI-1"]["body"]
    bodies["accept"] = {"action": "accept", "expected_revision": first["revision"]}
    posts["start /gui/api/tasks/CLI-1/review"] = {**post(real, "CLI-1", bodies["accept"], 200), "next": "accepted"}
    stages["accepted"] = snapshot(real)
    # Someone else touches CLI-2 while the page shows it: the page's revision is stale and the API answers 409.
    second = stages["accepted"]["/gui/api/tasks/CLI-2"]["body"]
    real.services.tasks._edit_continuity("CLI-2", {"folder_id": FOLDER_ID}, actor="user")
    bodies["stale"] = {"action": "request_changes", "expected_revision": second["revision"], "cause": CAUSE}
    posts["accepted /gui/api/tasks/CLI-2/review"] = {**post(real, "CLI-2", bodies["stale"], 409), "next": "stale"}
    stages["stale"] = snapshot(real)
    fresh = stages["stale"]["/gui/api/tasks/CLI-2"]["body"]
    assert fresh["revision"] > second["revision"] and fresh["state"] == "submitted"
    bodies["changes"] = {"action": "request_changes", "expected_revision": fresh["revision"], "cause": CAUSE}
    posts["stale /gui/api/tasks/CLI-2/review"] = {**post(real, "CLI-2", bodies["changes"], 200), "next": "changed"}
    stages["changed"] = snapshot(real)
    assert stages["changed"]["/gui/api/tasks/CLI-1"]["body"]["state"] == "accepted"
    assert stages["changed"]["/gui/api/tasks/CLI-2"]["body"]["state"] == "needs_changes"
    return {"stages": stages, "posts": posts}, bodies


SCENE = r"""
  const { setCurrentMode } = await import(__GUI_MODE__);
  const { setLanguage } = await import(__I18N__);
  const { render, html } = await import(__PREACT__);
  const { TasksView } = await import(__INDEX__);
  const data = __DATA__;
  let stage = "start";
  const calls = [];
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : undefined;
    calls.push({ method, path, body, stage });
    if (method === "POST") {
      const answer = data.posts[stage + " " + path];
      if (!answer) throw new Error("Unexpected POST at " + stage + ": " + path);
      stage = answer.next;
      return reply(answer.status, answer.body);
    }
    const answer = data.stages[stage][path];
    if (!answer) throw new Error("Unexpected GET at " + stage + ": " + path);
    return reply(answer.status, answer.body);
  };
  const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
  const allByClass = (root, name) => allElements(root).filter((node) => hasClass(node, name));
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const row = (root, title) => allByClass(root, "tasks-task").find((node) => node.textContent.includes(title));
  const text = (node) => (node ? node.textContent.replace(/\s+/g, " ").trim() : null);
  const posts = () => calls.filter((call) => call.method === "POST");
  // every word a person can read or hear: text, titles and labels (not ids, hrefs or data attributes)
  const readable = (root) => [text(root), ...allElements(root).flatMap((node) => ["title", "aria-label", "placeholder"]
    .map((name) => node.getAttribute?.(name)).filter(Boolean))].join(" | ");
  const mount = async (lang, mode, id) => {
    setLanguage(lang);
    setCurrentMode(mode);
    location._hash = id ? "#tasks/" + encodeURIComponent(id) : "#tasks";
    const root = document.createElement("div");
    render(html`<${TasksView} token="fake" route=${{ section: "tasks", id }} />`, root);
    await waitUntil(() => allByClass(root, "tasks-task").length === 2, 5000, "the two tasks of the group");
    return root;
  };
"""


def run_scene(data: dict, scene: str) -> dict:
    from tests.test_gui9_launch import DOM_PRELUDE

    script = (DOM_PRELUDE + SCENE + scene) \
        .replace("__GUI_MODE__", url(JS / "gui-mode.js")).replace("__I18N__", url(JS / "i18n.js")) \
        .replace("__PREACT__", url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")) \
        .replace("__INDEX__", url(TASKS / "index.js")).replace("__DATA__", json.dumps(data))
    return run_node(script, timeout=120)


@needs_node
def test_a_folder_shows_its_groups_in_plain_words_and_the_person_approves_and_asks_for_changes(real):
    data, bodies = real_story(real)
    out = run_scene(data, r"""
      const root = await mount("en", "simple", "__FOLDER__");
      const heading = allElements(root).find((node) => node.id === "tasks-detail-title");
      let focused = 0;
      const start = {
        scope: text(byClass(root, "tasks-scope-text")), all: byClass(root, "tasks-all")?.getAttribute("href"),
        groups: allByClass(root, "tasks-group-title").map(text), project: Boolean(byClass(root, "tasks-project-link")),
        rows: allByClass(root, "tasks-task").map(text), readable: readable(root), heading: Boolean(heading),
        hrefs: allElements(root).filter((node) => node.localName === "a").map((node) => node.getAttribute("href")),
        tech: Boolean(byClass(root, "tasks-tech")), gets: calls.map((call) => call.method + " " + call.path),
      };
      // Open «Change the page»: its result, its reviews and the two buttons; the detail takes the focus.
      click(row(root, "Change the page"));
      await waitUntil(() => Boolean(byClass(root, "tasks-approve")), 5000, "review buttons");
      const title = allElements(root).find((node) => node.id === "tasks-detail-title");
      const opened = { summary: text(byClass(root, "tasks-summary")), history: text(byClass(root, "tasks-history-empty")),
        readable: readable(root), current: row(root, "Change the page").getAttribute("aria-current"),
        tabindex: title.getAttribute("tabindex") };
      // «Approve» only opens the question; nothing is sent until «Yes, approve».
      click(byClass(root, "tasks-approve"));
      await waitUntil(() => Boolean(byClass(root, "tasks-confirm")), 5000, "the confirmation");
      const asked = { text: text(byClass(root, "tasks-confirm")), posts: posts().length,
        expanded: byClass(root, "tasks-approve").getAttribute("aria-expanded") };
      click(byClass(root, "tasks-confirm-no"));
      await waitUntil(() => !byClass(root, "tasks-confirm"), 5000, "the confirmation closed");
      const cancelled = posts().length;
      click(byClass(root, "tasks-approve"));
      await waitUntil(() => Boolean(byClass(root, "tasks-confirm-yes")), 5000, "the confirmation again");
      click(byClass(root, "tasks-confirm-yes"));
      await waitUntil(() => /Approved/.test(text(byClass(root, "tasks-status")) || ""), 5000, "approved notice");
      await waitUntil(() => /Done/.test(text(row(root, "Change the page"))), 5000, "row is done");
      const approved = { notice: text(byClass(root, "tasks-status")), row: text(row(root, "Change the page")),
        buttons: Boolean(byClass(root, "tasks-approve")), history: allByClass(root, "tasks-history-line").map(text) };
      // «Review the page»: ask for changes; someone else changed it meanwhile, so the API answers 409.
      click(row(root, "Review the page"));
      await waitUntil(() => text(byClass(root, "tasks-summary")) === "The title is too long."
        && Boolean(byClass(root, "tasks-ask-changes")), 5000, "second task");
      click(byClass(root, "tasks-ask-changes"));
      await waitUntil(() => allElements(root).some((node) => node.id === "tasks-feedback-text"), 5000, "the box");
      const box = () => allElements(root).find((node) => node.id === "tasks-feedback-text");
      const sendDisabledEmpty = byClass(root, "tasks-feedback-send").disabled;
      box().value = "__CAUSE__";
      box().emit("input", { target: box(), currentTarget: box() });
      await waitUntil(() => byClass(root, "tasks-feedback-send").disabled === false, 5000, "send enabled");
      click(byClass(root, "tasks-feedback-send"));
      await waitUntil(() => Boolean(byClass(root, "tasks-error")), 5000, "the conflict");
      await waitUntil(() => stage === "stale" && byClass(root, "tasks-feedback-send")?.disabled === false, 5000, "read again");
      const conflict = { alert: text(byClass(root, "tasks-error")), role: byClass(root, "tasks-error").getAttribute("role"),
        kept: box()?.value, reread: calls.filter((call) => call.stage === "stale" && call.method === "GET").map((call) => call.path) };
      click(byClass(root, "tasks-feedback-send"));
      await waitUntil(() => /Changes requested/.test(text(byClass(root, "tasks-status")) || ""), 5000, "changes notice");
      await waitUntil(() => /Changes requested/.test(text(row(root, "Review the page"))), 5000, "row has changes");
      const changed = { notice: text(byClass(root, "tasks-status")), error: Boolean(byClass(root, "tasks-error")),
        box: Boolean(box()), history: allByClass(root, "tasks-history-line").map(text),
        notes: allByClass(root, "tasks-history-note").map(text), readable: readable(root) };
      render(null, root);
      console.log(JSON.stringify({ start, opened, asked, cancelled, approved, conflict, changed,
        posts: posts().map((call) => [call.path, call.body]) }));
    """.replace("__FOLDER__", FOLDER_ID).replace("__CAUSE__", CAUSE))
    start, opened = out["start"], out["opened"]
    # The folder filter: the folder's name, a way back to every group, and the group with no project.
    assert start["scope"] == "Task groups of the folder “site-web”."
    assert start["all"] == "#tasks" and start["project"] is False
    assert start["groups"] == ["Launched from the executor view"]
    assert set(start["gets"]) == {f"GET /gui/api/task-groups?folder_id={FOLDER_ID}", "GET /gui/api/project-folders",
                                  "GET /gui/api/tasks?group_id=CLI"}           # reading changes nothing: GETs only
    assert "Change the page" in start["rows"][0] and "Waiting for your review" in start["rows"][0]
    assert "Review the page" in start["rows"][1] and "Waiting for your review" in start["rows"][1]
    assert all(href.startswith("#tasks") for href in start["hrefs"])            # simple mode never leads to an advanced view
    # Simple mode: plain words, no internal id of task, group, folder, state or actor.
    leak = re.compile(r"CLI-\d|\bCLI\b|fld-|submitted|needs_changes|in_progress|user:operator|agent:a|result://")
    for readable in (start["readable"], opened["readable"], out["changed"]["readable"]):
        assert not leak.search(readable), leak.search(readable)
    assert start["tech"] is False
    assert opened["summary"] == "Changed the page." and opened["history"] == "No reviews yet."
    assert opened["current"] == "true" and opened["tabindex"] == "-1"
    # «Approve» asks first; «Cancel» sends nothing; «Yes, approve» sends the revision the page showed.
    assert out["asked"]["posts"] == 0 and out["cancelled"] == 0 and out["asked"]["expanded"] == "true"
    assert out["asked"]["text"].startswith("Approve “Change the page”?")
    assert out["approved"]["notice"].startswith("Approved.") and "Done" in out["approved"]["row"]
    assert out["approved"]["buttons"] is False
    assert out["approved"]["history"] == ["Attempt 1 approved by you.", "Task accepted by you."]
    # The 409: a clear notice, the task read again, the observations kept; the second send carries the new revision.
    conflict = out["conflict"]
    assert conflict["role"] == "alert" and conflict["alert"].startswith("The task changed since you opened it.")
    assert conflict["kept"] == CAUSE and "/gui/api/tasks/CLI-2" in conflict["reread"]
    changed = out["changed"]
    assert changed["notice"].startswith("Changes requested.") and changed["error"] is False and changed["box"] is False
    assert changed["history"] == ["Changes asked on attempt 1 by you.", "Task sent back for changes by you."]
    assert "Observations: " + CAUSE in changed["notes"]
    # Every body the page sent is one the real API answered (200, 409, 200): the whole HTTP cycle of tasks_api.py.
    assert out["posts"] == [["/gui/api/tasks/CLI-1/review", bodies["accept"]],
                            ["/gui/api/tasks/CLI-2/review", bodies["stale"]],
                            ["/gui/api/tasks/CLI-2/review", bodies["changes"]]]


@needs_node
def test_every_group_in_spanish_and_advanced_mode_shows_the_technical_details(real):
    data, _ = real_story(real)
    out = run_scene(data, r"""
      const out = {};
      for (const [lang, mode] of [["es", "simple"], ["en", "advanced"]]) {
        const root = await mount(lang, mode, null);
        click(row(root, "Change the page"));
        await waitUntil(() => Boolean(byClass(root, "tasks-approve")), 5000, "review buttons");
        out[lang + "_" + mode] = { scope: text(byClass(root, "tasks-scope-text")), all: Boolean(byClass(root, "tasks-all")),
          rows: allByClass(root, "tasks-task").map(text), approve: text(byClass(root, "tasks-approve")),
          ask: text(byClass(root, "tasks-ask-changes")), tech: allByClass(root, "tasks-tech").map(text),
          readable: readable(root), refresh: text(byClass(root, "tasks-refresh")),
          toggle: byClass(root, "tasks-group-toggle").getAttribute("aria-expanded"),
          described: allElements(root).filter((node) => ["button", "a", "textarea"].includes(node.localName)
            && !hasClass(node, "help-toggle")).every((node) => node.getAttribute("aria-describedby")) };
        // the group closes and opens again from its own button
        click(byClass(root, "tasks-group-toggle"));
        await waitUntil(() => allByClass(root, "tasks-task").length === 0, 5000, "group closed");
        click(byClass(root, "tasks-group-toggle"));
        await waitUntil(() => allByClass(root, "tasks-task").length === 2, 5000, "group open again");
        render(null, root);
      }
      console.log(JSON.stringify(out));
    """)
    es, advanced = out["es_simple"], out["en_advanced"]
    assert es["scope"] == "Todos los grupos de tareas, el más reciente primero." and es["all"] is False
    assert "Espera tu revisión" in es["rows"][0] and es["approve"] == "Aprobar" and es["ask"] == "Pedir cambios"
    assert es["refresh"] == "Actualizar" and es["tech"] == [] and es["toggle"] == "true" and es["described"]
    assert not re.search(r"CLI-\d|submitted|user:operator", es["readable"])
    assert advanced["approve"] == "Approve" and advanced["described"]
    tech = " ".join(advanced["tech"])
    for word in ("CLI-1", "CLI", "submitted", "Revision"):
        assert word in tech, word
    assert "CLI-1" in " ".join(advanced["rows"])


@needs_node
def test_a_decision_that_ends_after_the_address_changed_does_not_bring_the_old_folder_back(real):
    # The person sends «Ask for changes» and goes to every group before the answer comes (a 409 here): the late answer
    # reads nothing for the old folder and opens no detail and no notice under the new address.
    data, _ = real_story(real)
    out = run_scene(data, r"""
      const original = globalThis.fetch;
      let release = null;
      globalThis.fetch = (path, options = {}) => {
        if ((options.method || "GET") !== "POST") return original(path, options);
        calls.push({ method: "POST", path, body: JSON.parse(options.body), stage });
        return new Promise((resolve) => { release = resolve; });
      };
      const root = await mount("en", "simple", "__FOLDER__");
      click(row(root, "Review the page"));
      await waitUntil(() => Boolean(byClass(root, "tasks-ask-changes")), 5000, "review buttons");
      click(byClass(root, "tasks-ask-changes"));
      await waitUntil(() => allElements(root).some((node) => node.id === "tasks-feedback-text"), 5000, "the box");
      const box = () => allElements(root).find((node) => node.id === "tasks-feedback-text");
      box().value = "__CAUSE__";
      box().emit("input", { target: box(), currentTarget: box() });
      await waitUntil(() => byClass(root, "tasks-feedback-send").disabled === false, 5000, "send enabled");
      click(byClass(root, "tasks-feedback-send"));
      await waitUntil(() => release !== null, 5000, "the decision on its way");
      const switched = calls.length;
      render(html`<${TasksView} token="fake" route=${{ section: "tasks", id: null }} />`, root);
      await waitUntil(() => calls.slice(switched).some((call) => call.path === "/gui/api/tasks?group_id=CLI")
        && allByClass(root, "tasks-task").length === 2 && !byClass(root, "tasks-detail"), 5000, "every group");
      await new Promise((resolve) => setTimeout(resolve, 100));
      const before = calls.length;
      const conflict = data.posts["accepted /gui/api/tasks/CLI-2/review"];
      release({ ok: false, status: conflict.status, json: async () => conflict.body });
      await new Promise((resolve) => setTimeout(resolve, 300));
      const out = { late: calls.slice(before).map((call) => call.method + " " + call.path),
        scope: text(byClass(root, "tasks-scope-text")), detail: Boolean(byClass(root, "tasks-detail")),
        error: Boolean(byClass(root, "tasks-error")), rows: allByClass(root, "tasks-task").length };
      render(null, root);
      console.log(JSON.stringify(out));
    """.replace("__FOLDER__", FOLDER_ID).replace("__CAUSE__", CAUSE))
    assert out["scope"] == "All task groups, most recent first." and out["rows"] == 2
    # PRY-T16b: the group's progress view may read its data once more; nothing else may be read late.
    assert len(out["late"]) <= 1
    assert all(call == "GET /gui/api/work-progress?group=CLI" for call in out["late"]) and out["detail"] is False and out["error"] is False


@needs_node
def test_observations_stay_in_sight_when_the_task_is_gone(real):
    # A 404 on «Send» (the task no longer exists): the notice says so, nothing is sent again, and what the person wrote
    # stays on screen, so it is not lost.
    data, _ = real_story(real)
    gone_post = post(real, "CLI-9", {"action": "request_changes", "expected_revision": 1, "cause": CAUSE}, 404)
    gone_get = real.client.get("/gui/api/tasks/CLI-9", headers=real.headers)
    assert gone_get.status_code == 404, gone_get.text
    data["gone"] = {"post": gone_post, "get": {"status": 404, "body": gone_get.json()}}
    out = run_scene(data, r"""
      const original = globalThis.fetch;
      let gone = false;
      globalThis.fetch = async (path, options = {}) => {
        const method = options.method || "GET";
        if (method === "POST") {
          calls.push({ method, path, body: JSON.parse(options.body), stage });
          gone = true;
          return { ok: false, status: data.gone.post.status, json: async () => data.gone.post.body };
        }
        if (gone && path === "/gui/api/tasks/CLI-2") {
          calls.push({ method, path, stage });
          return { ok: false, status: 404, json: async () => data.gone.get.body };
        }
        return original(path, options);
      };
      const root = await mount("en", "simple", "__FOLDER__");
      click(row(root, "Review the page"));
      await waitUntil(() => Boolean(byClass(root, "tasks-ask-changes")), 5000, "review buttons");
      click(byClass(root, "tasks-ask-changes"));
      await waitUntil(() => allElements(root).some((node) => node.id === "tasks-feedback-text"), 5000, "the box");
      const box = () => allElements(root).find((node) => node.id === "tasks-feedback-text");
      box().value = "__CAUSE__";
      box().emit("input", { target: box(), currentTarget: box() });
      await waitUntil(() => byClass(root, "tasks-feedback-send").disabled === false, 5000, "send enabled");
      click(byClass(root, "tasks-feedback-send"));
      await waitUntil(() => text(byClass(root, "tasks-error")) === "This task no longer exists.", 5000, "the notice");
      await new Promise((resolve) => setTimeout(resolve, 200));
      const out = { error: text(byClass(root, "tasks-error")), readable: readable(root), posts: posts().length,
        send: Boolean(byClass(root, "tasks-feedback-send")) };
      render(null, root);
      console.log(JSON.stringify(out));
    """.replace("__FOLDER__", FOLDER_ID).replace("__CAUSE__", CAUSE))
    assert out["error"] == "This task no longer exists." and out["posts"] == 1 and out["send"] is False
    assert CAUSE in out["readable"] and "Your observations stay here; they were not sent." in out["readable"]


# --- 4. «View folder tasks» in «New session» ---------------------------------------------------------------------------

@needs_node
def test_the_chosen_folder_of_new_session_links_to_its_tasks_only_when_the_view_is_there():
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(r"""
      api.folders = [folder("fld-1", "site-web", { mode: "single" })];
      api.sessions["fld-1"] = [];
      const cards = (root) => allByClass(root, "ns-folder-card");
      const chosen = async (lang) => {
        const root = await mount(lang);
        await waitUntil(() => cards(root).length === 1, 5000, "recent folder");
        click(cards(root)[0]);
        await waitUntil(() => Boolean(byClass(root, "ns-folder-sessions")) && !allElements(root).some((node) =>
          hasClass(node, "muted") && node.getAttribute("aria-busy") === "true"), 5000, "the folder's own list");
        return root;
      };
      const before = await chosen("en");
      const without = Boolean(byClass(before, "ns-folders-tasks"));
      render(null, before);
      await import(__TASKS__);          // what the page does when discovery loads the extension
      const out = { without };
      for (const lang of ["en", "es"]) {
        const root = await chosen(lang);
        const link = byClass(root, "ns-folders-tasks");
        const head = link.parentNode;
        out[lang] = { tag: link.localName, href: link.getAttribute("href"), text: link.textContent.trim(),
          title: link.getAttribute("title"), cls: link.getAttribute("class"), described: link.getAttribute("aria-describedby"),
          inHead: allElements(byClass(root, "ns-folder-sessions")).includes(link) && hasClass(head, "ns-folders-actions"),
          inBar: allElements(byClass(root, "ns-folder-bar")).includes(link),
          hint: allElements(root).some((node) => node.id === link.getAttribute("aria-describedby")) };
        render(null, root);
      }
      console.log(JSON.stringify(out));
    """.replace("__TASKS__", url(TASKS / "index.js")))
    assert out["without"] is False
    for lang, words in (("en", ("View folder tasks", "See the task groups launched in this folder and review them")),
                        ("es", ("Ver tareas de la carpeta", "Ver los grupos de tareas lanzados en esta carpeta y revisarlos"))):
        link = out[lang]
        assert link["tag"] == "a" and link["href"] == "#tasks/fld-1" and link["text"] == words[0] and link["title"] == words[1]
        assert link["cls"] == "btn text ns-folders-tasks" and link["inHead"] and not link["inBar"]
        assert link["described"] and link["hint"]

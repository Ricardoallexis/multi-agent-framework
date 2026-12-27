# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T03: in simple mode «Pendientes» is one list sorted by urgency, with readable titles and reasons, a «Review» button
per row, chips to filter by type when there is more than one, and «Updated … ↻» instead of «Refresh». Advanced mode keeps
its tabs. The server adds ``reason_code`` to every item (and ``bundle`` and ``version`` to a team version). The browser
notifications switch moved, unchanged, to js/notifications-switch.js (UX-T02 shows it in «Ajustes» too)."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.gui_text import ui_text
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_gui_pending import create_plan, env, get, waiting_run  # noqa: F401  (env is the API fixture)

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__MODEL__": JS / "pending-model.js", "__PENDING__": JS / "pending.js", "__SWITCH__": JS / "notifications-switch.js",
    "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js", "__EXT__": JS / "extensions.js",
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def item(kind: str, ident: str, since: str | None, **extra) -> dict:
    href = {"approval": "#approvals/" + ident, "run": "#new/run/" + ident, "team": "#new/team/" + ident,
            "plan": "#new/plan/" + ident, "continuity": "#continuity", "task": "#task_waiting"}[kind]
    return {"id": f"{kind}:{ident}", "type": kind, "title": extra.pop("title", f"Synthetic {kind} {ident}"),
            "reason": extra.pop("reason", "review"), "reason_code": extra.pop("reason_code", "review"), "since": since,
            "href": href, **extra}


APPROVAL = item("approval", "a1", "2026-12-09T10:00:00Z", reason="osv_query", reason_code="osv_query")
RUN = item("run", "r1", "2026-12-08T10:00:00Z")
PLAN = item("plan", "p1", "2026-12-01T10:00:00Z", reason="Proposed plan", reason_code="plan_proposed")
TEAM = item("team", "t1", "2026-12-02T10:00:00Z", title="cafe__purchasing · v1", reason="Proposed team version",
            reason_code="team_proposed", bundle="cafe__purchasing", version=1)
POLICY_OFF = {"enabled": False, "reason": "The availability policy is disabled on this server."}
POLICY_ON = {"enabled": True, "reason": ""}
BUSY = {"id": "run:b1", "type": "run", "title": "Synthetic busy run", "reason": "Running", "reason_code": "running",
        "since": "2026-12-09T09:00:00Z", "href": "#new/run/b1"}


# --- the pure model ------------------------------------------------------------------------------------------------

@needs_node
def test_urgency_puts_approvals_first_then_runs_tasks_limits_teams_plans_and_the_oldest_first_within_a_type():
    rows = [PLAN, item("run", "new", "2026-12-08T12:00:00Z"), APPROVAL, RUN, TEAM,
            item("continuity", "c1", "2026-11-30T10:00:00Z", reason_code="usage_limit"),
            item("task", "k1", "2026-12-09T11:00:00Z", reason_code="user_decision"),
            item("approval", "a0", "2026-12-07T10:00:00Z"), {**item("run", "x", "2026-01-01T10:00:00Z"), "type": "novel"}]
    out = run_node(f"""
      const m = await import(__MODEL__);
      const rows = {json.dumps(rows)};
      console.log(JSON.stringify({{
        order: m.urgencyOrder(rows).map((row) => row.id),
        three: m.urgencyOrder({json.dumps([PLAN, RUN, APPROVAL])}).map((row) => row.type),
        untouched: rows.map((row) => row.id),
        empty: m.urgencyOrder(undefined),
      }}));
    """)
    assert out["order"] == ["approval:a0", "approval:a1", "run:r1", "run:new", "task:k1", "continuity:c1", "team:t1",
                            "plan:p1", "run:x"]
    assert out["three"] == ["approval", "run", "plan"]         # criterion 2: the plan is the oldest, and still goes last
    assert out["untouched"][0] == "plan:p1" and out["empty"] == []


@needs_node
def test_filters_exist_only_with_more_than_one_type_and_follow_the_urgency_order():
    out = run_node(f"""
      const m = await import(__MODEL__);
      console.log(JSON.stringify({{
        one: m.filterTypes({json.dumps([APPROVAL, item("approval", "a2", None)])}),
        two: m.filterTypes({json.dumps([PLAN, APPROVAL])}),
        none: m.filterTypes([]),
      }}));
    """)
    assert out == {"one": [], "two": ["approval", "plan"], "none": []}


@needs_node
def test_a_team_version_reads_as_a_sentence_in_simple_mode_and_keeps_its_title_in_advanced_mode():
    out = run_node(f"""
      const m = await import(__MODEL__);
      const {{ setLanguage }} = await import(__I18N__);
      const team = {json.dumps(TEAM)};
      setLanguage("en");
      const en = {{ simple: m.itemTitle(team, true), advanced: m.itemTitle(team, false),
        single: m.itemTitle({{ ...team, bundle: "general" }}, true),
        noVersion: m.itemTitle({{ ...team, version: null }}, true), run: m.itemTitle({json.dumps(RUN)}, true) }};
      setLanguage("es");
      console.log(JSON.stringify({{ en, es: m.itemTitle(team, true) }}));
    """)
    assert out["en"]["simple"] == "Team cafe purchasing, version 1"          # criterion 7
    assert "__" not in out["en"]["simple"] and out["en"]["single"] == "Team general, version 1"
    assert out["en"]["advanced"] == out["en"]["noVersion"] == "cafe__purchasing · v1"
    assert out["en"]["run"] == RUN["title"]
    assert out["es"] == "Equipo cafe purchasing, versión 1"


@needs_node
def test_reasons_are_worded_from_their_code_and_an_unknown_code_shows_the_server_text():
    codes = ["human_review", "team_proposed", "plan_proposed", "usage_limit", "review", "credits_exhausted", "user_decision"]
    out = run_node(f"""
      const m = await import(__MODEL__);
      const {{ setLanguage }} = await import(__I18N__);
      const result = {{}};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        result[lang] = {{
          known: {json.dumps(codes)}.map((code) => m.reasonText({{ reason: "server text", reason_code: code }})),
          unknown: m.reasonText({{ reason: "Choose a synthetic option", reason_code: "question" }}),
          legacy: m.reasonText({{ reason: "review" }}),
          empty: m.reasonText({{}}),
        }};
      }}
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert en["known"] == ["Waiting for your review", "A new version of this team waits for your approval",
                           "A proposed plan waits for your approval", "An app reached its usage limit. Choose how to continue",
                           "Review pending", "Credits used up", "Waiting for your decision"]
    assert es["known"][:4] == ["Espera tu revisión", "Una versión nueva de este equipo espera tu aprobación",
                               "Un plan propuesto espera tu aprobación", "Una app llegó a su límite de uso. Elige cómo seguir"]
    assert es["known"][4:] == ["Revisión pendiente", "Se agotaron los créditos", "Espera tu decisión"]
    assert en["unknown"] == es["unknown"] == "Choose a synthetic option"
    assert (en["legacy"], es["legacy"]) == ("Review pending", "Revisión pendiente")    # a server without reason_code
    assert en["empty"] == ""


@needs_node
def test_the_store_says_when_the_list_was_last_read_and_keeps_it_after_a_failed_read():
    out = run_node("""
      const m = await import(__MODEL__);
      let fail = false, clock = 1000;
      const store = m.createPendingStore({
        load: async () => { if (fail) throw new Error("down"); return { answer: { items: [] }, background: { items: [] }, policy: {} }; },
        setTimer: () => 1, clearTimer: () => {}, isHidden: () => false, now: () => clock,
      });
      const before = store.get().updatedAt;
      const off = store.subscribe(() => {});
      await new Promise((resolve) => setTimeout(resolve, 0));
      const first = store.get().updatedAt;
      clock = 61000; fail = true; await store.refresh();
      const failed = store.get().updatedAt;
      fail = false; await store.refresh();
      off();
      console.log(JSON.stringify({ before, first, failed, again: store.get().updatedAt }));
    """)
    assert out == {"before": None, "first": 1000, "failed": 1000, "again": 61000}


# --- review fixes: readable titles, plain approval reasons, document alerts last ---------------------------------------

@needs_node
def test_simple_titles_never_show_an_id_and_say_what_each_row_is():
    # review fix 1: the server's `subject` is the readable name; without one a row says what it is, never an id
    rows = [
        item("run", "r9", None, title="r9", subject=None),
        item("run", "r8", None, title="social_post", subject=None),            # a workflow id is not a name either
        item("run", "r7", None, title="Synthetic project", subject="Synthetic project"),
        item("plan", "p9", None, title="p9", subject=None),
        item("continuity", "c9", None, title="c9", subject=None),
        item("task", "k9", None, title="k9", subject=None),
        item("approval", "a9", None, title="Recover a task result: task-77, attempt 2", subject=None),
        item("approval", "a8", None, title="Authorize the group: Synthetic group", subject="Synthetic group"),
        {**item("team", "t9", None, title="t9", subject=None), "bundle": "", "version": None},
        {"id": "alert:5", "type": "alert", "title": "", "subject": None},
        {**item("run", "old", None, title="old"), "type": "run"},              # an older server: no subject at all
        item("run", "old2", None, title="Old server title"),
    ]
    out = run_node(f"""
      const m = await import(__MODEL__);
      const {{ setLanguage }} = await import(__I18N__);
      const rows = {json.dumps(rows)};
      const result = {{}};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        result[lang] = {{ simple: rows.map((row) => m.itemTitle(row, true)), advanced: rows.map((row) => m.itemTitle(row)) }};
      }}
      console.log(JSON.stringify(result));
    """)
    assert out["en"]["simple"] == ["Untitled run", "Untitled run", "Synthetic project", "Untitled plan", "Untitled task",
                                   "Untitled task", "Approval needed", "Synthetic group", "Proposed team version",
                                   "Untitled document", "Untitled run", "Old server title"]
    assert out["es"]["simple"] == ["Ejecución sin nombre", "Ejecución sin nombre", "Synthetic project", "Plan sin nombre",
                                   "Tarea sin nombre", "Tarea sin nombre", "Aprobación pendiente", "Synthetic group",
                                   "Versión de equipo propuesta", "Documento sin nombre", "Ejecución sin nombre",
                                   "Old server title"]
    assert out["en"]["advanced"][6:8] == ["Approval needed", "Approval needed"]
    assert out["es"]["advanced"][6:8] == ["Aprobación pendiente", "Aprobación pendiente"]


@needs_node
def test_simple_reasons_word_every_approval_kind_and_run_wait_and_never_show_a_raw_code():
    # review fix 2: every approval kind a person can see has plain words; an unknown kind gets a plain sentence
    kinds = ["secret_send", "osv_query", "bundle_load", "memory_trust", "memory_conflict", "memory_delete", "result_recover",
             "group_authorize", "brand_new_kind"]
    waits = ["tool_approval", "content_review", "brand_new_wait"]
    out = run_node(f"""
      const m = await import(__MODEL__);
      const {{ setLanguage }} = await import(__I18N__);
      const result = {{}};
      for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        result[lang] = {{
          approvals: {json.dumps(kinds)}.map((code) => m.reasonText({{ type: "approval", reason: code, reason_code: code }}, true)),
          runs: {json.dumps(waits)}.map((code) => m.reasonText({{ type: "run", reason: code, reason_code: code }}, true)),
          advanced: m.reasonText({{ type: "approval", reason: "osv_query", reason_code: "osv_query" }}),
          legacy: m.reasonText({{ type: "approval", reason: "bundle_load" }}, true),
          question: m.reasonText({{ type: "task", reason: "Choose a synthetic option", reason_code: "question" }}, true),
          alert: m.reasonText({{ type: "alert", reason: "", reason_code: "alert_open" }}, true),
          busy: [m.reasonText({{ type: "run", reason: "Running", reason_code: "running" }}, true),
                 m.reasonText({{ type: "run", reason: "Queued", reason_code: "queued" }})],
        }};
      }}
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    for lang in (en, es):
        shown = lang["approvals"] + lang["runs"]
        assert all(text and text not in kinds + waits and "_" not in text for text in shown), shown
        assert len(set(lang["approvals"])) == len(kinds)                     # each kind has its own words
    assert en["approvals"][1] == "A check of the team's packages on the internet (OSV.dev) waits for your approval"
    assert es["approvals"][1] == "Una revisión en internet (OSV.dev) de los paquetes del equipo espera tu aprobación"
    assert en["approvals"][4] == "A project note contradicts one you confirmed. Review it before you trust it"
    assert (en["approvals"][-1], es["approvals"][-1]) == ("This waits for your approval", "Esto espera tu aprobación")
    assert en["runs"] == ["A tool call waits for your approval.", "A step waits for you to review its content.", "This run waits for you"]
    assert es["runs"][-1] == "Esta ejecución te espera"
    assert en["advanced"] == en["approvals"][1] and es["advanced"] == es["approvals"][1]
    assert en["legacy"] == "A team package from outside waits for your approval before it loads"
    assert en["question"] == es["question"] == "Choose a synthetic option"   # a question is already plain words
    assert (en["alert"], es["alert"]) == ("A document waits for your decision before the run goes on",
                                          "Un documento espera tu decisión para que la ejecución siga")
    assert en["busy"] == ["Running", "Queued"] and es["busy"] == ["En curso", "En cola"]


@needs_node
def test_open_document_alerts_become_rows_and_a_quarantine_waits_for_nobody():
    # review fix 3: the open alerts of GET /gui/api/document-alerts become «alert» rows, last in the urgency order
    answer = {"alerts": [
        {"id": 7, "run_id": "run 1", "ts": "2026-12-09T08:00:00Z", "state": "open", "source": {"label": "synthetic.pdf"}},
        {"id": 8, "run_id": "run-2", "ts": "2026-12-09T07:00:00Z", "state": "quarantined", "source": {"label": "cut.pdf"}},
        {"id": 9, "run_id": "", "ts": "", "state": "open", "source": {}},
        {"id": 10, "run_id": "run-3", "ts": "2026-12-09T06:00:00Z", "state": "approved", "source": {"label": "done.pdf"}},
    ], "truncated": False, "scope": "system"}
    out = run_node(f"""
      const m = await import(__MODEL__);
      const rows = m.openAlertItems({json.dumps(answer)}, "#document_alerts");
      console.log(JSON.stringify({{ rows, order: m.urgencyOrder([...rows, {json.dumps(PLAN)}, {json.dumps(APPROVAL)}])
        .map((row) => row.type), none: m.openAlertItems(null, "#x"), chips: m.filterTypes([...rows, {json.dumps(RUN)}]) }}));
    """)
    assert out["rows"] == [
        {"id": "alert:7", "type": "alert", "title": "synthetic.pdf", "subject": "synthetic.pdf", "reason": "",
         "reason_code": "alert_open", "since": "2026-12-09T08:00:00Z", "href": "#document_alerts/run%201"},
        {"id": "alert:9", "type": "alert", "title": "", "subject": None, "reason": "", "reason_code": "alert_open",
         "since": None, "href": "#document_alerts"},
    ]
    assert out["order"] == ["approval", "plan", "alert", "alert"] and out["none"] == []
    assert out["chips"] == ["run", "alert"]


# --- the screen in a fake DOM ----------------------------------------------------------------------------------------

SCENE = DOM_PRELUDE + r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  globalThis.sessionStorage = storage;
  const saved = new Map();
  storage.getItem = (key) => saved.has(key) ? saved.get(key) : null;
  storage.setItem = (key, value) => saved.set(key, String(value));
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(__GUI_MODE__);
  const { setLanguage, t } = await import(__I18N__);
  setLanguage(__LANG__);
  const { render, html } = await import(__PREACT__);
  const { registerView, registeredViews } = await import(__EXT__);
  const fakeView = (id) => () => html`<p class="fake-view">${id}</p>`;
  for (const [id, label, order, pendingType] of [["approvals", "Approvals", 45, "approval"],
      ["continuity", "Decisions", 50, "continuity"], ["document_alerts", "Document alerts", 50, null],
      ["task_waiting", "Waiting for you", 55, "task"]]) {
    registerView({ id, owner: id, label, component: fakeView(id), order, group: "pending", pendingType });
  }
  const views = registeredViews().filter((view) => view.group === "pending");
  const state = { items: __ITEMS__, background: __BACKGROUND__, policy: __POLICY__, alerts: __ALERTS__ };
  const calls = [];
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  globalThis.fetch = async (path) => {
    calls.push(String(path));
    if (path === "/gui/api/pending") return reply({ items: state.items, count: state.items.length });
    if (path === "/gui/api/pending/background") return reply({ items: state.background, count: state.background.length });
    if (path === "/gui/api/inbox/policy") return reply(state.policy);
    if (String(path).startsWith("/gui/api/document-alerts")) return reply({ alerts: state.alerts, truncated: false, scope: "system" });
    throw new Error("Unexpected fake API request: " + path);
  };
  const { PendingScreen } = await import(__PENDING__);
  const root = document.createElement("div");
  const all = () => allElements(root);
  const byClass = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
  const one = (name, scope = root) => byClass(name, scope)[0] || null;
  const text = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const buttons = () => all().filter((node) => node.localName === "button");
  const buttonNamed = (label) => buttons().find((node) => text(node) === label) || null;
  const rows = () => byClass("pending-item").filter((node) => !hasClass(node, "pending-background-item"));
  const pendingReads = () => calls.filter((path) => path === "/gui/api/pending").length;
  const pause = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));
  render(html`<${PendingScreen} views=${views} route=${__ROUTE__} token="fake" status="live" mock=${true} />`, root);
  await waitUntil(() => pendingReads() > 0 && !/Reading pending|Leyendo pendientes/.test(text(root)), 5000, "the first answer");
  await pause();
"""


def run_scene(steps: str, *, mode: str = "simple", lang: str = "en", items=(), background=(), policy=None,
              route=None, alerts=()) -> dict:
    body = (SCENE.replace("__GUI_MODE__", json.dumps(mode)).replace("__LANG__", json.dumps(lang))
            .replace("__ITEMS__", json.dumps(list(items))).replace("__BACKGROUND__", json.dumps(list(background)))
            .replace("__ALERTS__", json.dumps(list(alerts)))
            .replace("__POLICY__", json.dumps(policy or POLICY_OFF))
            .replace("__ROUTE__", json.dumps(route or {"section": "pending", "id": None}))
            + steps + "\n  render(null, root);\n")
    return run_node(body)


FACTS = r"""
  const facts = () => ({
    tablists: all().filter((node) => node.getAttribute?.("role") === "tablist").length,
    tabs: all().filter((node) => node.getAttribute?.("role") === "tab").map(text),
    rows: rows().map((row) => ({ type: text(one("pending-type", row)), title: text(one("pending-title", row)),
      reason: text(one("pending-reason", row)), since: one("pending-since", row)?.getAttribute("dateTime") ?? null,
      age: text(one("pending-since", row)),
      review: (() => { const link = one("pending-review", row);
        return link ? { tag: link.localName, label: text(link), href: link.getAttribute("href"), cls: link.getAttribute("class") } : null; })() })),
    chips: byClass("pending-filter").map((node) => [text(node), node.getAttribute("aria-pressed")]),
    refresh: Boolean(buttonNamed("Refresh") || buttonNamed("Actualizar")),
    updated: text(one("pending-updated")),
    reload: (() => { const node = one("pending-reload"); return node ? { label: node.getAttribute("aria-label"), tag: node.localName,
      text: text(node), described: node.getAttribute("aria-describedby") } : null; })(),
    background: Boolean(one("pending-background")),
    backgroundText: text(one("pending-background")),
    switchLabel: text(all().find((node) => node.localName === "button" && /notifications|avisos/i.test(text(node))) || null),
    fakeView: text(one("fake-view")),
    page: text(root),
  });
"""


@needs_node
def test_simple_mode_is_one_list_by_urgency_with_review_buttons_and_no_tabs_or_refresh():
    out = run_scene(FACTS + r"""
      const first = facts();
      state.items = [...state.items, __EXTRA__];
      const before = pendingReads();
      click(one("pending-reload"));                               // «↻» reads the list again
      await waitUntil(() => pendingReads() > before && rows().length === 4, 5000, "the reloaded list");
      console.log(JSON.stringify({ first, after: facts() }));
    """.replace("__EXTRA__", json.dumps(item("task", "k1", None, reason="Waiting for your decision",
                                                 reason_code="user_decision"))),
        items=[PLAN, RUN, APPROVAL])
    first = out["first"]
    assert first["tablists"] == 0 and first["tabs"] == []                       # criterion 1
    assert [row["type"] for row in first["rows"]] == ["Approval", "Run", "Plan"]   # criterion 2
    assert [row["reason"] for row in first["rows"]] == [   # review fix 2: the approval kind is in plain words
        "A check of the team's packages on the internet (OSV.dev) waits for your approval", "A step waits for you to review its result.",
        "A proposed plan waits for your approval"]
    for row, source in zip(first["rows"], (APPROVAL, RUN, PLAN)):                # criterion 4
        assert row["review"] == {"tag": "a", "label": "Review", "href": source["href"], "cls": "btn secondary small pending-review"}
        assert row["title"] == source["title"] and row["since"] == source["since"] and row["age"]
    assert first["refresh"] is False                                             # criterion 5
    assert first["updated"].startswith("Updated ") and first["reload"]["label"] == "Reload pending items"
    assert first["reload"]["tag"] == "button" and first["reload"]["text"] == "↻" and first["reload"]["described"]
    assert first["switchLabel"] is None                      # UX-T02: the switch moved to «Personalizar › Avisos»
    after = out["after"]
    assert [row["type"] for row in after["rows"]] == ["Approval", "Run", "Task", "Plan"]
    assert after["rows"][2]["reason"] == "Waiting for your decision" and after["rows"][2]["age"] == "No date"


@needs_node
def test_chips_filter_by_type_only_when_there_is_more_than_one_type():
    single = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[APPROVAL, item("approval", "a2", None)])
    assert single["chips"] == [] and len(single["rows"]) == 2                   # criterion 3: one type, no filters
    out = run_scene(FACTS + r"""
      const first = facts();
      click(byClass("pending-filter").find((node) => text(node) === "Run"));
      await waitUntil(() => rows().length === 1, 5000, "only the runs");
      const runs = facts();
      click(byClass("pending-filter").find((node) => text(node) === "All"));
      await waitUntil(() => rows().length === 2, 5000, "everything again");
      console.log(JSON.stringify({ first, runs, back: facts() }));
    """, items=[RUN, APPROVAL])
    assert out["first"]["chips"] == [["All", "true"], ["Approval", "false"], ["Run", "false"]]   # criterion 3: 3 chips
    assert out["runs"]["chips"] == [["All", "false"], ["Approval", "false"], ["Run", "true"]]
    assert [row["type"] for row in out["runs"]["rows"]] == ["Run"]
    assert [row["type"] for row in out["back"]["rows"]] == ["Approval", "Run"]


@needs_node
def test_a_team_version_shows_a_readable_title_and_no_double_underscore_in_simple_mode():
    out = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[TEAM])
    assert out["rows"][0]["title"] == "Team cafe purchasing, version 1"         # criterion 7
    assert out["rows"][0]["reason"] == "A new version of this team waits for your approval"
    assert "__" not in out["page"]
    spanish = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[TEAM], lang="es")
    assert spanish["rows"][0]["title"] == "Equipo cafe purchasing, versión 1"
    assert spanish["rows"][0]["review"]["label"] == "Revisar" and spanish["updated"].startswith("Actualizado ")
    assert spanish["reload"]["label"] == "Volver a cargar los pendientes" and spanish["refresh"] is False


@needs_node
def test_with_the_policy_off_and_nothing_running_simple_mode_has_no_background_section():
    out = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[RUN])
    assert out["background"] is False                                            # criterion 8
    assert "availability policy" not in out["page"].lower() and "In the background" not in out["page"]


@needs_node
def test_with_runs_in_the_background_simple_mode_says_in_plain_words_what_happens():
    off = run_scene(FACTS + r"""
      const cancel = buttons().find((node) => text(node) === "Cancel");
      console.log(JSON.stringify({ ...facts(), cancelDisabled: cancel?.disabled ?? null }));
    """, items=[RUN], background=[BUSY])
    assert off["background"] is True and off["cancelDisabled"] is True
    assert "Apps work while you wait for their answer" in off["backgroundText"]
    assert "availability policy" not in off["page"].lower()
    on = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[RUN], policy=POLICY_ON)
    assert on["background"] is True and "You can request cancellation" in on["backgroundText"]


@needs_node
def test_advanced_mode_keeps_its_tabs_refresh_raw_titles_and_policy_reason():
    out = run_scene(FACTS + "console.log(JSON.stringify(facts()));", mode="advanced", items=[TEAM, RUN],
                    background=[BUSY])
    assert out["tablists"] == 1                                                  # criterion 1, advanced half
    assert out["tabs"] == ["All · 2", "Approvals · 0", "Decisions · 0", "Document alerts", "Waiting for you · 0"]
    assert out["refresh"] is True and out["chips"] == [] and out["updated"] is None
    assert out["switchLabel"] == "Turn on notifications"
    assert [row["title"] for row in out["rows"]] == [None, None]   # advanced rows keep their title link, as before
    assert [row["review"] for row in out["rows"]] == [None, None]
    assert "cafe__purchasing · v1" in out["page"] and "Team cafe purchasing" not in out["page"]
    assert "The availability policy is off on this server." in out["backgroundText"]


@needs_node
def test_simple_mode_opens_a_view_address_without_tabs_so_review_lands_on_its_view():
    out = run_scene(FACTS + "console.log(JSON.stringify(facts()));", items=[APPROVAL],
                    route={"section": "approvals", "id": "a1"})
    assert out["tablists"] == 0 and out["fakeView"] == "approvals" and out["rows"] == []
    advanced = run_scene(FACTS + "console.log(JSON.stringify(facts()));", mode="advanced", items=[APPROVAL],
                         route={"section": "approvals", "id": "a1"})
    assert advanced["tablists"] == 1 and advanced["fakeView"] == "approvals"


@needs_node
def test_simple_mode_shows_readable_titles_plain_approval_reasons_and_open_document_alerts_last():
    # review fixes 1 to 3 on screen: no id in a title, no raw approval kind, and the open document alert is the last row
    recover = item("approval", "a5", "2026-12-09T09:00:00Z", title="Recover a task result: task-77, attempt 2",
                   reason="The result of synthetic-app was not recorded", reason_code="result_recover", subject=None)
    bare = item("run", "run-x", "2026-12-08T09:00:00Z", title="run-x", reason="brand_new_wait",
                reason_code="brand_new_wait", subject=None)
    alerts = [{"id": 7, "run_id": "run-x", "ts": "2026-12-09T08:00:00Z", "state": "open",
               "source": {"label": "synthetic-report.pdf"}},
              {"id": 8, "run_id": "run-x", "ts": "2026-12-09T07:00:00Z", "state": "quarantined",
               "source": {"label": "quarantined-only.pdf"}}]
    out = run_scene(FACTS + r"""
      console.log(JSON.stringify({ ...facts(), alertReads: calls.filter((path) => path.startsWith("/gui/api/document-alerts")).length }));
    """, items=[PLAN, bare, recover], alerts=alerts)
    assert [row["type"] for row in out["rows"]] == ["Approval", "Run", "Plan", "Document alert"]
    assert [row["title"] for row in out["rows"]] == ["Approval needed", "Untitled run", PLAN["title"], "synthetic-report.pdf"]
    assert out["rows"][0]["reason"] == "A task result was not saved. Approve it to save it once"
    assert out["rows"][1]["reason"] == "This run waits for you"
    assert out["rows"][3]["reason"] == "A document waits for your decision before the run goes on"
    assert out["rows"][3]["review"]["href"] == "#document_alerts/run-x" and out["rows"][3]["since"] == alerts[0]["ts"]
    assert ["Document alert", "false"] in out["chips"] and out["alertReads"] >= 1
    for raw in ("task-77", "run-x", "result_recover", "brand_new_wait", "quarantined-only.pdf"):
        assert raw not in out["page"], raw
    assert out["page"].startswith("4 pending items.")


# --- the notifications switch, now its own module ---------------------------------------------------------------------

SWITCH = DOM_PRELUDE + r"""
  globalThis.sessionStorage = storage;
  const saved = new Map();
  storage.getItem = (key) => saved.has(key) ? saved.get(key) : null;
  storage.setItem = (key, value) => saved.set(key, String(value));
  const asked = [];
  const answer = __ANSWER__;
  if (answer !== "unsupported") window.Notification = { permission: __START__,
    requestPermission: async () => { asked.push(1); window.Notification.permission = answer; return answer; } };
  const { setLanguage } = await import(__I18N__);
  setLanguage("en");
  const { render, html } = await import(__PREACT__);
  const { NotificationsSwitch } = await import(__SWITCH__);
  const root = document.createElement("div");
  const button = () => allElements(root).find((node) => node.localName === "button" && !node.getAttribute("class")?.includes("help-toggle"));
  const notice = () => allElements(root).find((node) => node.getAttribute?.("class") === "pending-notice")?.textContent || "";
  const look = () => ({ label: button().textContent.trim(), pressed: button().getAttribute("aria-pressed"),
    disabled: button().disabled, notice: notice(), stored: saved.get("multiagent.gui.pending-notifications") ?? null,
    asked: asked.length });
  render(html`<${NotificationsSwitch} />`, root);
  await waitUntil(() => Boolean(button()), 5000, "the switch");
  const seen = { start: look() };
  if (!button().disabled) {
    button().emit("click", { target: button(), currentTarget: button() });
    await waitUntil(() => look().notice !== "", 5000, "the first click");
    seen.first = look();
    if (!button().disabled) {
      button().emit("click", { target: button(), currentTarget: button() });
      await waitUntil(() => look().label !== seen.first.label, 5000, "the second click");
      seen.second = look();
    }
  }
  console.log(JSON.stringify(seen));
  render(null, root);
"""


def run_switch(start: str, answer: str) -> dict:
    return run_node(SWITCH.replace("__START__", json.dumps(start)).replace("__ANSWER__", json.dumps(answer)))


@needs_node
def test_the_switch_asks_permission_only_from_a_click_and_keeps_the_choice_in_this_browser():
    granted = run_switch("default", "granted")                                   # criterion 9: the same behaviour
    assert granted["start"] == {"label": "Turn on notifications", "pressed": "false", "disabled": False, "notice": "",
                                "stored": None, "asked": 0}
    assert granted["first"] == {"label": "Turn off notifications", "pressed": "true", "disabled": False,
                                "notice": "Notifications enabled in this browser.", "stored": "true", "asked": 1}
    assert granted["second"]["label"] == "Turn on notifications" and granted["second"]["stored"] == "false"
    assert granted["second"]["notice"] == "Notifications disabled." and granted["second"]["asked"] == 1
    denied = run_switch("default", "denied")
    assert denied["first"]["notice"].startswith("Notifications were not enabled") and denied["first"]["disabled"] is True
    assert denied["first"]["stored"] == "false"
    assert run_switch("denied", "denied")["start"]["disabled"] is True
    assert run_switch("default", "unsupported")["start"]["disabled"] is True


def test_pending_uses_the_switch_module_and_the_permission_request_lives_only_there():
    pending = (JS / "pending.js").read_text(encoding="utf-8")
    switch = (JS / "notifications-switch.js").read_text(encoding="utf-8")
    assert 'from "./notifications-switch.js"' in pending and "<${NotificationsSwitch}" in pending
    assert "requestPermission" not in pending and "onNotificationsClick" not in pending
    assert switch.count("requestPermission") == 1 and "export function NotificationsSwitch(" in switch
    assert 'helpFor("pending.notifications")' in switch and 'topic="pending.notifications"' in switch
    # the browser notification still carries the server's title, as before
    assert "new window.Notification(t(\"pending.new\"), { body: item.title })" in pending


# --- the API ---------------------------------------------------------------------------------------------------------

def test_every_pending_item_has_a_reason_code_and_no_reason_is_in_spanish(env, monkeypatch):
    run_id = waiting_run(env)
    plain = waiting_run(env)
    env.services.system.store.update_run(plain, status="waiting_human", waiting_reason="", waiting_step="create",
                                         waiting_attempt=1)
    team = env.services.teams.propose("general", actor="agent:synthetic", channel="test")
    proposal = create_plan(env)
    env.services.tasks.create_group("pending-human", "Pending human task", actor="user:operator")
    task = env.services.tasks.create_task("pending-human", "question", "Synthetic task question", actor="user:operator")
    env.services.tasks.set_wait("question", who="user", question="Choose a synthetic option", actor="agent:synthetic",
                                expected_revision=task["revision"])
    env.services.user_approvals.request(kind="osv_query", destination="api.osv.dev", location={"bundle": "b"},
                                        sha256="a" * 64, masked_sample="r*")
    monkeypatch.setattr("multiagent.gui.pending_api.build_cards", lambda _services: [{
        "task_id": "continuity-question", "title": "Synthetic continuity task", "reason": "credits_exhausted",
        "since": "2026-11-18T12:00:00Z", "decision": "pending"}])
    body = get(env).json()                                                       # criterion 6
    assert all(isinstance(row.get("reason_code"), str) and row["reason_code"] for row in body["items"])
    assert not any("Plan propuesto" in row["reason"] for row in body["items"])
    codes = {row["id"]: row["reason_code"] for row in body["items"]}
    assert codes["run:" + run_id] == "review" and codes["run:" + plain] == "human_review"
    assert codes["team:" + team["id"]] == "team_proposed" and codes["plan:" + proposal["id"]] == "plan_proposed"
    assert codes["continuity:continuity-question"] == "usage_limit" and codes["task:question"] == "question"
    approval = next(row for row in body["items"] if row["type"] == "approval")
    assert approval["reason_code"] == approval["reason"] == "osv_query"
    rows = {row["id"]: row for row in body["items"]}
    assert rows["plan:" + proposal["id"]]["reason"] == "Proposed plan"
    assert rows["run:" + plain]["reason"] == "Human review"                     # `reason` keeps its old text
    assert rows["continuity:continuity-question"]["reason"] == "Usage limit · credits_exhausted"
    team_row = rows["team:" + team["id"]]
    assert team_row["bundle"] == "general" and team_row["version"] == team["version"]
    assert team_row["title"] == f"general · v{team['version']}"                  # advanced keeps today's title


def test_a_task_without_a_question_waits_for_a_decision_and_background_runs_have_a_code_too(env, monkeypatch):
    # set_wait always stores a question; a wait read without one keeps the old fallback text and gets its own code
    real = env.services.tasks.list_tasks
    fake = [{"id": "decide", "title": "Synthetic decision", "waiting": {"who": "user", "since": "2026-12-09T10:00:00Z"}}]
    monkeypatch.setattr(env.services.tasks, "list_tasks", lambda *args, **kwargs: real(*args, **kwargs)
                        if args or kwargs else fake)
    row = next(row for row in get(env).json()["items"] if row["id"] == "task:decide")
    assert row["reason_code"] == "user_decision" and row["reason"] == "Waiting for your decision"
    run_id = waiting_run(env)
    env.services.system.store.update_run(run_id, status="running", waiting_reason="", waiting_step="",
                                         waiting_attempt=None)
    busy = env.client.get("/gui/api/pending/background", headers={"Authorization": f"Bearer {env.token}"}).json()
    assert [(row["reason"], row["reason_code"]) for row in busy["items"]] == [("Running", "running")]


def test_every_item_says_its_readable_subject_or_none_and_a_clashing_note_has_its_own_code(env):
    # review fixes 1 and 2 on the server: `subject` is a readable name or None (never an id), and a note that contradicts
    # a confirmed one says so with its own reason_code
    from multiagent.gui.pending_api import _approval_item, _item

    run_id = waiting_run(env)
    proposal = create_plan(env)
    team = env.services.teams.propose("general", actor="agent:synthetic", channel="test")
    env.services.user_approvals.request(kind="osv_query", destination="api.osv.dev", location={"bundle": "b"},
                                        sha256="b" * 64, masked_sample="r*")
    rows = {row["id"]: row for row in get(env).json()["items"]}
    assert all("subject" in row for row in rows.values())
    assert rows["run:" + run_id]["subject"] == "Synthetic review"
    assert rows["plan:" + proposal["id"]]["subject"] == "Synthetic proposed plan"
    assert rows["team:" + team["id"]]["subject"] is None
    assert next(row for row in rows.values() if row["type"] == "approval")["subject"] is None
    assert _item("run", "r9", "r9", "", None, "#", code="review")["subject"] is None
    assert _item("run", "r9", "r9", "", None, "#", code="review", subject="   ")["subject"] is None
    clash = _approval_item({"id": "m1", "kind": "memory_trust", "created_at": None,
                            "location": {"title": "Synthetic note", "conflicts_with": "m0"}})
    assert (clash["reason_code"], clash["subject"]) == ("memory_conflict", "Synthetic note")
    trust = _approval_item({"id": "m2", "kind": "memory_trust", "created_at": None, "location": {"title": "Other note"}})
    assert (trust["reason_code"], trust["subject"]) == ("memory_trust", "Other note")
    group = _approval_item({"id": "g1", "kind": "group_authorize", "created_at": None,
                            "destination": {"group_id": "group-77"}, "location": {"tasks": 2}})
    assert group["reason_code"] == "group_authorize" and group["subject"] is None   # the group id is not a name
    named = _approval_item({"id": "g2", "kind": "group_authorize", "created_at": None,
                            "destination": {"group_id": "group-78"}, "location": {"title": "Synthetic group"}})
    assert named["subject"] == "Synthetic group"
    recover = _approval_item({"id": "r1", "kind": "result_recover", "created_at": None,
                              "destination": {"task_id": "task-77", "attempt": 2}, "location": {"executor": "app"}})
    assert recover["subject"] is None and "task-77" in recover["title"]           # the title keeps it for advanced mode


# --- texts -----------------------------------------------------------------------------------------------------------

NEW_KEYS = ["pending.review_button", "pending.updated_ago", "pending.reload_aria", "pending.filter_all",
            "pending.team_title", "pending.reason.human_review", "pending.reason.team_proposed",
            "pending.reason.plan_proposed", "pending.reason.usage_limit", "pending.background_plain"]


@needs_node
def test_the_new_texts_exist_in_english_and_spanish_and_simple_mode_avoids_the_policy_words():
    out = run_node(f"""
      const {{ setLanguage, t }} = await import(__I18N__);
      const result = {{}};
      for (const lang of ["en", "es"]) {{ setLanguage(lang); result[lang] = {json.dumps(NEW_KEYS)}.map((key) => t(key)); }}
      console.log(JSON.stringify(result));
    """)
    for lang in ("en", "es"):
        assert all(text and text not in NEW_KEYS for text in out[lang]), (lang, out[lang])
    assert [en == es for en, es in zip(out["en"], out["es"])].count(True) == 0
    plain = out["en"][NEW_KEYS.index("pending.background_plain")]
    assert "availability" not in plain.lower() and "policy" not in plain.lower()
    assert "disponibilidad" not in out["es"][NEW_KEYS.index("pending.background_plain")].lower()
    # the chips have their own help, in English and in Spanish
    source = (JS / "pending.js").read_text(encoding="utf-8")
    assert 'helpFor("pending.filters")' in source and 'topic="pending.filters"' in source
    assert '"pending.filters"' in ui_text(JS / "help-text.js", "en")
    assert '"help.pending.filters"' in (STATIC_DIR / "i18n" / "es" / "pending.js").read_text(encoding="utf-8")


@needs_node
def test_the_background_text_says_the_server_setting_can_turn_background_work_on():
    # review fix 4: with the policy off, background work is not on; the text says where it can be turned on
    out = run_node("""
      const { setLanguage, t } = await import(__I18N__);
      setLanguage("en"); const en = t("pending.background_plain");
      setLanguage("es"); const es = t("pending.background_plain");
      console.log(JSON.stringify({ en, es }));
    """)
    assert "can be turned on in the server settings" in out["en"] and "is turned on" not in out["en"]
    assert "se puede activar en la configuración del servidor" in out["es"] and "se activa en" not in out["es"]


# --- real geometry in Edge (MAF_EDGE=1) --------------------------------------------------------------------------------

def _simple_markup() -> str:
    return run_scene(SERIALIZE + r"""
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """, items=[PLAN, RUN, APPROVAL, TEAM], background=[BUSY])["html"]


MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const targets = [...document.querySelectorAll(".pending-review, .pending-reload, .pending-filter")];
  const rows = [...document.querySelectorAll(".pending-simple .pending-items > .pending-item")];
  return {
    scroll: document.documentElement.scrollWidth - innerWidth,
    targets: targets.length,
    targetMin: Math.min(...targets.map((el) => Math.min(box(el).width, box(el).height))),
    small: targets.filter((el) => Math.min(box(el).width, box(el).height) < 44)
      .map((el) => [el.className, Math.round(box(el).width), Math.round(box(el).height)]),
    rowsInside: rows.every((row) => box(row).left >= -0.5 && box(row).right <= innerWidth + 0.5),
    reviewInside: [...document.querySelectorAll(".pending-review")].every((el) => box(el).right <= innerWidth + 0.5),
  };
})()"""


@needs_node
@needs_edge
def test_the_simple_list_fits_a_phone_and_a_desktop_with_44_px_targets_in_edge(tmp_path):
    page = tmp_path / "pending.json"
    page.write_text(json.dumps({"html": _simple_markup()}), encoding="utf-8")
    body = f"""
      const markup = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8")).html;
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        await load(`<main class="content">${{markup}}</main>`, ".pending-simple");
        cases.push({{ width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    for case in _run_edge(body, tmp_path):
        assert case["scroll"] <= 0 and case["rowsInside"] and case["reviewInside"], case
        assert case["targets"] >= 9 and case["targetMin"] >= 44, case

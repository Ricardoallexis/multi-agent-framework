# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T56: the whole picture before a review chain is confirmed.

Before «Start review» in the panel, and before «Confirm» of a review asked for in writing, in simple and in advanced mode,
one box lists what that one confirmation covers: the app and model of the author, of the author's analysis and of the
reviewer; the folder and its permission (or none); every measured quota window of the chain's apps with the age of its
measurement (``quota.observed_at``, never ``checked_at``); and the number of rounds with the most turns they may use.
Simple mode shows the models only in that box: the choice of the app and the chat lines keep GUI5-T40's rule. While the
folder or the apps are being read nothing can be confirmed, and a folder read that failed is «Unavailable», never a
permission, until «Read again» reads it. The network and the clock are fakes; no real app runs."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import run_model, scene, texts


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
ZERO = re.compile(r"(?<![\d,.])0 %")      # an invented «0 %» (a real «20 %» or «40 %» is no match)


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_the_summary_names_each_role_the_folder_every_measured_quota_with_its_age_and_the_rounds():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const { relativeTime } = await import(__MODEL__.replace("new-session-model.js", "session-text.js"));
      const NOW = Date.parse("2026-12-14T12:00:00Z");
      const ago = (minutes) => new Date(NOW - minutes * 60000).toISOString();
      const author = { executorId: "codex_cli", model: "gpt-test", name: "Codex" };
      const copilot = { executorId: "copilot_cli", model: "gpt-6-luna", name: "Copilot" };
      const rows = { connections: [
        { id: "codex_cli", checked_at: ago(0), quota: { status: "ok", observed_at: ago(180),
          windows: [{ window: "five_hour", used_percent: 20 }, { window: "weekly", used_percent: 62 }] } },
        { id: "copilot_cli", checked_at: ago(0), quota: { status: "ok", observed_at: null,
          windows: [{ window: "monthly", used_percent: 40 }, { window: "weekly", used_percent: null }] } },
        { id: "claude_cli", checked_at: ago(0) },
      ] };
      const site = { id: "f1", name: "site", path: "D:\\Projects\\site", permission: "write", available: true };
      const sum = (extra = {}) => m.chainConfirmSummary({ author, reviewer: copilot, rounds: 0, folder: site, connections: rows,
        now: NOW, since: relativeTime, ...extra });
      const flat = (s) => ({ ready: s.ready, pending: s.pending, roles: s.roles.map((r) => [r.role, r.label, r.text]),
        folder: s.folder, quotas: s.quotas.map((q) => [q.appId, q.app, q.text, q.age]), rounds: [s.rounds, s.turns, s.roundsText] });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = {
          full: flat(sum()),
          readOnly: flat(sum({ folder: { ...site, permission: "read" } })).folder,
          gone: flat(sum({ folder: { ...site, available: false } })),
          none: flat(sum({ folder: null })),
          reading: flat(sum({ folder: undefined })),
          unknown: flat(sum({ folder: { id: "f1", name: "", path: "", permission: "write", available: true, unknown: true } })),
          unknownText: JSON.stringify(sum({ folder: { id: "f1", name: "", path: "", permission: "write", available: true, unknown: true } })),
          unread: flat(sum({ connections: undefined })),
          unreadNull: flat(sum({ connections: null })).pending,
          both: flat(sum({ folder: undefined, connections: undefined })).pending,
          sameApp: flat(sum({ reviewer: { executorId: "codex_cli", model: "gpt-other", name: "Codex" } })),
          defaults: flat(sum({ author: { executorId: "codex_cli", model: "", name: "Codex" },
            reviewer: { executorId: "claude_cli", model: null, name: "Claude" } })),
          noRow: flat(sum({ reviewer: { executorId: "antigravity_cli", model: "g1-pro", name: "Antigravity (agy)" } })).quotas,
          rounds: [0, 1, 2, 3, 4, 5, 9, -1, "2"].map((rounds) => { const s = sum({ rounds }); return [s.rounds, s.turns]; }),
          roundsText: [0, 1, 5].map((rounds) => sum({ rounds }).roundsText),
        };
      }
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    full = en["full"]
    assert full["ready"] is True and full["pending"] == []
    # Criterion 1: author, analysis (the author's app and model) and reviewer, each with its app and model.
    assert full["roles"] == [["author", "Author", "Codex · gpt-test"], ["analysis", "Analysis of the review", "Codex · gpt-test"],
                             ["reviewer", "Reviewer", "Copilot · gpt-6-luna"]]
    assert es["full"]["roles"] == [["author", "Autor", "Codex · gpt-test"], ["analysis", "Análisis de la revisión", "Codex · gpt-test"],
                                   ["reviewer", "Revisor", "Copilot · gpt-6-luna"]]
    assert full["folder"] == {"state": "read", "name": "site", "path": "D:\\Projects\\site", "permission": "Can edit"}
    assert es["full"]["folder"]["permission"] == "Puede editar"
    assert en["readOnly"]["permission"] == "Read only" and es["readOnly"]["permission"] == "Solo lectura"
    assert en["gone"]["folder"]["permission"] == "Unavailable" and en["gone"]["ready"] is True       # a folder read as gone is a fact
    # Every measured window of each app, with the age of its own measurement; a window without a figure is left out.
    assert full["quotas"] == [
        ["codex_cli", "Codex", "Five hours: 20 % used (80 % left) · Week: 62 % used (38 % left)", "Measured 3 hours ago: it may be out of date"],
        ["copilot_cli", "Copilot", "Month: 40 % used (60 % left)", "Age unknown: it may be out of date"]]
    assert es["full"]["quotas"][0][3] == "Medida hace 3 horas: puede no estar al día"
    assert es["full"]["quotas"][1][2:] == ["Mes: 40 % usado (queda 60 %)", "Edad desconocida: puede no estar al día"]
    # Criterion 1: the rounds are always said, 0 included, with the most turns.
    assert full["rounds"] == [0, 2, "0 · up to 2 turns"] and es["full"]["rounds"] == [0, 2, "0 · hasta 2 turnos"]
    assert en["roundsText"] == ["0 · up to 2 turns", "1 · up to 4 turns", "5 · up to 12 turns"]
    assert en["rounds"] == [[0, 2], [1, 4], [2, 6], [3, 8], [4, 10], [5, 12], [5, 12], [0, 2], [2, 6]]
    # No folder: the task works in a new one. That is a fact, so it does not wait.
    assert en["none"]["ready"] is True and en["none"]["folder"]["state"] == "none"
    assert en["none"]["folder"]["name"] == "None: a new folder for this task" and en["none"]["folder"]["permission"] == ""
    # Criterion 3: a folder still being read says nothing (no «None», no permission) and the confirmation waits.
    assert en["reading"]["ready"] is False and en["reading"]["pending"] == ["folder"]
    assert en["reading"]["folder"] == {"state": "reading", "name": "", "path": "", "permission": ""}
    # Criterion 4: a folder read that failed is «Unavailable», never a permission, and the confirmation waits.
    for lang, unavailable, invented in (("en", "Unavailable", ("Can edit", "Read only")), ("es", "No disponible", ("Puede editar", "Solo lectura"))):
        unknown = out[lang]["unknown"]
        assert unknown["ready"] is False and unknown["pending"] == ["folder_unknown"], lang
        assert unknown["folder"]["state"] == "unknown" and unknown["folder"]["permission"] == unavailable, lang
        assert not any(word in out[lang]["unknownText"] for word in invented), lang
    # Apps not read yet: no quota at all, and the confirmation waits.
    assert en["unread"]["ready"] is False and en["unread"]["pending"] == ["quota"] and en["unread"]["quotas"] == []
    assert en["unreadNull"] == ["quota"] and en["both"] == ["folder", "quota"]
    # Criterion 2: the same app for author and reviewer is one quota row, and no role is left out.
    assert [role[0] for role in en["sameApp"]["roles"]] == ["author", "analysis", "reviewer"]
    assert en["sameApp"]["roles"][2][2] == "Codex · gpt-other" and [q[0] for q in en["sameApp"]["quotas"]] == ["codex_cli"]
    # The app's own default model is said as such; an app with no measurement is «Not available», never 0 %.
    assert en["defaults"]["roles"][0][2] == "Codex · the app's default model"
    assert en["defaults"]["roles"][2][2] == "Claude · the app's default model"
    assert en["defaults"]["quotas"][1] == ["claude_cli", "Claude", "Not available", "Age unknown: it may be out of date"]
    assert en["defaults"]["ready"] is True                                       # no measurement is a fact, not a wait
    assert en["noRow"][1] == ["antigravity_cli", "Antigravity (agy)", "Not available", "Age unknown: it may be out of date"]
    for lang in (en, es):
        for name in ("full", "defaults", "sameApp"):
            assert not any(ZERO.search(q[2]) for q in lang[name]["quotas"]), name


def test_the_new_texts_sit_with_the_chain_texts_in_both_languages():
    en_texts, es_texts = texts("en"), texts("es")
    new = [key for key in en_texts if key.startswith("new_session.chain_confirm_")]
    assert len(new) >= 12
    for lang, found in (("en", en_texts), ("es", es_texts)):
        keys = list(found)
        assert all(key in keys for key in new), lang
        first = keys.index("new_session.chain_plan_label")
        assert keys[first + 1:first + 1 + len(new)] == new, lang                 # next to the chain's own texts
        assert keys.index("new_session.exec_new_session") > max(keys.index(key) for key in new), lang
    for key in new:
        assert en_texts[key] != es_texts[key], key
        assert sorted(re.findall(r"\{(\w+)\}", en_texts[key])) == sorted(re.findall(r"\{(\w+)\}", es_texts[key])), key
        assert "executor" not in en_texts[key].lower() and "ejecutor" not in es_texts[key].lower(), key
    assert es_texts["new_session.chain_confirm_reread"] == "Volver a leer" and en_texts["new_session.chain_confirm_reread"] == "Read again"
    for name in ("new-session.js", "new-session-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    assert 'helpFor("chat.executor_launch", { scope: "chain-reread" })' in view
    assert 'topic="chat.executor_launch" compact=${true} scope="chain-reread"' in view


# --- the chat --------------------------------------------------------------------------------------------------------

CONFIRM = r"""
  // GUI5-T56: the apps with a measured quota (Codex 3 hours ago; Copilot with no time of measurement and a window without a
  // figure), and the box of a chain's confirmation read as [term, value] pairs.
  const agoIso = (minutes) => new Date(Date.now() - minutes * 60000).toISOString();
  const measured = (row, windows, observedAt) => ({ ...row, checked_at: agoIso(0), quota: { status: "ok", windows, observed_at: observedAt } });
  const chainApps = () => {
    api.connections = [measured(codexRow, [{ window: "weekly", used_percent: 62 }], agoIso(180)),
      measured(copilotRow, [{ window: "five_hour", used_percent: 20 }, { window: "monthly", used_percent: 40 },
        { window: "weekly", used_percent: null }], null)];
    api.executors = options("codex_cli", "copilot_cli");
  };
  const block = (root) => byClass(root, "ns-chain-confirm");
  const facts = (root) => (block(root) ? allByClass(block(root), "ns-answer").map((row) => allElements(row)
    .filter((node) => node.localName === "dt" || node.localName === "dd").map((node) => node.textContent.trim())) : null);
  const blockText = (root) => (block(root) ? plain(block(root)) : "");
  const outside = (node) => (node.nodeType === 3 ? node.data : hasClass(node, "help-block") || hasClass(node, "ns-chain-confirm") ? ""
    : node.childNodes.map(outside).join(" "));
  const choicesText = (root) => allByClass(panel(root), "ns-review-choices").map((node) => node.textContent).join(" ");
  const inside = (parent, node) => Boolean(parent && node) && allElements(parent).includes(node);
  const launchButton = (root) => buttonNamed(root, ES ? "Lanzar revisión" : "Start review");
  const confirmButton = (root) => buttonNamed(root, ES ? "Confirmar" : "Confirm");
  const rereadButton = (root) => buttonNamed(root, ES ? "Volver a leer" : "Read again");
  const gated = () => { let open; const promise = new Promise((resolve) => { open = resolve; }); return { promise, open }; };
  const statusesIn = (node) => (node ? allElements(node).filter((item) => item.getAttribute?.("role") === "status").map((item) => item.textContent) : []);
"""

EXPECTED_QUOTA = [
    ["Cuota de Codex", "Semana: 62 % usado (queda 38 %) · Medida hace 3 horas: puede no estar al día"],
    ["Cuota de Copilot", "Cinco horas: 20 % usado (queda 80 %) · Mes: 40 % usado (queda 60 %) · Edad desconocida: puede no estar al día"],
]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_above_start_review_the_panel_lists_everything_it_covers_and_one_click_posts_once(mode):
    out = scene(CONFIRM + r"""
      chainApps();
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      const root = await open({ lang: "es", mode: __MODE__ });
      await waitGhost(root, "Sí, lo acepto");
      if (__MODE__ === "simple") await openPlus(root);
      click(buttonNamed(root, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "the panel, ready to confirm");
      const before = { facts: facts(root), inPanel: inside(panel(root), block(root)), choices: choicesText(root),
        rest: outside(panel(root)), whole: plain(panel(root)), statuses: statusesIn(block(root)), posts: askPosts().length,
        writes: writesOf().length };
      const button = launchButton(root);
      click(button);
      click(button);
      await waitUntil(() => askPosts().length > 0 && Boolean(line(root)), 5000, "the review line");
      await pause(120);
      console.log(JSON.stringify({ before, posts: askPosts().map((call) => call.body), line: line(root).textContent,
        block: Boolean(block(root)), all: reviewText(root) }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    before = out["before"]
    assert before["posts"] == 0 and before["writes"] == 0 and before["inPanel"] is True
    facts = before["facts"]
    assert facts[:3] == [["Autor", "Codex · gpt-test"], ["Análisis de la revisión", "Codex · gpt-test"], ["Revisor", "Copilot · gpt-6-luna"]]
    assert facts[3][0] == "Carpeta y permiso" and facts[3][1].startswith("site (Puede editar)")
    assert ("D:\\Projects\\Clients\\Example\\site" in facts[3][1]) is (mode == "advanced")   # the path, in advanced mode
    assert facts[4:6] == EXPECTED_QUOTA
    assert facts[6] == ["Vueltas de cambios", "0 · hasta 2 turnos"] and len(facts) == 7
    assert not ZERO.search(json.dumps(facts, ensure_ascii=False)) and before["statuses"] == []
    # Criterion 6: the choice keeps GUI5-T40's rule; only the confirmation box names the models in simple mode.
    assert ("gpt" in before["choices"]) is (mode == "advanced") and ("gpt" in before["rest"]) is (mode == "advanced")
    assert "Copilot" in before["choices"]
    for text in (before["whole"], out["all"]):
        assert "_cli" not in text and "executor" not in text.lower() and "gui-executor" not in text
    # Criterion 5: one click, one POST of the whole chain; no other confirmation inside it.
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}]
    assert out["block"] is False
    assert ("gpt-6-luna" in out["line"]) is (mode == "advanced") and "está revisando…" in out["line"]
    assert "gpt-test" not in out["all"]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_typed_request_shows_the_same_box_before_confirm_with_its_rounds_and_one_enter_posts_once(mode):
    out = scene(CONFIRM + r"""
      chainApps();
      const root = await open({ lang: "es", mode: __MODE__ });   // the launch named no folder: the task works in a new one
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot hasta 2 vueltas");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      await waitGhost(root, "Confirmar");
      const before = { facts: facts(root), inPlan: inside(plan(root), block(root)), plan: plan(root).textContent,
        posts: askPosts().length, writes: writesOf().length, before: allElements(plan(root)).indexOf(block(root))
          < allElements(plan(root)).indexOf(confirmButton(root)) };
      enter(root);
      enter(root);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ before, posts: askPosts().map((call) => call.body), plan: Boolean(plan(root)),
        line: line(root)?.textContent ?? null }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    before = out["before"]
    assert before["posts"] == 0 and before["writes"] == 0 and before["inPlan"] is True and before["before"] is True
    assert before["facts"] == [["Autor", "Codex · gpt-test"], ["Análisis de la revisión", "Codex · gpt-test"],
                               ["Revisor", "Copilot · gpt-6-luna"], ["Carpeta y permiso", "Ninguna: una carpeta nueva para esta tarea"],
                               *EXPECTED_QUOTA, ["Vueltas de cambios", "2 · hasta 6 turnos"]]
    assert "hasta 2 vueltas" in before["plan"] and "hasta 6 turnos" in before["plan"]
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 2}]
    assert out["plan"] is False


@needs_node
def test_while_the_folder_or_the_apps_are_read_a_reopened_chat_cannot_confirm_by_click_text_or_enter():
    out = scene(CONFIRM + r"""
      chainApps();
      workFolder = "f1";
      objective = "Fix the footer and review the links";   // the person asked for a review: the chat reads the apps for its suggestion
      api.folders = [folder("f1", "site", { permission: "write" })];
      const folders = gated();
      let apps = null;
      api.routes["GET /gui/api/project-folders"] = async () => { await folders.promise; return reply({ folders: api.folders }); };
      api.routes["GET /gui/api/connections"] = async () => { if (apps) await apps.promise; return reply({ connections: api.connections }); };
      const root = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)) && Boolean(byClass(root, "ns-decision-reason")), 5000, "the suggestion, with the apps read");
      apps = gated();                                          // from now on the apps and the folder are still on their way
      click(ask(root));
      await waitUntil(() => Boolean(launchButton(root)), 5000, "the panel with the apps read before");
      await pause(60);
      const reading = { disabled: launchButton(root).disabled, statuses: statusesIn(block(root)), text: blockText(root),
        facts: facts(root) };
      click(launchButton(root));
      click(launchButton(root));
      type(root, "sí");
      enter(root);
      type(root, "");
      enter(root);
      await pause(120);
      reading.posts = askPosts().length;
      apps.open();
      await waitUntil(() => !byClass(root, "ns-review-panel") || !statusesIn(panel(root)).some((text) => text.includes("Buscando")), 5000, "the apps");
      await pause(80);
      const appsOnly = { disabled: launchButton(root).disabled, statuses: statusesIn(block(root)) };
      click(launchButton(root));
      await pause(80);
      appsOnly.posts = askPosts().length;
      folders.open();
      await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "both read");
      const bothRead = { facts: facts(root), statuses: statusesIn(block(root)) };
      click(launchButton(root));
      click(launchButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(150);
      console.log(JSON.stringify({ reading, appsOnly, ready: bothRead, posts: askPosts().map((call) => call.body), writes: writesOf().length }));
      render(null, root);
    """)
    reading = out["reading"]
    assert reading["disabled"] is True and reading["posts"] == 0
    assert reading["statuses"] == ["Leyendo la carpeta y la cuota…"]
    for word in ("Ninguna", "Puede editar", "Solo lectura", "No disponible", "Cuota de"):   # nothing is said before it is read
        assert word not in reading["text"], word
    assert [row[0] for row in reading["facts"]] == ["Autor", "Análisis de la revisión", "Revisor", "Vueltas de cambios"]
    assert out["appsOnly"]["disabled"] is True and out["appsOnly"]["posts"] == 0
    assert out["appsOnly"]["statuses"] == ["Leyendo la carpeta y la cuota…"]
    assert out["ready"]["statuses"] == [] and out["ready"]["facts"][3] == ["Carpeta y permiso",
                                                                            "site (Puede editar)D:\\Projects\\Clients\\Example\\site"]
    assert out["ready"]["facts"][4:6] == EXPECTED_QUOTA
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}]
    assert out["writes"] == 1


WORDS = {
    "es": {"yes": "Sí, lo acepto", "ask": "que lo revise Copilot", "confirm": "sí", "button": "Confirmar", "folder": "Carpeta y permiso",
           "unavailable": "No disponible", "invented": ("Puede editar", "Solo lectura"), "read": "site (Solo lectura)"},
    "en": {"yes": "Yes, I accept it", "ask": "have Copilot review it", "confirm": "yes", "button": "Confirm", "folder": "Folder and permission",
           "unavailable": "Unavailable", "invented": ("Can edit", "Read only"), "read": "site (Read only)"},
}


@needs_node
@pytest.mark.parametrize("case,lang", [("error", "es"), ("missing", "en")])
def test_a_folder_that_could_not_be_read_is_unavailable_blocks_the_chain_and_read_again_unblocks_it(case, lang):
    words = WORDS[lang]
    out = scene(CONFIRM + r"""
      chainApps();
      workFolder = "f1";
      const good = [folder("f1", "site", { permission: "read" })];
      if (__CASE__ === "missing") api.folders = [folder("f2", "other", { permission: "write" })];
      else {
        api.folders = good;
        api.routes["GET /gui/api/project-folders"] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      }
      const W = __WORDS__;
      const root = await open({ lang: __LANG__, mode: "simple" });
      await waitGhost(root, W.yes);
      await say(root, W.ask);
      await waitUntil(() => Boolean(confirmButton(root)) && Boolean(rereadButton(root)), 5000, "the line, held");
      await waitGhost(root, W.button);                         // the box means the line: a typed «yes» confirms it, not the result
      const held = { facts: facts(root), text: blockText(root), disabled: confirmButton(root).disabled,
        reread: rereadButton(root).disabled, statuses: statusesIn(block(root)) };
      click(confirmButton(root));
      await say(root, W.confirm);
      enter(root);
      await pause(120);
      held.posts = askPosts().length;
      held.still = Boolean(plan(root));
      delete api.routes["GET /gui/api/project-folders"];
      api.folders = good;
      const before = calls.filter((call) => call.path === "/gui/api/project-folders").length;
      click(rereadButton(root));
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the folder, read again");
      await waitUntil(() => box(root).value === W.confirm, 5000, "the typed answer, still in the box");   // GUI5-T58
      const read = { facts: facts(root), reread: Boolean(rereadButton(root)), statuses: statusesIn(block(root)),
        reads: calls.filter((call) => call.path === "/gui/api/project-folders").length - before, writes: writesOf().length };
      click(confirmButton(root));
      click(confirmButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ held, read, posts: askPosts().map((call) => call.body) }));
      render(null, root);
    """.replace("__CASE__", json.dumps(case)).replace("__LANG__", json.dumps(lang))
       .replace("__WORDS__", json.dumps(words, ensure_ascii=False)))
    held = out["held"]
    folder_row = [row for row in held["facts"] if row[0] == words["folder"]]
    assert folder_row == [[words["folder"], words["unavailable"]]]
    assert not any(word in held["text"] for word in words["invented"])
    assert held["disabled"] is True and held["reread"] is False and held["posts"] == 0 and held["still"] is True
    assert len(held["statuses"]) == 1 and held["statuses"][0]                  # one line says why it waits
    read = out["read"]
    assert [row for row in read["facts"] if row[0] == words["folder"]] == [[words["folder"], words["read"]]]
    assert read["reread"] is False and read["statuses"] == [] and read["reads"] == 1 and read["writes"] == 0
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}]


@needs_node
def test_after_a_failed_folder_read_the_follow_up_still_asks_and_its_folder_row_invents_no_permission():
    out = scene(CONFIRM + r"""
      chainApps();
      workFolder = "f1";
      api.routes["GET /gui/api/project-folders"] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      const root = await open({ lang: "es", mode: "simple" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "arregla el título");
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "the confirmation of the follow-up");
      await pause(60);
      const followCard = byClass(root, "ns-confirm");
      const rows = allByClass(followCard, "ns-answer").map((row) => allElements(row)
        .filter((node) => node.localName === "dt" || node.localName === "dd").map((node) => node.textContent.trim()));
      console.log(JSON.stringify({ rows, reasons: Boolean(byClass(followCard, "ns-confirm-reasons")), launches: launches().length,
        approve: Boolean(buttonNamed(root, "Aprobar y lanzar")) }));
      render(null, root);
    """)
    assert [row for row in out["rows"] if row[0] == "Carpeta"] == [["Carpeta", "No disponible"]]
    assert out["reasons"] is True and out["approve"] is True and out["launches"] == 0       # it still asks, as before


# --- geometry --------------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_the_confirmation_box_fits_at_390_pixels_and_its_controls_keep_44_pixels(tmp_path):
    markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-review"><section class="ns-review-panel" aria-label="Revisión por otra app">
      <div class="ns-chain-plan"><p role="status">Antigravity (agy) revisa en solo lectura. Después Codex lee la revisión, te la resume
      y tú decides. Puede gastar hasta 12 turnos, uno por paso.</p>
      <div class="ns-chain-confirm" role="group" aria-label="Lo que cubre esta confirmación"><dl class="ns-answers">
      <div class="ns-answer"><dt>Autor</dt><dd>Codex · gpt-6-sol-with-a-very-long-model-name-that-has-to-wrap-inside</dd></div>
      <div class="ns-answer"><dt>Análisis de la revisión</dt><dd>Codex · el modelo predeterminado de la app</dd></div>
      <div class="ns-answer"><dt>Revisor</dt><dd>Antigravity (agy) · gemini-pro-orchestrator-g1-pro-extra-long-model-name</dd></div>
      <div class="ns-answer"><dt>Carpeta y permiso</dt><dd title="D:\\Projects\\Clients\\Example\\site">a-folder-with-a-long-name (Puede editar)<span
        class="ns-folder-path">D:\\Projects\\Clients\\Example\\a-very-long-folder-name-that-must-wrap-at-390-pixels\\site</span></dd></div>
      <div class="ns-answer"><dt>Cuota de Antigravity (agy)</dt><dd>Cinco horas: 20 % usado (queda 80 %) · Semana: 62 % usado (queda 38 %)
        · Mes: 40 % usado (queda 60 %) · Medida hace 3 horas: puede no estar al día</dd></div>
      <div class="ns-answer"><dt>Vueltas de cambios</dt><dd>5 · hasta 12 turnos</dd></div></dl>
      <p class="ns-chain-confirm-status" role="status">No se pudo leer la carpeta, así que no se sabe su permiso. Podrás confirmar cuando se lea.</p>
      <div class="ns-review-actions"><button class="btn secondary">Volver a leer</button></div></div>
      <div class="ns-review-actions"><button class="btn" disabled>Confirmar</button><button class="btn secondary">Cancelar</button></div>
      </div></section></div></div></div></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-chain-confirm");
      cases.push(await evaluate(`(() => {{
        const review = document.querySelector('.ns-review');
        const box = document.querySelector('.ns-chain-confirm');
        const buttons = [...review.querySelectorAll('button')];
        const parts = [...box.querySelectorAll('dl, div, dt, dd, p, span')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
          reviewOverflow: review.scrollWidth - review.clientWidth, boxOverflow: box.scrollWidth - box.clientWidth,
          partOverflow: Math.max(...parts.map(p => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map(p => p.getBoundingClientRect().right - box.getBoundingClientRect().right)),
          minHeight: Math.min(...buttons.map(b => b.getBoundingClientRect().height)),
          minWidth: Math.min(...buttons.map(b => b.getBoundingClientRect().width)), buttons: buttons.length }};
      }})()`));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)[0]
    assert measured["pageOverflow"] <= 0 and measured["reviewOverflow"] <= 0 and measured["boxOverflow"] <= 0
    assert measured["partOverflow"] <= 0 and measured["outside"] <= 0.5
    assert measured["buttons"] == 3 and measured["minHeight"] >= 44 and measured["minWidth"] >= 44

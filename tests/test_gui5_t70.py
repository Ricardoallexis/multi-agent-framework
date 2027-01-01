# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T70: the confirmation of a review is seen, is understood and names things the same way.

The review panel and «Confirm this launch» open in view with the focus on their title, never on the button that launches,
and give the focus back when they close. Each quota window has its own line, with the ones the chosen model uses marked.
The box says who can edit, a paused app is not told as one that is turned off, the round of a chain is a line of the chat
and not a message of the person, each app has one name, and what is still being read is named. The network and the clock
are fakes, except in the Edge test, which opens the real page on a fake world. Another Edge test measures the quota notes."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import subprocess
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from edge_gate import EDGE, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.executors import antigravity
from multiagent.gui import STATIC_DIR
from multiagent.services.quota_groups import models_quota
from test_executor_services import RESULT, codex_out, copilot_out
from test_orq_t71b import GUI_LAUNCH, make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72b import ask_rounds
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END, run_edge
from tests.test_gui5_t36 import SERIALIZE
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t68 import AUTHOR, _detector, _plans, live, slow_chat  # noqa: F401
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import NODE, needs_node, run_folder_scene
from tests.test_orq_t73b import chat

JS = STATIC_DIR / "js"
CSS = STATIC_DIR / "new-session.css"

# The focus of a browser in the fake DOM: a disabled control takes none, and a removed node gives it back to the page.
FOCUS = r"""
  const proto = Object.getPrototypeOf(document.createElement("div"));
  const scrolled = [];
  const holds = (node, wanted) => { for (let at = wanted; at; at = at.parentNode) if (at === node) return true; return false; };
  document.activeElement = document.body;
  proto.focus = function focus() { if (!this.disabled) document.activeElement = this; };
  proto.scrollIntoView = function scrollIntoView() { scrolled.push(this.getAttribute("class") || ""); };
  const removeChild = proto.removeChild;
  proto.removeChild = function remove(child) {
    if (holds(child, document.activeElement)) document.activeElement = document.body;
    return removeChild.call(this, child);
  };
  let shownRoot = null;
  document.getElementById = (id) => (shownRoot ? byId(shownRoot, id) || null : null);
  document.querySelector = (selector) => (shownRoot ? byClass(shownRoot, selector.replace(".", "")) || null : null);
  const at = () => { const node = document.activeElement;
    return { tag: node.localName, text: node.textContent.trim(), id: node.id, cls: node.getAttribute("class") || "" }; };
  const inView = (name) => scrolled.some((item) => item.split(" ").includes(name));
"""


# --- C10: in view, with the focus on the title -----------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("mode", ["advanced", "simple"])
def test_the_review_panel_opens_in_view_with_the_focus_on_its_title_and_gives_it_back(mode):
    out = chat(FOCUS + r"""
      twoApps();
      const root = shownRoot = await open({ lang: "es", mode: __MODE__ });
      await waitGhost(root, "Sí, lo acepto");
      if (__MODE__ === "simple") await openPlus(root);
      click(buttonNamed(root, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "the panel");
      const opened = { ...at(), inPanel: inside(panel(root), document.activeElement), view: inView("ns-review-title") };
      click(radio(root, "review-app", "copilot_cli"));
      await pause(80);
      const stays = at().text;
      click(buttonNamed(panel(root), "Cancelar"));
      await waitUntil(() => !panel(root), 5000, "the panel closed");
      await pause(200);
      console.log(JSON.stringify({ opened, stays, closed: at(), posts: askPosts().length }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["opened"]["text"] == "Revisión por otra app" and out["opened"]["tag"] == "h4", out["opened"]
    assert out["opened"]["inPanel"] is True and out["opened"]["view"] is True
    assert out["stays"] == "Revisión por otra app"                        # a choice in the panel moves nothing
    if mode == "advanced":
        assert out["closed"]["text"] == "Pedir revisión a otra app"
    else:
        assert out["closed"]["cls"] == "ns-plus"
    assert out["posts"] == 0


@needs_node
def test_confirm_this_launch_opens_on_its_title_and_edit_goes_back_to_the_box():
    out = chat(FOCUS + r"""
      twoApps();
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      const root = shownRoot = await open({ lang: "es", mode: "advanced" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "arregla el título");
      await waitUntil(() => Boolean(card(root)), 5000, "the card");
      await pause(200);
      const opened = { ...at(), inCard: inside(card(root), document.activeElement), view: inView("ns-confirm-title") };
      click(buttonNamed(card(root), "Editar"));
      await waitUntil(() => !card(root), 5000, "the card closed");
      await pause(200);
      console.log(JSON.stringify({ opened, closed: at(), text: box(root).value, launches: launches().length }));
      render(null, root);
    """)
    assert out["opened"]["text"] == "Confirma este lanzamiento" and out["opened"]["tag"] in ("h3", "h4"), out["opened"]
    assert out["opened"]["inCard"] is True and out["opened"]["view"] is True
    assert out["closed"]["id"] == "ns-composer-input" and out["text"] == "arregla el título" and out["launches"] == 0


@needs_node
def test_a_typed_review_is_brought_into_view_and_enter_still_confirms_from_the_box():
    out = chat(FOCUS + r"""
      twoApps();
      const root = shownRoot = await open({ lang: "es", mode: "simple" });
      await waitGhost(root, "Sí, lo acepto");
      box(root).focus();
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      await pause(200);
      const shown = { at: at().id, view: inView("ns-chain-plan") };
      enter(root);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      console.log(JSON.stringify({ shown, posts: askPosts().length }));
      render(null, root);
    """)
    assert out["shown"] == {"at": "ns-composer-input", "view": True}
    assert out["posts"] >= 1


@needs_node
def test_a_launch_that_fails_does_not_take_the_focus_from_who_writes_in_the_box():
    """The panel comes back when the POST fails before creating anything: the person may be writing by then."""
    out = slow_chat(FOCUS + r"""
      twoApps();
      hold = gated();
      answers = () => reply({ detail: { code: "invalid_state", message: "Server refusal", details: { reason: "executor_unavailable" } } }, 409);
      const root = shownRoot = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => launchButton(root)?.disabled === false, 5000, "the panel, ready");
      click(launchButton(root));
      await waitUntil(() => approvedPosts().length === 1 && !panel(root), 5000, "the approved POST");
      await pause(80);
      box(root).focus();
      type(root, "mientras tanto");
      const before = scrolled.length;
      hold.open();
      await waitUntil(() => Boolean(panel(root)), 5000, "the panel again");
      await pause(200);
      console.log(JSON.stringify({ at: at().id, text: box(root).value, moved: scrolled.length - before }));
      render(null, root);
    """)
    assert out == {"at": "ns-composer-input", "text": "mientras tanto", "moved": 0}


@needs_node
@pytest.mark.parametrize("person", ["waits", "scrolls"])
def test_the_end_of_the_read_brings_the_title_back_only_if_the_person_did_not_scroll(person):
    out = chat(FOCUS + r"""
      twoApps();
      let top = 70;
      proto.getBoundingClientRect = () => ({ top, left: 0, right: 100, bottom: top + 20, width: 100, height: 20 });
      const root = shownRoot = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      const held = gated();
      const rows = { connections: api.connections };
      api.routes["GET /gui/api/connections"] = async () => { await held.promise; return reply(rows); };
      click(ask(root));
      await waitUntil(() => inView("ns-review-title"), 5000, "the title in view");
      const opened = scrolled.length;
      if (__PERSON__ === "scrolls") top = -300;
      held.open();
      await waitUntil(() => launchButton(root)?.disabled === false, 5000, "the panel, read");
      await pause(200);
      console.log(JSON.stringify({ opened, again: scrolled.length - opened, at: at().text }));
      render(null, root);
    """.replace("__PERSON__", json.dumps(person)))
    assert out == {"opened": 1, "again": 1 if person == "waits" else 0, "at": "Revisión por otra app"}


# --- C11 and C17b: the quota, one line per window ---------------------------------------------------------------------

@needs_node
def test_each_quota_window_has_its_line_and_the_ones_of_the_chosen_model_are_marked():
    windows = [{"window": window, "group": group, "used_percent": used} for window, group, used in (
        ("five_hour", "Gemini Models", 20), ("weekly", "Gemini Models", 30), ("five_hour", "Claude and GPT models", 40),
        ("weekly", "Claude and GPT models", 50), ("model_weekly", "Gemini 4 Argon", 60))]
    # USO-T20: which windows count for each model is said by the server, for the models that the list of the app names.
    by_model = models_quota({"id": "antigravity_cli", "quota": {"windows": windows}},
                            ["gemini-4-argon-high", "gemini-3-pro", "gpt-oss-120b", "claude-opus-5", "other-1"])
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const { relativeTime } = await import(__MODEL__.replace("new-session-model.js", "session-text.js"));
      const NOW = Date.parse("2026-12-14T12:00:00Z");
      const windows = __WINDOWS__, model_quota = __BY_MODEL__;
      const rows = { connections: [
        { id: "antigravity_cli", quota: { observed_at: new Date(NOW - 60000).toISOString(), windows }, model_quota },
        { id: "codex_cli", quota: { observed_at: null, windows: [{ window: "five_hour", used_percent: 5 }, { window: "weekly", used_percent: 6 }] } },
        { id: "claude_cli" }] };
      const quotas = (author, reviewer) => m.chainConfirmSummary({ author, reviewer, rounds: 0, folder: null, connections: rows,
        now: NOW, since: relativeTime }).quotas.map((item) => ({ app: item.appId, lines: item.lines, age: item.age }));
      const agyWith = (model) => quotas({ executorId: "codex_cli", model: "gpt-test", name: "Codex" },
        { executorId: "antigravity_cli", model, name: "Antigravity (agy)" });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = { gemini: agyWith("gemini-4-argon-high"), gpt: agyWith("gpt-oss-120b"), unknown: agyWith("other-1"), none: agyWith(""),
          both: quotas({ executorId: "antigravity_cli", model: "gemini-3-pro", name: "Antigravity (agy)" },
            { executorId: "antigravity_cli", model: "claude-opus-5", name: "Antigravity (agy)" }),
          missing: quotas({ executorId: "claude_cli", model: "", name: "Claude" }, { executorId: "claude_cli", model: "x", name: "Claude" }),
          card: m.quotaWindowLines({ quota: { windows }, model_quota }, ["claude-opus-5"]), empty: m.quotaWindowLines(null, ["gpt-test"]) };
      }
      console.log(JSON.stringify(result));
    """.replace("__WINDOWS__", json.dumps(windows)).replace("__BY_MODEL__", json.dumps(by_model)))
    for lang, mark in (("en", " · used by the chosen model"), ("es", " · la usa el modelo elegido")):
        found = out[lang]
        marked = {name: [line.endswith(mark) for line in rows[-1]["lines"]] for name, rows in found.items()
                  if name in ("gemini", "gpt", "unknown", "none", "both")}
        assert marked["gemini"] == [True, True, False, False, True], lang
        assert marked["gpt"] == [False, False, True, True, False], lang
        assert marked["unknown"] == marked["none"] == [False] * 5, lang      # not known: nothing is marked
        assert marked["both"] == [True, True, True, True, False], lang
        assert [line.endswith(mark) for line in found["card"]] == [False, False, True, True, False], lang
        assert found["gemini"][0]["app"] == "codex_cli" and len(found["gemini"][0]["lines"]) == 2
        assert not any(mark in line for line in found["gemini"][0]["lines"])  # one bag for every model: nothing to tell apart
        assert len(found["empty"]) == 1
    assert out["es"]["gemini"][1]["lines"][0] == "Modelos de Gemini · Cinco horas: 20 % usado (queda 80 %) · la usa el modelo elegido"
    # C17b: «Not available» is the whole idea; no age is told for a figure nobody has.
    assert out["en"]["missing"] == [{"app": "claude_cli", "lines": ["Not available"], "age": ""}]
    assert out["es"]["missing"] == [{"app": "claude_cli", "lines": ["No disponible"], "age": ""}]


@needs_node
def test_the_marked_windows_are_the_ones_the_agy_adapter_checks_for_that_model():
    """The page and ``antigravity.applicable_limits`` agree on every model the adapter can place, whatever windows come."""
    groups = [("five_hour", "Gemini Models"), ("model_weekly", "Gemini 4 Argon"), ("weekly", "Claude and GPT models"),
              ("model_weekly", "Claude Opus 5"), ("weekly", "Gemini Models"), ("five_hour", "Claude and GPT models"),
              ("model_weekly", "Gemini 4")]
    models = ["gemini-4-argon", "gemini-4-argon-high", "gemini-4-argonaut", "gemini-3-pro", "claude-opus-5", "claude-opus-55",
              "gpt-oss-120b", *antigravity._MODEL_ROW_ALIASES]
    rows = [SimpleNamespace(window=window, name=name) for window, name in groups]
    windows = [{"window": window, "group": name, "used_percent": None if index == 2 else index}
               for index, (window, name) in enumerate(groups)]              # one without a figure keeps its place
    windows.insert(1, dict(windows[0]))                                        # and so does a repeated one
    rows.insert(1, rows[0])
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const row = { quota: { windows: __WINDOWS__ }, model_quota: __BY_MODEL__ };
      const mark = " · used by the chosen model";
      console.log(JSON.stringify(Object.fromEntries(__MODELS__.map((model) => [model,
        m.quotaWindowLines(row, [model]).map((line) => line.endsWith(mark))]))));
    """.replace("__WINDOWS__", json.dumps(windows)).replace("__MODELS__", json.dumps(models))
       .replace("__BY_MODEL__", json.dumps(models_quota({"id": "antigravity_cli", "quota": {"windows": windows}}, models))))
    for model in models:
        chosen = antigravity.applicable_limits(rows, model)
        assert out[model] == [any(row is item for item in chosen) for row in rows], model


@needs_node
def test_the_box_and_the_launch_card_draw_one_line_per_window():
    out = chat(r"""
      api.connections = [measured(codexRow, [{ window: "five_hour", used_percent: 91 }, { window: "weekly", used_percent: 62 }], agoIso(5)), copilotRow];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es", mode: "simple" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      const quota = facts(root).filter((row) => row[0].startsWith("Cuota de"));
      click(buttonNamed(plan(root), "Cancelar"));
      await say(root, "arregla el título");
      await waitUntil(() => Boolean(card(root)), 5000, "the card");
      const cardQuota = allByClass(card(root), "ns-answer").map((row) => allElements(row)
        .filter((node) => node.localName === "dt" || node.localName === "dd").map((node) => node.textContent.trim()))
        .filter((row) => row[0] === "Cuota");
      console.log(JSON.stringify({ quota, cardQuota }));
      render(null, root);
    """)
    lines = ["Cinco horas: 91 % usado (queda 9 %)", "Semana: 62 % usado (queda 38 %)"]
    assert out["quota"] == [["Cuota de Codex", *lines, "Medida hace 5 minutos"], ["Cuota de Copilot", "No disponible"]]
    assert [row[1:] for row in out["cardQuota"]] == [lines]


@needs_node
def test_what_is_still_being_read_is_the_only_thing_the_waiting_line_names():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = [["folder"], ["quota"], ["settings"], ["folder", "quota"], ["quota", "settings_unknown"], ["folder", "quota", "settings"]]
          .map((pending) => m.chainReadingText(pending));
      }
      console.log(JSON.stringify(result));
    """)
    assert out["es"] == ["Leyendo la carpeta…", "Leyendo la cuota…", "Leyendo los ajustes del aviso de cuota…", "Leyendo la carpeta y la cuota…",
                         "Leyendo la cuota…", "Leyendo la carpeta, la cuota y los ajustes del aviso de cuota…"]
    assert out["en"][:4] == ["Reading the folder…", "Reading the quota…", "Reading the quota warning settings…",
                             "Reading the folder and the quota…"]


# --- C12: who can edit, and when --------------------------------------------------------------------------------------

@needs_node
def test_the_box_says_who_can_edit_and_that_no_round_edits_nothing():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const site = { id: "f1", name: "site", path: "D:\\site", permission: "write", available: true };
      const of = (rounds, folder) => m.chainConfirmSummary({ author: { executorId: "codex_cli", name: "Codex" },
        reviewer: { executorId: "codex_cli", model: "gpt-other", name: "Codex" }, rounds, folder, connections: { connections: [] } }).editsText;
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = { zero: of(0, site), zeroReading: of(0, undefined), write: of(2, site), own: of(1, null), read: of(2, { ...site, permission: "read" }),
          reading: of(2, undefined), unknown: of(2, { ...site, unknown: true }), gone: of(2, { ...site, available: false }) };
      }
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert es["zero"] == es["zeroReading"] == "Con 0 vueltas, esta revisión no edita nada."
    assert en["zero"] == "With 0 rounds, this review edits nothing."
    assert es["write"] == es["own"] == "Solo el autor (Codex) puede editar, y solo si la revisión pide cambios. El revisor no edita nada."
    assert es["read"] == "Nadie edita: la carpeta es de solo lectura." and en["read"] == "Nobody edits: the folder is read-only."
    for found in (en, es):
        assert found["reading"] == found["unknown"] == found["gone"] == ""      # nothing is said about a permission nobody read


@needs_node
def test_the_panel_shows_that_a_review_without_rounds_edits_nothing_next_to_the_rounds():
    out = chat(r"""
      twoApps();
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      const root = await open({ lang: "es", mode: "advanced" });
      await waitGhost(root, "Sí, lo acepto");
      click(ask(root));
      await waitUntil(() => Boolean(launchButton(root)) && !launchButton(root).disabled, 5000, "the panel");
      const edits = byClass(block(root), "ns-chain-confirm-edits")?.textContent ?? null;
      click(buttonNamed(panel(root), "Cancelar"));
      await say(root, "que lo revise Copilot hasta 2 vueltas");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      console.log(JSON.stringify({ edits, typed: byClass(block(root), "ns-chain-confirm-edits")?.textContent ?? null }));
      render(null, root);
    """)
    assert out["edits"] == "Con 0 vueltas, esta revisión no edita nada."
    assert out["typed"].startswith("Solo el autor (Codex) puede editar")


# --- C13: a paused app is not one that is turned off ------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_a_paused_app_is_told_as_paused_by_the_panel_and_by_a_typed_request(lang):
    out = chat(r"""
      const mine = { ...codexRow };
      const single = [{ executor_id: "codex_cli", available: true, efforts: [], models: ["gpt-test"] }];
      const paused = { id: "copilot_cli", enabled: true, available: false, reason: "quota_paused", paused_until: null };
      const off = { id: "copilot_cli", enabled: false, available: false, reason: "disabled" };
      const see = async (row) => {
        api.connections = [mine, row];
        api.executors = single;
        const root = await open({ lang: __LANG__, mode: "advanced" });
        await waitGhost(root, __ES__ ? "Sí, lo acepto" : "Yes, I accept it");
        click(ask(root));
        await waitUntil(() => Boolean(byClass(root, "ns-review-none")), 5000, "the line of the panel");
        const byPanel = byClass(root, "ns-review-none").textContent;
        await say(root, __ES__ ? "que lo revise Copilot" : "have Copilot review it");
        await pause(150);
        const typed = byClass(root, "ns-review-none").textContent;
        render(null, root);
        return { byPanel, typed };
      };
      const result = { paused: await see(paused), off: await see(off) };
      api.connections = [mine, paused, agyRow];
      api.executors = [...single, ...options("antigravity_cli")];
      const root = await open({ lang: __LANG__, mode: "advanced" });
      await waitGhost(root, __ES__ ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, __ES__ ? "que lo revise Copilot" : "have Copilot review it");
      await waitUntil(() => Boolean(note(root)), 5000, "the line about the paused app");
      result.other = note(root).textContent;
      console.log(JSON.stringify({ ...result, posts: askPosts().length }));
      render(null, root);
    """, lang)
    paused, turn_on = {"es": ("Copilot está en pausa ahora.", "activa Copilot"),
                       "en": ("Copilot is paused now.", "turn on Copilot")}[lang]
    for text in out["paused"].values():
        assert text.startswith(paused) and turn_on not in text, text
    for text in out["off"].values():
        assert turn_on in text and paused not in text, text
    assert out["other"].startswith(paused) and "Antigravity" in out["other"]
    assert out["posts"] == 0


@needs_node
@pytest.mark.parametrize("left, usable", [(12, True), (8, True), (0, False)])
def test_an_app_with_little_quota_is_paused_only_when_it_cannot_be_asked(agy, left, usable):  # noqa: F811
    """With less than 15 % or 10 % left agy only warns: it can still review, so it is not told as paused."""
    agy.services.connections.detector = _detector
    agy.services.usage.plans = _plans(left)
    rows = agy.client.get("/gui/api/connections", headers=agy.auth).json()
    row = next(item for item in rows["connections"] if item["id"] == "antigravity_cli")
    assert row["enabled"] is True and row["available"] is usable, row
    assert row["reason"] == (None if usable else "quota_below_pause_floor")
    assert (row.get("warning") or {}).get("reason") == {12: "quota_below_launch_floor", 8: "quota_below_pause_floor"}.get(left)
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { buildModelPicker } = await import(__MODEL__.replace("new-session-model.js", "model-picker-model.js"));
      const row = __ROW__;
      console.log(JSON.stringify({ paused: m.connectionPaused(row), offered: buildModelPicker({ connections: [row] }).executors.map((item) => item.id),
        warned: m.connectionPaused({ ...row, available: false, limit: null, reason: "quota_below_launch_floor" }) }));
    """.replace("__ROW__", json.dumps(row)))
    assert out == {"paused": not usable, "offered": ["antigravity_cli"] if usable else [], "warned": False}


# --- C14: the round of a chain is a line of the chat ------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_the_round_of_a_chain_is_translated_and_is_not_drawn_as_the_persons_message(lang):
    out = chat(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", round: 1, rounds: 2, analysis_task_id: ANALYSIS, analysis_result: analysisOf("needs_changes") });
      const stored = "Round 1 of 2, confirmed by the person at 10:30 (event 5)";
      api.routes["GET " + STATUS_PATH] = () => { const status = statusNow(); return reply({ ...status,
        latest_result: { ...status.latest_result, attempt: 2 }, turns: [
          { by: "person", text: "Build it" }, { by: "app", attempt: 1, summary: "First answer", outcome: "submitted" },
          { by: "person", text: stored }, { by: "app", attempt: 2, summary: "Fix done", outcome: "submitted" },
        ] }); };
      const root = await open({ lang: __LANG__, mode: "simple" });
      await waitUntil(() => Boolean(byClass(root, "ns-round-note")), 5000, "the line of the round");
      const node = byClass(root, "ns-round-note");
      console.log(JSON.stringify({ text: node.textContent, user: hasClass(node, "ns-user"),
        users: allByClass(root, "ns-user").map((item) => item.textContent), all: byClass(root, "ns-thread").textContent.includes(stored) }));
      render(null, root);
    """, lang)
    assert out["text"] == {"es": "Vuelta 1 de 2 de cambios. La confirmaste a las 10:30.",
                           "en": "Round 1 of 2 of changes. You confirmed it at 10:30."}[lang]
    assert out["user"] is False and len(out["users"]) == 1 and out["users"][0].endswith("Build it") and out["all"] is False


@needs_node
def test_the_sentence_the_service_writes_for_a_round_is_the_one_the_page_reads(world, monkeypatch):  # noqa: F811
    """Both ends together: a change of the sentence in review_chain.py that the page does not follow fails here."""
    author = make_author(world)
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if "-review-" in task_id:
            verdict = "needs_changes" if task_id.endswith("-review-1") else "ready"
            world.fake_cli.set("copilot", stdout=copilot_out({**RESULT, "verdict": verdict}))
        else:
            world.fake_cli.set("codex", stdout=codex_out({**RESULT, "verdict": "ready"}))
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)
    assert ask_rounds(world, author, 2).status_code == 200
    status = world.client.get(f"{GUI_LAUNCH}/{author}", headers=world.auth).json()
    said = [turn["text"] for turn in status["turns"] if turn["by"] == "person"]
    assert status["chain"]["round"] == 1 and len(said) == 2, said
    at = datetime.fromisoformat(status["chain"]["plan"]["confirmed_at"].replace("Z", "+00:00")).astimezone().strftime("%H:%M")
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      console.log(JSON.stringify(__SAID__.map((text) => m.chainRoundText(text))));
    """.replace("__SAID__", json.dumps(said)))
    assert out == ["", f"Round 1 of 2 of changes. You confirmed it at {at}."]


@needs_node
def test_a_person_who_writes_that_sentence_in_a_chat_without_a_chain_keeps_the_message():
    out = chat(r"""
      twoApps();
      const typed = "Round 1 of 2, confirmed by the person at 10:30 (event 5)";
      api.routes["GET " + STATUS_PATH] = () => { const status = statusNow(); return reply({ ...status, chain: null,
        latest_result: { ...status.latest_result, attempt: 2 }, turns: [
          { by: "person", text: "Build it" }, { by: "app", attempt: 1, summary: "First answer", outcome: "submitted" },
          { by: "person", text: typed }, { by: "app", attempt: 2, summary: "Fix done", outcome: "submitted" },
        ] }); };
      const root = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => allByClass(root, "ns-user").length === 2, 5000, "the two messages");
      console.log(JSON.stringify({ last: allByClass(root, "ns-user")[1].textContent.endsWith(typed), note: Boolean(byClass(root, "ns-round-note")) }));
      render(null, root);
    """)
    assert out == {"last": True, "note": False}


@needs_node
def test_only_the_sentence_of_the_chain_is_read_as_a_round():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      console.log(JSON.stringify(["Round 2 of 3, confirmed by the person at 09:05 (event 12)", "Round 2 of 3, confirmed by the person at 09:05 (event 12) and more",
        "Please do Round 2 of 3, confirmed by the person at 09:05 (event 12)", "Round 2 of 3", "", null].map((text) => m.chainRoundText(text))));
    """)
    assert out == ["Round 2 of 3 of changes. You confirmed it at 09:05.", "", "", "", "", ""]


# --- C16: one name per app, one word per thing ------------------------------------------------------------------------

@needs_node
def test_agy_has_one_name_in_the_whole_chat():
    out = chat(r"""
      threeApps();
      reviewerState = "running";
      review = { task_id: REVIEWER, state: "running", executor_id: "antigravity_cli", verdict: null };
      chain = chainOf({ step: "reviewing" });
      chain.plan = { ...chain.plan, reviewer: { ...chain.plan.reviewer, executor_id: "antigravity_cli" } };
      const status = reviewerStatus;
      api.routes["GET " + REVIEWER_PATH] = () => { const data = status(); data.request.executor_id = "antigravity_cli";
        data.task.routings = data.task.routings.map((item) => ({ ...item, executor_id: "antigravity_cli" })); return reply(data); };
      const root = await open({ lang: "es", mode: "simple" });
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      click(byClass(root, "ns-chat-context-toggle"));
      await waitUntil(() => allByClass(root, "ns-chat-context-app").length === 2, 5000, "the context card");
      console.log(JSON.stringify({ line: line(root).textContent, now: byClass(root, "ns-chat-context-now").textContent,
        context: allByClass(root, "ns-chat-context-app").map((node) => node.textContent) }));
      render(null, root);
    """)
    assert out["line"].startswith("Antigravity está revisando…")     # USO-T19: the app, not its command
    assert out["now"] == "Trabaja ahora: Antigravity" and "Antigravity" in out["context"]


def test_the_words_of_the_chat_are_the_words_of_settings():
    en, es = texts("en"), texts("es")
    assert en["new_session.report.title"] == "App report" and es["new_session.report.title"] == "Informe de la app"
    assert not [key for key, text in es.items() if re.search(r"\bcupos?\b", text, re.I)]
    for key in ("new_session.chain_quota_whole_chain", "new_session.chain_quota_accepted", "new_session.chain_quota_scope_note"):
        assert "lo que Antigravity haga después en esta misma revisión" in es[key], key
        assert "what Antigravity does later in this same review" in en[key], key
    for found, words in ((en, r"\bchain\b|\bagy\b"), (es, r"\bcadena\b|\bagy\b")):
        assert not [key for key in found if key.startswith("new_session.chain_") and re.search(words, found[key], re.I)]
    for key in en:
        assert sorted(re.findall(r"\{(\w+)\}", en[key])) == sorted(re.findall(r"\{(\w+)\}", es[key])), key


@needs_node
def test_the_limits_chip_names_the_windows_and_groups_as_the_rest_of_the_page():
    out = run_model(r"""
      const m = await import(__MODEL__.replace("new-session-model.js", "limits-chip-model.js"));
      const q = await import(__MODEL__.replace("new-session-model.js", "quota-text.js"));
      const { setLanguage } = await import(__I18N__);
      setLanguage("es");
      const windows = [{ window: "five_hour", group: "Gemini Models", used_percent: 20 }, { window: "weekly", group: "Gemini Models", used_percent: 30 },
        { window: "model_weekly", group: "Claude and GPT models", used_percent: 40 }, { window: "monthly", group: "", used_percent: 50 }];
      const row = m.appLimitRows({ connections: [{ id: "antigravity_cli", quota: { windows } }] })[0];
      const aria = row.bars.map((bar) => m.barAria(row, bar));
      const lines = q.formatQuotaLines({ windows }, { remaining: true });
      console.log(JSON.stringify({ aria, lines, group: q.groupLabel("Gemini Models"), model: q.groupLabel("Gemini 4 Argon") }));
    """)
    assert out["aria"] == ["Antigravity, Modelos de Gemini, Cinco horas: 20 % usado", "Antigravity, Modelos de Gemini, Semana: 30 % usado",
                           "Antigravity, Modelos de Claude y GPT, Semana por modelo: 40 % usado", "Antigravity, Mes: 50 % usado"]
    assert out["group"] == "Modelos de Gemini" and out["model"] == "Gemini 4 Argon"
    for name in ("Cinco horas", "Semana por modelo", "Mes"):
        assert any(name in line for line in out["lines"]), name
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert '<div class="quota-group">${groupLabel(bar.group)}</div>' in chip


# --- C17: Enter while the apps are read -------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("held", ["executors", "connections"])
def test_enter_while_the_apps_are_read_says_so_once_and_keeps_the_text(held):
    out = run_folder_scene(EXECUTOR + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      let open;
      const wait = new Promise((resolve) => { open = resolve; });
      if (__HELD__ === "executors") api.routes["GET /gui/api/composer/executors"] = async () => { await wait; return reply({ executors: api.executors }); };
      else api.routes["GET /gui/api/connections"] = async () => { await wait; return reply({ connections: api.connections }); };
      const root = await mount("es");
      const early = () => byClass(root, "ns-early-send")?.textContent ?? null;
      type(root, "Escribe un resumen");
      await pause(200);
      const before = early();
      enter(root);
      enter(root);
      await pause(200);
      const told = { text: early(), role: byClass(root, "ns-early-send")?.getAttribute("role") ?? null, box: box(root).value, posts: launches().length };
      open();
      await waitUntil(() => early() === null, 5000, "the apps, read");
      await settle(root);
      const read = { box: box(root).value, posts: launches().length };
      enter(root);
      await waitUntil(() => launches().length > 0, 5000, "the launch");
      console.log(JSON.stringify({ before, told, read, sent: launches()[0].body.objective ?? launches()[0].body }));
      render(null, root);
    """.replace("__HELD__", json.dumps(held)))
    assert out["before"] is None
    assert out["told"] == {"text": "Todavía se leen tus apps, así que no se envió nada. Tu texto sigue aquí: pulsa Enter otra vez en un momento.",
                           "role": "status", "box": "Escribe un resumen", "posts": 0}
    assert out["read"] == {"box": "Escribe un resumen", "posts": 0}       # nothing is sent by itself later
    assert "Escribe un resumen" in json.dumps(out["sent"], ensure_ascii=False)


# --- the second review: C14b, C15b and the removed folder -------------------------------------------------------------

@needs_node
def test_what_is_left_never_rounds_up_over_the_ten_or_the_fifteen():
    out = run_model(r"""
      const q = await import(__MODEL__.replace("new-session-model.js", "quota-text.js"));
      const c = await import(__MODEL__.replace("new-session-model.js", "limits-chip-model.js"));
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const row = (used) => ({ id: "antigravity_cli", quota: { windows: [{ window: "weekly", used_percent: used }] } });
      const used = [90.04, 90, 89.96, 85.04, 85, 84.96, 50.04, 99.96, 100, 0];
      console.log(JSON.stringify({ left: used.map((value) => q.leftPercent(value)),
        line: q.formatQuotaLines(row(90.04).quota, { remaining: true })[0], chip: c.appLimitRows({ connections: [row(90.04)] })[0].remaining,
        short: m.executorQuotaShort(row(85.04)).text }));
    """)
    assert out["left"] == [9.9, 10, 10, 14.9, 15, 15, 50, 0, 0, 100]
    assert "(9.9 % left)" in out["line"] and out["chip"] == 9.9 and "(14.9 % left)" in out["short"]


@needs_node
@needs_edge
def test_the_two_quota_notes_of_a_review_wrap_on_a_phone(tmp_path):
    markup = chat(SERIALIZE + r"""
      threeApps();
      policy = "accept_on_confirm"; scope = "whole_chain";
      const root = await open({ lang: "es", mode: "simple" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await waitUntil(() => Boolean(quotaNote(root)) && Boolean(scopeNote(root)), 5000, "both notes");
      console.log(JSON.stringify(toHtml(root)));
      render(null, root);
    """)
    sheets = "".join(re.findall(r'<link rel="stylesheet"[^>]*>', (STATIC_DIR / "index.html").read_text(encoding="utf-8")))
    page = tmp_path / "notes.html"
    page.write_text('<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                    f'{sheets}</head><body><main class="content">{markup}</main></body></html>', encoding="utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return "text/css" if str(path).endswith(".css") else super().guess_type(path)

        def translate_path(self, path):
            return str(page) if path == "/notes.html" else super().translate_path(path.removeprefix("/gui/static"))

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        [seen] = run_edge(r"""
          await resize(390, 844);
          await send("Page.navigate", { url: "__URL__" });
          for (let i = 0; !(await evaluate(`location.href === "__URL__" && document.readyState === "complete" && __STYLES_IN__`)); i++) {
            if (i > 1200) throw new Error("the page did not load");
            await new Promise((resolve) => setTimeout(resolve, 25));
          }
          cases.push(await evaluate(`({ page: document.documentElement.scrollWidth,
            notes: [...document.querySelectorAll(".ns-chain-quota-note, .ns-chain-scope-note")].map((note) => {
              const range = document.createRange(), box = note.getBoundingClientRect();
              range.selectNodeContents(note);
              return { left: box.left, right: box.right, inner: note.scrollWidth - note.clientWidth, lines: range.getClientRects().length };
            }) })`));
        """.replace("__URL__", f"http://127.0.0.1:{server.server_port}/notes.html").replace("__STYLES_IN__", STYLES_IN_JS), tmp_path)
    finally:
        server.shutdown()
        server.server_close()
    assert seen["page"] <= 390 and len(seen["notes"]) == 2, seen
    for note in seen["notes"]:
        assert 0 <= note["left"] and note["right"] <= 390 and note["inner"] <= 0 and note["lines"] > 1, seen


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_the_card_of_a_follow_up_says_that_its_folder_is_no_longer_in_the_list(lang):
    out = chat(r"""
      twoApps();
      workFolder = "f1";
      const see = async () => {
        const root = await open({ lang: __LANG__, mode: "simple" });
        await waitUntil(() => box(root) && !box(root).disabled, 5000, "the box");
        if (box(root).value) await write(root, "");          // UX-T34: the text of the card that was left open the first time
        await waitGhost(root, __ES__ ? "Sí, lo acepto" : "Yes, I accept it");
        await say(root, __ES__ ? "arregla el título" : "fix the title");
        await waitUntil(() => Boolean(card(root)), 5000, "the card");
        const found = reasons(root);
        render(null, root);
        return found;
      };
      api.folders = [];
      const removed = await see();
      api.routes["GET /gui/api/project-folders"] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      console.log(JSON.stringify({ removed, failed: await see(), launches: launches().length }));
    """, lang)
    removed, failed = {"es": ("La tarea puede editar archivos en su carpeta, que ya no está en tu lista.", "que no se pudo leer"),
                       "en": ("The task can edit files in its folder, which is no longer in your list.", "which could not be read")}[lang]
    assert out["removed"] == [removed] and failed in out["failed"][0] and out["launches"] == 0      # it still asks


def test_the_new_texts_sit_next_to_their_kin_in_both_languages():
    en, es = texts("en"), texts("es")
    assert list(en) == list(es)
    after = {"confirm_reason_write_removed": "confirm_reason_write_unread", "review_none_paused": "review_none_app",
             "decision_app_paused": "decision_app_unavailable", "chain_confirm_quota_model": "chain_confirm_quota",
             "chain_confirm_edits_none": "chain_confirm_rounds_value", "chain_confirm_edits_read": "chain_confirm_edits_none",
             "chain_confirm_edits_author": "chain_confirm_edits_read", "chain_confirm_reading_folder": "chain_confirm_reading",
             "chain_confirm_reading_quota": "chain_confirm_reading_folder", "chain_confirm_reading_settings": "chain_confirm_reading_quota",
             "chain_round_turn": "chain_applying", "send_too_early": "send_and_launch"}
    for found in (en, es):
        keys = list(found)
        for key, before in after.items():
            assert keys.index("new_session." + key) == keys.index("new_session." + before) + 1, key
    for key in after:
        assert en["new_session." + key] != es["new_session." + key], key
    for name in ("new-session.js", "new-session-model.js", "limits-chip.js", "limits-chip-model.js", "quota-text.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name


# --- the real page ----------------------------------------------------------------------------------------------------

def _low_codex():
    """Codex near its limit, so its follow-up asks first, and agy with room in both of its groups."""
    now = datetime.now(timezone.utc)
    source = {"kind": "test", "observed_at": (now - timedelta(minutes=5)).isoformat()}
    week = (now + timedelta(days=3)).isoformat()
    groups = [{"window": name, "group": group, "used_percent": 20, "resets_at": week}
              for group in ("Gemini Models", "Claude and GPT models") for name in ("weekly", "five_hour")]
    return {"generated_at": now.isoformat(), "apps": [
        {"app": "codex", "status": "ok", "windows": [{"window": "weekly", "used_percent": 95, "resets_at": week}], "source": source},
        {"app": "antigravity", "status": "ok", "windows": groups, "source": source}]}


@needs_node
@needs_edge
@pytest.mark.parametrize("width, height", [(390, 844), (1280, 800)])
def test_on_the_real_page_both_confirmations_are_seen_with_the_focus_on_their_title(agy, live, tmp_path, width, height):  # noqa: F811
    server = live()
    agy.services.usage.plans = _low_codex
    measure = r"""((title, box) => {
        const node = document.querySelector(title);
        const rect = node?.getBoundingClientRect();
        const hit = rect && document.elementFromPoint(rect.x + 8, rect.y + rect.height / 2);
        const all = [...(document.querySelector(box)?.querySelectorAll("button, label.ns-executor-choice") || [])]
          .map((item) => item.getBoundingClientRect()).filter((item) => item.width > 0);
        const parts = [...(document.querySelector(box)?.querySelectorAll("p, dd, dt, li, h3, h4") || [])];
        return { focused: document.activeElement === node, seen: Boolean(hit && (hit === node || node.contains(hit))),
          top: rect?.top ?? null, overflow: document.documentElement.scrollWidth - innerWidth,
          right: Math.max(...parts.map((item) => item.getBoundingClientRect().right)) - innerWidth,
          high: Math.min(...all.map((item) => item.height)), wide: Math.min(...all.map((item) => item.width)), count: all.length };
      })"""
    body = f"""
      const until = async (expression, label) => {{
        for (let tries = 0; tries < 400; tries += 1) {{
          if (await evaluate(`Boolean(${{expression}})`)) return;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }}
        throw new Error("Timed out waiting for " + label + ": " + await evaluate("document.body.innerText"));
      }};
      const button = (scope, name) => `[...document.querySelectorAll(${{JSON.stringify(scope + " button")}})].find((node) => node.innerText.trim() === ${{JSON.stringify(name)}} && !node.disabled)`;
      const press = async (key, code) => {{
        await send("Input.dispatchKeyEvent", {{ type: "keyDown", key, code: key, windowsVirtualKeyCode: code, text: key === "Enter" ? "\\r" : undefined }});
        await send("Input.dispatchKeyEvent", {{ type: "keyUp", key, code: key, windowsVirtualKeyCode: code }});
      }};
      await resize({width}, {height});
      await send("Page.addScriptToEvaluateOnNewDocument", {{ source: `try {{ localStorage.setItem("multiagent.gui.language", "es"); }} catch (_) {{}}` }});
      await send("Page.navigate", {{ url: {json.dumps(f"http://127.0.0.1:{server.port}/gui/#token={agy.token}&approval={server.code}")} }});
      await until(`document.querySelector("#ns-composer-input")`, "the page");
      await evaluate(`location.hash = "#new/exec/{AUTHOR}"`);
      await until(`document.querySelector("#ns-composer-input")?.getAttribute("placeholder") === "Sí, lo acepto"`, "the chat");
      await evaluate(`document.querySelector(".ns-plus").click()`);
      await until(button(".ns-plus-menu", "Pedir revisión a otra app"), "the entry of the menu");
      await evaluate(button(".ns-plus-menu", "Pedir revisión a otra app") + ".click()");
      await until(button(".ns-review-panel", "Lanzar revisión"), "the panel");
      await new Promise((resolve) => setTimeout(resolve, 200));
      cases.push(await evaluate({json.dumps(measure)} + `(".ns-review-title", ".ns-review-panel")`));
      await evaluate(button(".ns-review-panel", "Cancelar") + ".click()");
      await until(`!document.querySelector(".ns-review-panel")`, "the panel closed");
      await new Promise((resolve) => setTimeout(resolve, 200));
      cases.push(await evaluate(`document.activeElement.className`));
      await evaluate(`document.querySelector("#ns-composer-input").focus()`);
      await send("Input.insertText", {{ text: "arregla el pie" }});
      await until(`document.querySelector("#ns-composer-input").value === "arregla el pie"`, "the text");
      await press("Enter", 13);
      await until(`document.querySelector(".ns-confirm")`, "the card");
      await new Promise((resolve) => setTimeout(resolve, 200));
      cases.push(await evaluate({json.dumps(measure)} + `(".ns-confirm-title", ".ns-confirm")`));
      await evaluate(button(".ns-confirm", "Editar") + ".click()");
      await until(`!document.querySelector(".ns-confirm")`, "the card closed");
      await new Promise((resolve) => setTimeout(resolve, 200));
      cases.push(await evaluate(`document.activeElement.id`));
    """
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"), str(CSS), str(EDGE),
         str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    panel, back, card, box = json.loads(done.stdout)
    for seen in (panel, card):
        assert seen["focused"] is True and seen["seen"] is True and 0 <= seen["top"] < height, seen
        assert seen["overflow"] <= 0 and seen["right"] <= 0.5, seen
        assert seen["count"] >= 2 and seen["high"] >= 44 and seen["wide"] >= 44, seen
    assert back == "ns-plus" and box == "ns-composer-input"
    assert len(agy.fake_agy.runs()) == 0

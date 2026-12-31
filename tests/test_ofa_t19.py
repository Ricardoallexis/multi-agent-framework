# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T19: inside an office the person chooses which app or model does the work, and starts it with one click.

The page of «New session» is drawn in Node on a small DOM, against a double of the server (``DOUBLE``) or the real server with an
app that is a double. No app and no model is called."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.services.quota_groups import models_quota
from test_ofa_t17 import AREAS, BAKERY, FAKE, JS, KIT, OFFICE, REAL, REQUEST, SCENE, RealOffice, flow, needs_node, node, run_page

START_CODE = "synthetic-start-code"
CODEX = {"id": "codex_cli", "kind": "app", "enabled": True, "available": True, "selectable": True, "models": ["gpt-6"]}
CLAUDE = {**CODEX, "id": "claude_cli", "models": []}
COPILOT = {**CODEX, "id": "copilot_cli", "models": ["gpt-6-luna", "gpt-6"]}
# Antigravity, with a quota for the Gemini models and another for the others, as the server measured them.
def agy(gemini: float, others: float = 80) -> dict:
    left = max(gemini, others)      # USO-T20: the app warns when no group has more than this; each model has its own
    floor = "quota_below_pause_floor" if left < 10 else "quota_below_launch_floor"
    row = {**CODEX, "id": "antigravity_cli", "models": ["gemini-4-argon", "claude-opus-5-5"], "warning": {"reason": floor, "remaining_percent": left, "resets_at": None} if left < 15 else None,
           "quota": {"launch_floor_remaining_percent": 15, "pause_floor_remaining_percent": 10,
                     "windows": [{"window": window, "group": group, "used_percent": 100 - value, "resets_at": None}
                                 for group, value in (("Gemini Models", gemini), ("Claude and GPT models", others)) for window in ("five_hour", "weekly")]}}
    return {**row, "model_quota": models_quota(row, row["models"])}      # USO-T20: what the server says of each model


OLLAMA = {"id": "ollama", "kind": "local", "enabled": True, "available": True, "selectable": True}
GEMINI = {"id": "gemini", "kind": "cloud", "enabled": True, "available": True, "selectable": True}

# The double of what an office asks the server about who does the work. `W` is what each test changes; `levels`: the privacy of each
# area; `allowed` and `own`: the permission of the office and of one area.
DOUBLE = r"""
  const W = { options: [], levels: {}, allowed: true, own: {}, models: ["local_default"], steps: null, support: { supported: true, step_id: "write_draft", reason: "" },
    slow: {}, fail: {}, ...__WORLD__ };
  const basic = answer;
  const refuse = (status, code, details = {}) => reply({ detail: { code, message: "raw server text", details } }, status);
  const levelOf = (id) => (id in W.levels ? W.levels[id] : "non_sensitive");
  const privacy = () => ({ office: office.id, local_only: false, cloud: { allowed: W.allowed, source: "person" }, note: [], areas: office.areas.map(({ id }) => {
    const allowed = id in W.own ? W.own[id] : W.allowed;
    return { id, data_class: levelOf(id), cloud: { allowed, source: id in W.own ? "person" : "default" }, cloud_effective: levelOf(id) === "non_sensitive" && allowed }; }) });
  // `apps`: why one app cannot work in the folder of the program, whatever its permission.
  const supportOf = (bundle, app) => { const area = privacy().areas.find((item) => bundle.endsWith("__" + item.id));
    const reason = !area.data_class ? "level_required" : area.data_class !== "non_sensitive" ? "area_protected" : area.cloud_effective ? "" : "permission_required";
    if (W.apps?.[app] && ["", "permission_required"].includes(reason)) return { supported: false, step_id: W.support.step_id, reason: W.apps[app] };
    return reason ? { supported: false, step_id: W.support.step_id, reason } : W.support; };
  const stepOf = (mode) => ({ step_id: W.support.step_id, status: mode === "human_guided" ? "human_guided" : "selected", model: mode === "human_guided" ? null : W.models[0], model_options: W.models,
    profile_id: "default", profile_options: [], level_options: [], mode_options: [], effort_options: ["low", "medium", "high"], effort: "medium" });
  const serve = (call) => {
    const { method, path, body } = call, url = path.split("?")[0], query = new URLSearchParams(path.split("?")[1] || "");
    if (url === "/gui/api/composer/options") return reply({ options: W.options });
    if (url.endsWith("/privacy")) return reply(privacy());
    if (url === "/gui/api/runs/preview") return W.preview_error ? refuse(409, "invalid_state")
      : reply({ steps: [], missing_inputs: [], empty_optional_inputs: [], routing: { steps: W.steps ? W.steps(body) : [stepOf(body.execution_mode)],
          catalog_models: [{ id: "local_default", provider: "ollama" }, { id: "gemini-4", provider: "gemini" }] } });
    if (url === "/gui/api/app-step/support") return reply(supportOf(query.get("bundle"), query.get("executor_id")));
    if (url === "/gui/api/runs" && method === "POST") return reply({ id: "run-1" });
    if (url === "/gui/api/runs" && W.runs) return reply(W.runs);
    if (url === "/gui/api/runs/run-1") return reply({ id: "run-1", status: "waiting_human", bundle: "bakery__menu", waiting: { reason: "execute_step", step_id: W.support.step_id, attempt: 1 } });
    if (url === "/gui/api/runs/run-1/app-step" && method === "POST") return body.approval_id ? reply({ reason: "", needs_info: false })
      : refuse(409, "invalid_state", { reason: "user_click_required", cause: "executor_launch_click", approval_id: "ap-app", sha256: "f2" });
    if (url.endsWith("/cloud-request")) { W.asked = body; return reply({ approval_id: "ap-ok", sha256: "f1" }); }
    if (url.endsWith("/challenge")) return reply({ code: "once", sha256: url.includes("ap-ok") ? "f1" : "f2", expires_in: 60 });
    if (url.endsWith("/decision")) return reply({});
    if (url.endsWith("/cloud")) { if (W.asked.area) W.own[W.asked.area] = true; else W.allowed = true; return reply(privacy()); }
    return basic(call);
  };
  answer = async (call) => {
    const wait = Object.keys(W.slow).find((part) => call.path.includes(part) && call.method === (W.slow[part].method || call.method));
    if (wait) await W.slow[wait].until;
    const wrong = Object.keys(W.fail).find((part) => call.path.includes(part) && call.method === (W.fail[part].method || call.method));
    if (wrong) { if (W.fail[wrong].network) throw new TypeError("down"); return refuse(W.fail[wrong].status || 409, W.fail[wrong].code || "invalid_state", W.fail[wrong].details || {}); }
    return serve(call);
  };
"""

STEPS = r"""
  const chip = () => byId("ns-who-trigger");
  const whoName = () => words(chip()).trim();
  const menu = () => byId("ns-who-popover");
  const opened = () => chip().getAttribute("aria-expanded") === "true";
  const optionsIn = () => allByClass("ns-auto-option", menu());
  const rows = () => Object.fromEntries(optionsIn().map((item) => [words(allElements(item).find((part) => part.localName === "strong")),
    { off: Boolean(item.disabled), on: item.getAttribute("aria-pressed") === "true", why: allElements(item).filter((part) => part.localName === "small").map(words).join("") }]));
  const choose = async (name) => {
    if (!opened()) { click(chip()); await pause(); }
    click(optionsIn().find((item) => allElements(item).some((part) => part.localName === "strong" && words(part) === name)));
    await waitUntil(() => whoName().startsWith(name), 5000, "the choice " + name + ": " + whoName());
  };
  const line = () => (byId("ns-blockers") ? words(byId("ns-blockers")) : "");
  const startButton = () => named("Empezar") || named("Start");
  const canStart = () => waitUntil(() => Boolean(startButton()) && !startButton().disabled, 5000, "it can start: " + (summary() ? words(summary()) : said().join(" | ")));
  // Without animation frames Preact runs the effects of a render 100 ms later: the summary is read again only then.
  const settled = async () => { await pause(140); await waitUntil(() => Boolean(summary()) && !/Viendo|Checking|Preparando|Wait/.test(line()), 5000, "the summary settles: " + line()); await pause(60); };
  const buttons = () => allElements(summary()).filter((item) => ["button", "a"].includes(item.localName) && hasClass(item, "btn")).map((item) => words(item).trim() + (item.disabled ? " (off)" : ""));
  const stay = () => windowListeners.get("hashchange")?.clear();
  const sent = () => calls.filter((call) => call.method === "POST" && !call.path.includes("/preview")).map((call) => call.path.replace("/gui/api/", ""));
  const wants = async (text, name = "Menú") => { await open(); click(area(name)); await send(text); await ready(); await settled(); };
  const tickLocal = async (value) => { const node = allElements(summary()).find((item) => item.localName === "input" && item.type === "checkbox"); node.checked = value; node.emit("change", { target: node, currentTarget: node }); await pause(80); };
"""


def kit(steps: str, office: dict = BAKERY, **world) -> dict:
    """The chat of an office with the double of the server. `world` changes `W`; the names are the ones of DOUBLE."""
    return run_page(SCENE + FAKE + DOUBLE + KIT + STEPS + steps + "\n  render(null, root);\n", OFFICE=office, WORLD=world)


# --- who can do it: the rows, before any page ----------------------------------------------------------------------------

ROWS = r"""
  const privacy = (data_class, cloud_effective = true) => ({ areas: [{ id: "menu", data_class, cloud: { allowed: cloud_effective, source: "default" }, cloud_effective }] });
  const app = (id, more = {}) => ({ id, kind: "app", enabled: true, available: true, selectable: true, models: ["one", "two"], ...more });
  const off = (reason) => ({ available: false, selectable: false, reason });
  const local = { id: "ollama", kind: "local", enabled: true, available: true, selectable: true }, gemini = { ...local, id: "gemini", kind: "cloud" };
  const at = (options, more = {}) => o.whoRows({ options: { options }, privacy: privacy("non_sensitive"), areaId: "menu", areaName: "Menú", ...more });
  const why = (rows) => Object.fromEntries(rows.map((row) => [row.id, row.usable ? "" : row.why]));
"""


@needs_node
def test_every_row_is_there_and_one_that_cannot_work_says_why():
    out = node(ROWS + """
      const all = {};
      for (const lang of ["es", "en"]) {
        i.setLanguage(lang);
        const rows = at([app("codex_cli", off("consent_required")), app("claude_cli", off("executor_unavailable")), app("copilot_cli", off("detection_timed_out")),
          app("antigravity_cli", { ...off("disabled"), enabled: false })]);
        all[lang] = { why: why(rows), names: rows.map((row) => row.label), links: rows.map((row) => row.link) };
      }
      const copilot = at([app("copilot_cli", { models: ["a", "b"] })]).find((row) => row.id === "copilot_cli");
      console.log(JSON.stringify({ ...all, copilot: [o.whoOf(copilot), at([app("copilot_cli", { models: [] })]).find((row) => row.id === "copilot_cli").usable],
        codex: o.whoOf(at([app("codex_cli")]).find((row) => row.id === "codex_cli")) }));
    """)
    es, en = out["es"], out["en"]
    assert es["why"]["codex_cli"] == "Todavía no se ha buscado." and es["why"]["claude_cli"] == "Todavía no está lista."
    assert es["why"]["copilot_cli"] == "No respondió al comprobarla." and es["why"]["antigravity_cli"]
    assert en["why"]["codex_cli"] == "Nobody has looked for it yet." or en["why"]["codex_cli"]
    assert es["why"]["hand"] == en["why"]["hand"] == "" and set(es["links"]) == {"apps", ""}
    assert not [text for text in [*es["why"].values(), *en["why"].values()] if "_" in text]           # never a code
    assert out["copilot"] == [{"id": "copilot_cli", "model": "a"}, False]       # Copilot only starts with a model
    assert out["codex"] == {"id": "codex_cli", "model": ""}                      # the other apps use their own


@needs_node
@pytest.mark.parametrize("level, words, hand", [("sensitive", "no salen a una app", True), ("restricted", "no salen a una app", False),
                                                (None, "todavía no tiene nivel", True)])
def test_a_protected_area_turns_the_apps_off_whatever_its_permission_says(level, words, hand):
    out = node(ROWS + f"""
      i.setLanguage("es");
      const rows = at([app("codex_cli")], {{ privacy: privacy({json.dumps(level)}, true) }});
      console.log(JSON.stringify({{ why: why(rows), link: rows.find((row) => row.id === "codex_cli").link, first: o.firstWho(rows, true) }}));
    """)
    assert words in out["why"]["codex_cli"] and "Menú" in out["why"]["codex_cli"] and out["link"] == "privacy"
    assert (out["why"]["hand"] == "") is hand                  # by hand the text also leaves an area that is «only on this computer»
    assert hand or out["why"]["hand"] == "Menú es Solo local: aquí solo trabaja un modelo de este equipo."      # no app is in it, so none is named
    assert out["first"] is None                                # nobody is ready, and nothing is lowered to make it so


@needs_node
def test_a_missing_permission_does_not_turn_an_app_off():
    out = node(ROWS + """
      const rows = at([app("codex_cli")], { privacy: privacy("non_sensitive", false) });
      console.log(JSON.stringify([rows.find((row) => row.id === "codex_cli").usable, o.firstWho(rows, true).id]));
    """)
    assert out == [True, "codex_cli"]                          # the summary asks for it


@needs_node
def test_who_is_chosen_before_the_person_says_anything():
    out = node(ROWS + """
      const first = (options, more, ready = true) => o.firstWho(at(options, more), ready)?.id || "";
      console.log(JSON.stringify({ local: first([local, app("codex_cli")]), one: first([app("codex_cli"), app("claude_cli", off("consent_required"))]),
        two: first([app("codex_cli"), app("claude_cli")]), none: first([]), unread: first([app("codex_cli")], {}, false), internet: first([gemini]),
        test_mode: first([], { mock: true }), test_mode_app: first([app("codex_cli")], { mock: true }) }));
    """)
    assert out == {"local": "model", "one": "codex_cli", "two": "", "none": "", "unread": "", "internet": "model", "test_mode": "model", "test_mode_app": "codex_cli"}


@needs_node
def test_a_connected_model_of_the_internet_does_not_make_a_local_job_ready():
    out = node(ROWS + """
      const routing = (...steps) => ({ catalog_models: [{ id: "local_default", provider: "ollama" }, { id: "gemini-4", provider: "gemini" }], steps });
      const place = (options, plan, more = {}) => o.modelPlace({ options: { options }, privacy: privacy("non_sensitive"), areaId: "menu", routing: plan, ...more });
      const one = (model, model_options = []) => ({ step_id: "a", status: "selected", model, model_options });
      console.log(JSON.stringify({ local_job: place([gemini], routing(one("local_default"))), its_own: place([gemini], routing(one("gemini-4"))), local: place([gemini, local], routing(one("local_default"))),
        either: place([gemini, local], routing(one(null, ["local_default", "gemini-4"]))), kept: place([gemini, local], routing(one(null, ["local_default", "gemini-4"])), { localOnly: true }),
        unread: place([gemini], null), no_permission: place([gemini], null, { privacy: privacy("non_sensitive", false) }), nobody: place([], null),
        without_model: place([], routing({ step_id: "f", function: "copy", status: "function" })), unknown: place([gemini], routing(one(null))),
        takes_over: place([gemini, local], routing({ ...one("local_default"), fallback_model: "gemini-4" })), takes_over_off: place([local], routing({ ...one("local_default"), fallback_model: "gemini-4" })),
        takes_over_kept: place([gemini, local], routing({ ...one("local_default"), fallback_model: "gemini-4" }), { localOnly: true }) }));
    """)
    assert out == {"local_job": "", "its_own": "internet", "local": "local", "either": "internet", "kept": "local", "unread": "internet", "no_permission": "",
                   "nobody": "", "without_model": "fixed", "unknown": "internet",
                   "takes_over": "internet", "takes_over_off": "local", "takes_over_kept": "local"}       # who takes over gets the request too


# --- the box says who does it --------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("hash_, mode", [("#new/office/bakery", "simple"), ("#new/office/bakery/menu", "simple"), ("#new/office/bakery", "advanced")])
def test_choosing_an_app_shows_it_in_the_box_and_starts_nothing(hash_, mode):
    out = kit(f"""
      const saved = [];
      window.localStorage.setItem = storage.setItem = (key, value) => saved.push([key, value]);
      await open({1 if hash_.endswith("menu") else 2}, {json.dumps(hash_)}, {{ mode: {json.dumps(mode)} }});
      await waitUntil(() => !whoName().startsWith("Viendo"), 5000, "who can do it");
      const before = whoName();
      saved.length = 0;
      click(chip()); await pause();
      const shown = rows(), auto = Boolean(byClass("ns-who-auto", menu()));
      await choose("Codex"); await pause();
      console.log(JSON.stringify({{ before, shown, auto, after: whoName(), open: opened(), focus: document.activeElement === chip(), sent: sent(), saved: saved.map(([key]) => key).filter((key) => /mode|executor/.test(key)),
        described: Boolean(chip().getAttribute("aria-describedby")), limits: menu() !== null }}));
    """, options=[CODEX, CLAUDE])
    assert out["before"] == "Elige quién lo hace"                # two apps are ready: the person decides
    assert list(out["shown"]) == ["Texto de ejemplo", "Codex", "Claude", "Hacerlo a mano"] or {"Codex", "Claude", "Hacerlo a mano"} <= set(out["shown"])
    assert not any(row["on"] for row in out["shown"].values())
    assert out["after"] == "Codex" and out["open"] is False and out["focus"] is True and out["described"] is True
    assert out["sent"] == [] and out["saved"] == [] and out["auto"] is False


@needs_node
def test_a_choice_of_the_person_is_kept_and_advanced_still_sets_the_automatic_model():
    out = kit("""
      await open(2, "#new/office/bakery", { mode: "advanced" });
      await waitUntil(() => whoName() === "Codex", 5000, "the only app");
      await choose("Texto de ejemplo");
      click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      click(chip()); await pause();
      const shown = Boolean(byClass("ns-who-auto", menu())), efforts = byClass("ns-auto-efforts", menu()).childNodes.length;
      click(named("Alto") || byClass("ns-auto-efforts", menu()).childNodes[2]); await pause(100); await settled();
      const effort = posts("/gui/api/runs/preview").at(-1).body.routing_preferences;
      click(byClass("switch", menu())); await pause(100); await settled();
      const off = posts("/gui/api/runs/preview").at(-1).body.routing_preferences;
      await send("sin sal"); await settled();
      console.log(JSON.stringify({ shown, efforts, effort, off, who: whoName(), select: Boolean(byId("ns-mode")), routing: Boolean(byClass("ns-routing")) }));
    """, options=[CODEX])
    assert out["shown"] is True and out["efforts"] >= 3 and out["who"] == "Texto de ejemplo"
    assert out["effort"] == {"write_draft": {"effort": "high"}} and out["off"] == {}
    assert out["select"] is True and out["routing"] is True


@needs_node
def test_touching_a_protected_area_turns_the_apps_off_and_another_one_on():
    out = kit("""
      await open();
      await waitUntil(() => whoName() === "Codex", 5000, "the only app");
      click(area("Pedidos")); await pause(80);
      const off = [rows().Codex, whoName()];
      click(area("Menú")); await pause(80);
      console.log(JSON.stringify({ off, on: [rows().Codex, whoName()] }));
    """, options=[CODEX], levels={"orders": "sensitive"})
    assert out["off"][0]["off"] is True and "Pedidos" in out["off"][0]["why"] and out["off"][1] == "Texto de ejemplo"
    assert out["on"][0]["off"] is False and out["on"][1] == "Codex"


@needs_node
def test_who_could_not_be_read_says_so_and_can_be_checked_again():
    out = kit("""
      W.fail["composer/options"] = {};
      await open();
      await pause(80);
      click(chip()); await pause();
      const failed = [words(menu()).includes("No se pudieron comprobar tus apps y modelos."), Boolean(named("Comprobar otra vez")), whoName()];
      W.fail = {};
      click(named("Comprobar otra vez"));
      await waitUntil(() => whoName() === "Codex", 5000, "read again");
      console.log(JSON.stringify({ failed, off: rows().Codex.off }));
    """, options=[CODEX])
    assert out["failed"][:2] == [True, True] and out["off"] is False


@needs_node
def test_an_app_whose_limit_ended_while_the_page_was_open_can_be_chosen_when_the_menu_opens():
    out = kit("""
      await open();
      await waitUntil(() => rows().Codex?.off === true, 5000, "Codex at its limit");
      W.options = [{ ...W.options[0], available: true, selectable: true, reason: "" }];
      click(chip());
      await waitUntil(() => rows().Codex?.off === false, 5000, "Codex again");
      const still = opened();
      W.fail["composer/options"] = { network: true };                   // a silent reading that fails keeps what was known
      click(chip()); await pause(); click(chip()); await pause(80);
      console.log(JSON.stringify({ still, off: rows().Codex.off, failed: words(menu()).includes("No se pudieron comprobar tus apps y modelos.") }));
    """, options=[{**CODEX, "available": False, "selectable": False, "reason": "quota_paused"}])
    assert out == {"still": True, "off": False, "failed": False}


@needs_node
def test_the_first_reading_of_an_office_also_waits_for_the_quota_being_read():
    out = kit("""
      const served = answer; let first = true;
      answer = (call) => { if (!first || !call.path.includes("composer/options")) return served(call);
        first = false; return reply({ options: [{ ...W.options[0], available: false, selectable: false, reason: "quota_paused" }], quota_renewing: true }); };
      await open();
      await waitUntil(() => whoName() === "Codex" && rows().Codex?.off !== true, 9000, "Codex with no click: " + whoName());
      console.log(JSON.stringify(calls.filter((call) => call.path.includes("composer/options")).length));
    """, options=[CODEX])
    assert out >= 2


# --- never ready together with a reason ----------------------------------------------------------------------------------

READY_WORDS = ["Todo listo", "Listo para", "Ready to", "All set", "Everything is ready"]


@needs_node
@pytest.mark.parametrize("world, before, words, ways", [
    ({"options": [CODEX], "allowed": False}, "", "¿Permitirlo en esta oficina?", ["Permitir en esta oficina", "Ahora no", "Cambiar"]),
    ({"options": [CODEX], "support": {"supported": False, "step_id": "write_draft", "reason": "step_not_supported"}}, "", "Una app no puede hacer este trabajo de Menú.",
     ["Empezar (off)", "Cambiar quién lo hace", "Cambiar"]),
    ({"options": [CODEX], "support": {"supported": False, "step_id": "write_draft", "reason": "area_too_long"}}, "", "demasiado largas", ["Empezar (off)", "Cambiar quién lo hace", "Cambiar"]),
    ({"options": [CODEX], "fail": {"app-step/support": {"network": True}}}, "", "No se pudo comprobar si Codex puede hacerlo.", ["Empezar (off)", "Comprobar otra vez", "Cambiar"]),
    ({"options": [CODEX], "fail": {"app-step/support": {"code": "bundle_scan_pending"}}}, "", "revisión de seguridad", None),
    ({"options": [CODEX, CLAUDE]}, "", "Elige quién lo hace.", ["Elige quién lo hace", "Cambiar"]),
    ({"options": [CODEX]}, 'type("y queso"); await pause(60);', "Envía o borra lo que escribiste.", ["Empezar (off)", "Cambiar"]),
    ({"options": [CODEX], "preview_error": True}, "", "", ["Empezar (off)", "Cambiar"]),
    ({"options": [], "mock": False}, "", "No hay ninguna app ni modelo listos.", None),
    ({"options": [CODEX], "levels": {"menu": None}, "mock": False}, "", "Menú todavía no tiene nivel de privacidad.", ["Elige quién lo hace", "Abrir Privacidad", "Cambiar"]),
    ({"options": [CODEX], "levels": {"menu": "sensitive"}, "mock": False}, "", "En Menú, tus datos no salen a una app.", ["Elige quién lo hace", "Abrir Privacidad", "Cambiar"]),
    ({"options": [CODEX], "levels": {"menu": "restricted"}, "mock": False}, "", "En Menú, tus datos no salen a una app.", ["Elige quién lo hace", "Abrir Privacidad", "Cambiar"]),
    ({"options": [OLLAMA], "mock": False}, "", "Marca la casilla para seguir.", ["Empezar (off)", "Cambiar"]),
])
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_page_never_says_ready_while_something_prevents_starting(world, before, words, ways, mode):
    mock = world.get("mock", True)
    out = kit(f"""
      const openIt = open;
      await openIt(2, "#new/office/bakery", {{ mode: {json.dumps(mode)}, mock: {json.dumps(mock)} }});
      click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      {before}
      const all = () => words(root) + " " + allElements(root).map((item) => item.getAttribute?.("aria-label") || "").join(" ");
      stay();
      if (startButton()) click(startButton());
      await pause(120);
      console.log(JSON.stringify({{ text: all(), summary: words(summary()), line: line(), buttons: buttons(), runs: posts("/gui/api/runs").length }}));
    """, **{key: value for key, value in world.items() if key != "mock"})
    assert not [said for said in READY_WORDS if said in out["text"]], out["text"]
    assert words in out["summary"], out["summary"]
    assert out["runs"] == 0
    if ways is not None:
        assert out["buttons"] == ways


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_missing_local_model_is_not_said_next_to_ready(mode):
    # In test mode the example needs no model, and an area without permission for the internet asked for a local one: both were said at once.
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ mode: {json.dumps(mode)} }});
      await choose("Texto de ejemplo");
      click(area("Menú")); await send("Sopa y pan"); await ready(); await settled(); await canStart(); await pause(150);
      const example = words(root);
      await choose("Codex"); await settled(); await pause(150);
      console.log(JSON.stringify([example, words(root)]));
    """, options=[CODEX], allowed=False)
    assert "Todo listo." in out[0] and "Todo listo." not in out[1]
    assert not [text for text in out if "No hay un modelo local" in text]


@needs_node
def test_every_reason_has_one_sentence_and_when_nothing_prevents_it_it_is_ready():
    out = node(ROWS + """
      i.setLanguage("es");
      const step = { step_id: "a", status: "human_guided" }, codex = at([app("codex_cli")]).find((row) => row.id === "codex_cli");
      const base = { row: codex, area: "Menú", routing: { steps: [step] }, support: { data: { supported: true, step_id: "a", reason: "" }, error: null, loading: false } };
      const no = (reason) => ({ ...base.support, data: { supported: false, step_id: "a", reason } });
      const cases = { ready: {}, reading: { row: null, reading: true }, failed: { row: null, failed: true }, choose: { row: null }, nobody: { row: null, nobody: true }, unsent: { unsent: true },
        previewing: { previewing: true }, preview_error: { previewError: { code: "x" } }, no_preview: { routing: null }, support_loading: { support: { data: null, error: null, loading: true } },
        ask: { support: no("permission_required") }, protected: { support: no("area_protected") }, level: { support: no("level_required") }, unsupported: { support: no("step_not_supported") },
        long: { support: no("area_too_long") }, git: { support: no("app_needs_git") }, folder: { support: no("app_folder_configured") }, something_new: { support: no("other_reason") }, two_steps: { routing: { steps: [step, { ...step, step_id: "b" }] } },
        two_steps_ask: { routing: { steps: [step, { ...step, step_id: "b" }] }, support: no("permission_required") },
        skipped: { routing: { steps: [{ step_id: "b", skipped: true, status: "will_skip" }, step, { step_id: "c", function: "copy", status: "function" }] } },
        first_skipped: { routing: { steps: [{ ...step, skipped: true, status: "will_skip" }, { ...step, step_id: "b" }] } }, files: { fileToolsMissing: true } };
      console.log(JSON.stringify(Object.fromEntries(Object.entries(cases).map(([name, more]) => [name, o.startState({ ...base, ...more })]))));
    """)
    ready = {name for name, state in out.items() if state["ready"]}
    assert ready == {"ready", "skipped"}                       # a step that this request skips asks nobody
    assert {name for name, state in out.items() if state["checking"]} == {"reading", "previewing", "no_preview", "support_loading"}
    assert {name for name, state in out.items() if state["ask"]} == {"ask"}
    for name, state in out.items():
        assert not (state["ready"] and state["reason"]), name
        if name not in ready | {"ask", "preview_error"}:       # those two say it next to it
            assert state["reason"].endswith((".", "…")), (name, state)
        if name != "files":                                    # that sentence was there before: it names the setting that is missing
            assert "_" not in state["reason"], (name, state)
    assert all(out[name]["who"] for name in ("choose", "protected", "level", "unsupported", "long", "git", "folder", "something_new", "two_steps", "two_steps_ask", "first_skipped"))


@needs_node
def test_a_ready_app_that_the_tick_keeps_out_is_not_said_to_be_missing():
    out = kit("""
      await open(2, "#new/office/bakery", { mode: "advanced", mock: false });
      click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      await tickLocal(true); await settled();
      const kept = [line(), buttons()];
      click(chip()); await pause();
      const listed = words(menu()).includes("No hay ninguna app ni modelo listos.");
      click(chip()); await pause();
      active = named("Quitar «Solo en este equipo (sin nube)»");
      click(active); await pause(80);
      const there = document.activeElement === summary();
      await settled();
      console.log(JSON.stringify({ kept, listed, there, who: whoName(), after: line() }));
    """, options=[CODEX])
    assert "ninguna app" not in out["kept"][0] and "Quitar «Solo en este equipo (sin nube)»" in out["kept"][1]
    assert out["listed"] is False and out["there"] is True
    assert out["who"] == "Codex" and "Todo listo" in out["after"]


@needs_node
def test_checking_again_keeps_the_focus_in_the_summary():
    out = kit("""
      await wants("Sopa y pan");
      W.fail = {};
      active = named("Comprobar otra vez");
      click(active); await pause(80);
      const there = document.activeElement === summary();
      await canStart();
      console.log(JSON.stringify([there, document.activeElement === summary()]));
    """, options=[CODEX], fail={"app-step/support": {"network": True}})
    assert out == [True, True]


@needs_node
def test_little_quota_is_the_one_of_the_chosen_model():
    out = node(ROWS + """
      i.setLanguage("es");
      const low = (option, model = "") => { const row = at([option]).find((item) => item.id === option.id);
        const state = o.startState({ row, model, area: "Menú", routing: { steps: [{ step_id: "a" }] }, support: { data: { supported: true, step_id: "a", reason: "" } } });
        return [state.ready, state.low || state.reason, state.who]; };
      const [some, least, plenty] = OPTIONS;
      console.log(JSON.stringify({ some: low(some), gemini: low(some, "gemini-4-argon"), other: low(some, "claude-opus-5-5"), least: low(least), least_other: low(least, "claude-opus-5-5"),
        plenty: low(plenty), unmeasured: low({ ...some, quota: null, model_quota: null, warning: { remaining_percent: 12 } }), codex: low(app("codex_cli")) }));
    """.replace("OPTIONS", json.dumps([agy(12), agy(8.04), agy(70)])))
    assert out["some"] == out["gemini"] == out["unmeasured"] and out["some"][0] is True and out["some"][2] is False
    assert "Antigravity tiene poca cuota: 88 % usado (queda 12 %)." in out["some"][1] and "«Empezar de todos modos»" in out["some"][1]
    assert out["least"][0] is False and out["least"][2] is True and "Antigravity casi no tiene cuota: 92 % usado (queda 8 %)." in out["least"][1]
    for name in ("other", "least_other", "plenty", "codex"):
        assert out[name] == [True, "", False], name


@needs_node
@pytest.mark.parametrize("language, words, button", [("es", "Antigravity tiene poca cuota: 88 % usado (queda 12 %).", "Empezar de todos modos"),
                                                     ("en", "Antigravity has little quota: 88 % used (12 % left).", "Start anyway")])
def test_with_little_quota_the_summary_says_so_and_only_its_own_button_goes_on(language, words, button):
    out = kit("""
      await open(2, "#new/office/bakery", { lang: __LANG__ }); click(area("Menú")); await send("Sopa y pan"); await ready(); await waitUntil(() => Boolean(named(__BUTTON__)) && !named(__BUTTON__).disabled, 5000, "the button: " + words(summary()));
      const before = { text: words(summary()), buttons: buttons(), sent: sent().length }; stay();
      click(named(__BUTTON__)); await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app: " + sent().join(" "));
      console.log(JSON.stringify({ before, app: posts("/gui/api/runs/run-1/app-step").map((call) => call.body) }));
    """.replace("__LANG__", json.dumps(language)).replace("__BUTTON__", json.dumps(button)), options=[agy(12)])
    before = out["before"]
    assert words in before["text"] and before["buttons"][0] == button and before["sent"] == 0
    assert not {"Empezar", "Start"} & set(before["buttons"]) and not [said for said in [*READY_WORDS, "Ready."] if said in before["text"]]
    asked = {"executor_id": "antigravity_cli", "model": "gemini-4-argon", "accept_quota_warning": True}
    assert out["app"] == [asked, {**asked, "approval_id": "ap-app"}]


@needs_node
def test_with_almost_no_quota_it_does_not_start_and_another_can_be_chosen():
    out = kit("""
      await open(); await choose("Antigravity"); click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      const least = [line(), buttons()]; if (startButton()) click(startButton()); await pause(80); const none = sent().length;
      await choose("Codex"); await settled(); await canStart(); stay(); click(startButton());
      await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app");
      console.log(JSON.stringify({ least, none, app: posts("/gui/api/runs/run-1/app-step")[0].body }));
    """, options=[CODEX, agy(8)])
    assert "Antigravity casi no tiene cuota: 92 % usado (queda 8 %)." in out["least"][0] and out["none"] == 0
    assert out["least"][1] == ["Empezar (off)", "Comprobar otra vez", "Cambiar quién lo hace", "Cambiar"]
    assert out["app"] == {"executor_id": "codex_cli", "model": None}                       # a quota that was not little is not accepted


@needs_node
def test_little_quota_is_read_again_when_the_model_changes_or_the_person_asks():
    out = kit("""
      await wants("Sopa y pan"); const least = line();
      const reads = () => calls.filter((call) => call.path.includes("composer/options")).length, before = reads();
      click(named("Comprobar otra vez")); await settled(); const again = [reads() > before, line(), document.activeElement === summary()];
      click(chip()); await pause(); const model = byId("ns-who-model"); model.value = "claude-opus-5-5"; model.emit("change", { target: model, currentTarget: model });
      await canStart(); const other = [line(), buttons()[0]]; stay(); click(startButton());
      await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app");
      console.log(JSON.stringify({ least, again, other, app: posts("/gui/api/runs/run-1/app-step")[0].body }));
    """, options=[agy(8)])
    assert "queda 8 %" in out["least"] and out["again"] == [True, out["least"], True]
    assert out["other"] == ["Todo listo. Nada empieza hasta que toques «Empezar».", "Empezar"]      # the group of that model has enough
    assert out["app"] == {"executor_id": "antigravity_cli", "model": "claude-opus-5-5"}


@needs_node
@pytest.mark.parametrize("reason, words", [("app_needs_git", "git"), ("app_folder_configured", "carpeta")])
def test_an_app_that_cannot_work_in_this_folder_says_so_before_starting(reason, words):
    out = kit("""
      await open(); await choose("Codex"); click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      const codex = { line: line(), text: words(summary()), buttons: buttons() }; if (startButton()) click(startButton()); await pause(80); const none = sent().length;
      await choose("Claude"); await settled(); const claude = [line(), buttons()];
      await choose("Codex"); await settled(); const again = line();
      console.log(JSON.stringify({ codex, none, claude, again, asked: calls.filter((call) => call.path.includes("app-step/support")).map((call) => new URLSearchParams(call.path.split("?")[1]).get("executor_id")) }));
    """, options=[CODEX, CLAUDE], apps={"codex_cli": reason}, allowed=False)
    codex = out["codex"]
    assert codex["line"].startswith("Todavía no se puede empezar. Codex ") and words in codex["line"] and "_" not in codex["line"] and out["none"] == 0
    assert codex["buttons"] == ["Empezar (off)", "Cambiar quién lo hace", "Cambiar"] and "¿Permitirlo" not in codex["text"]      # no permission for what cannot work
    assert out["claude"][1] == ["Permitir en esta oficina", "Ahora no", "Cambiar"] and out["again"] == codex["line"]
    assert out["asked"] == ["codex_cli", "claude_cli", "codex_cli"]                       # each app is asked about, and only when it is chosen


@needs_node
def test_what_changed_in_the_folder_stops_the_click():
    out = kit("""
      await wants("Sopa y pan"); await canStart(); W.apps = { codex_cli: "app_needs_git" }; click(startButton()); await settled();
      console.log(JSON.stringify([line(), sent()]));
    """, options=[CODEX])
    assert "git" in out[0] and out[1] == []


# --- starting --------------------------------------------------------------------------------------------------------------

@needs_node
def test_one_click_creates_the_job_and_gives_its_step_to_the_app():
    out = kit("""
      await wants("Sopa y pan");
      const before = { text: words(summary()), buttons: buttons(), sent: sent().length, preview: posts("/gui/api/runs/preview").at(-1).body, title: title() };
      stay();
      const at = calls.length;
      click(startButton());
      await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app: " + sent().join(" "));
      const chain = calls.slice(at).filter((call) => call.method === "POST" || call.path.includes("support")).map((call) => call.path.replace("/gui/api/", "").split("?")[0]);
      console.log(JSON.stringify({ before, chain, run: posts("/gui/api/runs")[0].body, app: posts("/gui/api/runs/run-1/app-step").map((call) => call.body), hash: location.hash, going: words(root).includes("Empezando") }));
    """, options=[CODEX, {**OLLAMA, "selectable": False, "available": False}], support={"supported": True, "step_id": "compose", "reason": ""})
    before = out["before"]
    assert "Menú va a preparar tu texto con Codex. Tu pedido se enviará a Codex, fuera de este equipo." in before["text"]
    assert "Trabaja con lo que escribas aquí, con los textos que agregues y con el nombre y la descripción de la oficina; no abre otros archivos ni páginas." in before["text"]
    assert "Codex trabaja de verdad" in before["text"]
    assert "sin costo" not in before["text"] and "Encargo" not in before["text"] and before["buttons"] == ["Empezar", "Cambiar"]
    assert before["sent"] == 0 and before["title"] == "Menú"
    assert before["preview"]["execution_mode"] == "human_guided" and before["preview"]["sensitive"] is False and before["preview"]["routing_preferences"] == {}
    assert out["chain"] == ["app-step/support", "runs", "runs/run-1/app-step", "approvals/ap-app/challenge", "approvals/ap-app/decision", "runs/run-1/app-step"]
    run = out["run"]
    assert run["step_modes"] == {"compose": "human_guided"} and run["execution_mode"] == "auto" and run["routing_preferences"] == {}
    assert run["sensitive"] is False and run["inputs"] == {"request": "Sopa y pan"} and run["bundle"] == "bakery__menu" and run["idempotency_key"]
    assert out["app"] == [{"executor_id": "codex_cli", "model": None}, {"executor_id": "codex_cli", "model": None, "approval_id": "ap-app"}]
    assert out["hash"] == "#new/run/run-1"


@needs_node
def test_the_model_of_the_area_starts_as_before():
    out = kit("""
      await wants("Sopa y pan");
      const text = words(summary());
      stay();
      click(startButton());
      await waitUntil(() => posts("/gui/api/runs").length === 1 && location.hash.includes("run-1"), 5000, "the run");
      await pause(80);
      const { idempotency_key, ...body } = posts("/gui/api/runs")[0].body;
      console.log(JSON.stringify({ text, body, support: calls.filter((call) => call.path.includes("app-step")).length }));
    """)
    assert "Verás un texto de ejemplo, no una respuesta real." in out["text"] and "Codex" not in out["text"]      # criterion 5
    assert out["body"] == {"workflow_id": "draft", "bundle": "bakery__menu", "project_name": "Panadería Luz", "inputs": {"request": "Sopa y pan"},
                           "execution_mode": "auto", "sensitive": False, "routing_preferences": {"write_draft": {"effort": "medium"}}}
    assert out["support"] == 0


@needs_node
def test_the_mark_that_the_page_put_for_a_local_model_does_not_go_to_an_app_and_comes_back():
    # With a local model the page marks the job as «only on this computer» by itself; the server refuses an app with that mark.
    out = kit("""
      office.connections = [{ id: "ollama", kind: "model", enabled: true, available: true }];
      await wants("Sopa y pan");
      const marked = () => posts("/gui/api/runs/preview").at(-1).body.sensitive;
      await waitUntil(marked, 5000, "the mark of the page"); await settled();
      const model = [whoName(), marked(), words(summary()).includes("con el modelo de este equipo")];
      await choose("Codex"); await settled();
      const app = [marked(), startButton().disabled];
      click(chip()); await pause();
      const seen = rows()["Modelo de este equipo"];
      await choose("Modelo de este equipo");
      await waitUntil(marked, 5000, "the mark comes back"); await settled();
      const back = [marked(), whoName()];
      await choose("Codex"); await settled();
      stay();
      click(startButton());
      await waitUntil(() => posts("/gui/api/runs").length === 1, 5000, "the run");
      console.log(JSON.stringify({ model, app, seen, back, run: posts("/gui/api/runs")[0].body.sensitive }));
    """.replace('await wants("Sopa y pan")', 'await open(2, "#new/office/bakery", { mock: false }); click(area("Menú")); await send("Sopa y pan"); await ready(); await pause(60)'),
              options=[OLLAMA, CODEX], allowed=True)
    assert out["model"] == ["Modelo de este equipo", True, True]
    assert out["app"] == [False, False] and out["seen"]["off"] is False
    assert out["back"] == [True, "Modelo de este equipo"] and out["run"] is False


@needs_node
def test_the_mark_of_the_person_is_never_taken_back():
    out = kit("""
      await open(2, "#new/office/bakery", { mode: "advanced" });
      click(area("Menú")); await send("Sopa y pan"); await ready(); await settled();
      await choose("Codex"); await settled(); await tickLocal(true); await settled();
      await waitUntil(() => rows().Codex.off, 5000, "the apps are off");
      const marked = { codex: rows().Codex, line: line(), buttons: buttons(), start: Boolean(startButton()) && !startButton().disabled, sensitive: posts("/gui/api/runs/preview").at(-1).body.sensitive };
      click(named("Quitar «Solo en este equipo (sin nube)»")); await settled();
      const after = { codex: rows().Codex.off, start: !startButton().disabled, sensitive: posts("/gui/api/runs/preview").at(-1).body.sensitive };
      console.log(JSON.stringify({ marked, after, runs: posts("/gui/api/runs").length }));
    """, options=[CODEX])
    assert out["marked"]["codex"]["off"] is True and "Marcaste «Solo en este equipo (sin nube)»" in out["marked"]["codex"]["why"]
    assert "Marcaste «Solo en este equipo (sin nube)»" in out["marked"]["line"] and out["marked"]["start"] is False and out["marked"]["sensitive"] is True
    assert out["after"] == {"codex": False, "start": True, "sensitive": False} and out["runs"] == 0


@needs_node
@pytest.mark.parametrize("change, words", [
    ('W.levels.menu = "sensitive";', "tus datos no salen a una app"), ("W.allowed = false;", "¿Permitirlo en esta oficina?"),
    ('W.support = { supported: false, step_id: "write_draft", reason: "step_not_supported" };', "Una app no puede hacer este trabajo"),
    ('W.fail["app-step/support"] = { network: true };', "No se envió nada a Codex."),
])
def test_what_changed_since_the_summary_was_read_stops_the_click(change, words):
    out = kit(f"""
      await wants("Sopa y pan"); await canStart();
      {change}
      click(startButton());
      await settled();
      console.log(JSON.stringify({{ text: words(summary()), sent: sent(), busy: box().disabled, hash: location.hash }}));
    """, options=[CODEX])
    assert words in out["text"] and out["sent"] == [] and out["busy"] is False and "run" not in out["hash"]


@needs_node
def test_a_double_click_starts_once_and_a_lost_answer_is_the_same_job():
    out = kit("""
      await wants("Sopa y pan"); await canStart();
      stay();
      W.fail["/gui/api/runs"] = { network: true, method: "POST" };
      const at = calls.length;
      click(startButton()); click(startButton());
      await waitUntil(() => Boolean(byClass("ns-launch-error")), 5000, "the failure");
      await pause(60);
      const lost = { sent: calls.slice(at).filter((call) => call.path.includes("support") || call.path === "/gui/api/runs").length, text: words(byClass("ns-launch-error")), app: posts("/gui/api/runs/run-1/app-step").length };
      W.fail = {};
      await canStart();
      click(startButton()); click(startButton());
      await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app");
      await pause(100);
      const keys = posts("/gui/api/runs").map((call) => call.body.idempotency_key);
      console.log(JSON.stringify({ lost, runs: keys.length, same: keys[0] === keys[1], app: posts("/gui/api/runs/run-1/app-step").length }));
    """, options=[CODEX])
    assert out["lost"]["sent"] == 2 and out["lost"]["app"] == 0 and out["lost"]["text"]
    assert out["runs"] == 2 and out["same"] is True and out["app"] == 2


TWO_OFFICES = r"""
  const before = answer;
  answer = async (call, options) => {
    if (call.path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Panadería Luz" }, { id: "shop", name: "Taller Sol" }] });
    if (!call.path.includes("shop")) return before(call, options);
    const same = await before({ ...call, path: call.path.replaceAll("shop", "bakery") }, options), payload = await same.json();
    return reply(JSON.parse(JSON.stringify(payload).replaceAll("bakery", "shop").replaceAll("Panadería Luz", "Taller Sol")), same.status);
  };
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
"""


@needs_node
@pytest.mark.parametrize("where, slow, runs", [("shop", "app-step/support", 0), ("shop", "/gui/api/runs", 1), ("back", "/gui/api/runs", 1), ("gone", "/gui/api/runs", 1)])
def test_an_answer_that_comes_after_leaving_changes_nothing_there(where, slow, runs):
    out = kit(TWO_OFFICES + f"""
      await wants("Sopa y pan"); await canStart();
      W.slow[{json.dumps(slow)}] = {{ until: gate, method: {json.dumps("GET" if "support" in slow else "POST")} }};
      click(startButton());
      await pause(80);
      const going = [startButton() ? "" : words(summary()).includes("Empezando"), box().disabled];
      const where = {json.dumps(where)};
      if (where === "gone") {{ render(null, root); location._hash = "#apps"; }}
      else {{
        location.hash = "#new/office/shop";
        await waitUntil(() => words(root).includes("Taller Sol") && !summary() && areas().length === 2 && !box().disabled, 5000, "the other office");
        if (where === "back") {{ location.hash = "#new/office/bakery"; await waitUntil(() => words(root).includes("Panadería Luz") && allByClass("ns-area-what").length === 2, 5000, "the same office again"); }}
        type("otra cosa"); await pause(40);
      }}
      release();
      if ({runs}) await waitUntil(() => posts("/gui/api/runs/run-1/app-step").length === 2, 5000, "the app of the job that was created");
      await pause(150);
      console.log(JSON.stringify({{ going, hash: location.hash, runs: posts("/gui/api/runs").length, app: posts("/gui/api/runs/run-1/app-step").length,
        ...(where === "gone" ? {{}} : {{ box: box().value, free: !box().disabled, error: Boolean(byClass("ns-launch-error")), said: said(), summary: Boolean(summary()) }}) }}));
    """, options=[CODEX])
    assert out["going"] == [True, True] and out["runs"] == runs and out["app"] == runs * 2       # what was created goes on by itself
    if where == "gone":
        assert out["hash"] == "#apps"                          # and nobody is taken out of the page they went to
        return
    assert out["hash"] == ("#new/office/shop" if where == "shop" else "#new/office/bakery")
    assert out["box"] == "otra cosa" and out["free"] is True and out["error"] is False and out["said"] == [] and out["summary"] is False


@needs_node
def test_a_failure_after_leaving_is_not_shown_in_the_other_office():
    out = kit(TWO_OFFICES + """
      await wants("Sopa y pan"); await canStart();
      W.slow["/gui/api/runs"] = { until: gate, method: "POST" };
      click(startButton()); await pause(80);
      location.hash = "#new/office/shop";
      await waitUntil(() => !summary() && areas().length === 2 && !box().disabled, 5000, "the other office");
      W.fail["/gui/api/runs"] = { status: 500, code: "internal", method: "POST" };
      release(); await pause(150);
      const other = [Boolean(byClass("ns-launch-error")), box().disabled];
      W.fail = {}; W.slow = {};
      click(area("Menú")); await send("Pan"); await ready(); await settled(); await canStart();
      console.log(JSON.stringify(other));
    """, options=[CODEX])
    assert out == [False, False]


@needs_node
def test_by_hand_uses_no_app_and_no_model():
    out = kit("""
      await open(2, "#new/office/bakery", { mock: false });
      click(area("Menú")); await choose("Hacerlo a mano"); await send("Sopa y pan"); await ready(); await settled();
      const text = words(summary()), tick = allElements(summary()).filter((item) => item.localName === "input").length;
      stay();
      click(startButton());
      await waitUntil(() => location.hash.includes("run-1"), 5000, "the run");
      await pause(80);
      const known = (await import(__STEP__)).appStepRecord("run-1");
      console.log(JSON.stringify({ text, tick, known, run: posts("/gui/api/runs")[0].body, preview: posts("/gui/api/runs/preview").at(-1).body, app: calls.filter((call) => call.path.includes("app-step")).length }));
    """.replace("__STEP__", json.dumps((JS / "office-step.js").as_uri())), options=[], models=["gemini-4"])
    assert out["known"]["executorId"] == "" and out["known"]["phase"] == "hand"             # so its page does not ask again who does it
    assert "Tú escribirás el texto de Menú. No participa ninguna app ni modelo." in out["text"] and out["tick"] == 0      # nothing real to confirm
    assert out["run"]["execution_mode"] == "human_guided" and out["run"]["routing_preferences"] == {} and "step_modes" not in out["run"]
    assert out["preview"]["routing_preferences"] == {} and out["app"] == 0


# --- the permission ---------------------------------------------------------------------------------------------------------

@needs_node
def test_saying_no_leaves_everything_as_it_was():
    out = kit("""
      await wants("Sopa y pan");
      const text = words(summary()), role = byClass("ns-allow").getAttribute("role");
      const at = calls.length;
      click(named("Ahora no")); await pause(80);
      console.log(JSON.stringify({ text, role, calls: calls.length - at, sent: sent(), said: words(byClass("ns-allow-said")), who: whoName(), order: posts("/gui/api/runs/preview").at(-1).body.inputs, buttons: buttons(), ready: Boolean(startButton()) }));
    """, options=[CODEX], allowed=False)
    text = out["text"]
    assert "Tu pedido se enviará a Codex, fuera de este equipo. ¿Permitirlo en esta oficina?" in text
    assert "También permite los modelos de internet, que pueden costar dinero" in text and "Oficinas → Privacidad" in text
    assert out["calls"] == 0 and out["sent"] == [] and out["said"] == "Sin tu permiso, Codex no puede hacerlo. No se envió nada."
    assert out["who"] == "Codex" and out["order"] == {"request": "Sopa y pan"} and out["ready"] is False
    assert "Cambiar quién lo hace" in out["buttons"] and out["role"] == "group"


@needs_node
def test_saying_yes_saves_the_permission_once_and_starts_nothing():
    out = kit("""
      await wants("Sopa y pan");
      const privacyReads = calls.filter((call) => call.method === "GET" && call.path.endsWith("/privacy")).length;
      click(named("Permitir en esta oficina")); click(named("Permitir en esta oficina"));
      await canStart(); await pause(60);
      const first = { sent: calls.filter((call) => call.method === "POST" && !call.path.includes("preview")).map((call) => [call.path.replace("/gui/api/", ""), call.body]), focus: document.activeElement === summary(),
        reads: calls.filter((call) => call.method === "GET" && call.path.endsWith("/privacy")).length - privacyReads, text: words(summary()) };
      await send("sin sal"); await settled(); await canStart();
      console.log(JSON.stringify({ first, again: Boolean(byClass("ns-allow")), runs: posts("/gui/api/runs").length }));
    """, options=[CODEX], allowed=False)
    assert out["first"]["sent"] == [["offices/bakery/privacy/cloud-request", {"area": None, "allowed": True}], ["approvals/ap-ok/challenge", {}],
                                    ["approvals/ap-ok/decision", {"code": "once", "decision": "approve"}], ["offices/bakery/privacy/cloud", {"area": None, "approval_id": "ap-ok"}]]
    assert out["first"]["focus"] is True and out["first"]["reads"] == 0      # the answer already says what is allowed
    assert "Todo listo. Nada empieza hasta que toques «Empezar»." in out["first"]["text"]
    assert out["again"] is False and out["runs"] == 0


@needs_node
def test_an_area_that_said_no_is_asked_alone():
    out = kit("""
      await wants("Sopa y pan");
      const text = words(byClass("ns-allow"));
      click(named("Permitir en esta área")); await canStart();
      console.log(JSON.stringify({ text, asked: W.asked, orders: privacy().areas[1].cloud_effective }));
    """, options=[CODEX], allowed=False, own={"menu": False})
    assert "En Menú dijiste que no. ¿Permitirlo ahora en esta área?" in out["text"] and out["asked"] == {"area": "menu", "allowed": True}
    assert out["orders"] is False                              # the other areas stay as they were


@needs_node
@pytest.mark.parametrize("fail, during, words, can", [
    ({"/decision": {"code": "invalid_state", "details": {"reason": "user_click_required", "cause": "missing_or_invalid_session"}}}, "", "enlace de inicio", False),
    ({"/cloud-request": {"network": True}}, "", "No se pudo guardar tu permiso. No se envió nada a Codex.", False),
    ({"/challenge": {"status": 404, "code": "not_found"}}, "", "No se pudo guardar tu permiso.", False),
    ({"/cloud-request": {"code": "invalid_state"}}, "W.allowed = true;", "Todo listo.", True),      # another window said yes before
])
def test_a_permission_that_is_not_saved_says_so_and_sends_nothing(fail, during, words, can):
    out = kit(f"""
      await wants("Sopa y pan");
      {during}
      click(named("Permitir en esta oficina"));
      await waitUntil(() => {json.dumps(can)} ? Boolean(startButton()) && !startButton().disabled : words(byClass("ns-allow-said")) !== "" && !words(byClass("ns-allow-said")).startsWith("Guardando"), 5000, "the answer");
      await pause(60);
      console.log(JSON.stringify({{ text: words(summary()), runs: posts("/gui/api/runs").length, off: named("Permitir en esta oficina")?.disabled || false }}));
    """, options=[CODEX], allowed=False, fail=fail)
    assert words in out["text"] and out["runs"] == 0 and out["off"] is False


@needs_node
def test_taking_the_area_away_while_the_permission_is_saved_does_not_stop_the_summary():
    out = kit("""
      let first; W.slow = { "/privacy/cloud": { method: "POST", until: new Promise((resolve) => { first = resolve; }) } };
      await open(1, "#new/office/bakery/menu"); await send("Sopa y pan"); await ready(); await settled();
      click(named("Permitir en esta oficina")); await pause(60);
      const saving = words(byClass("ns-allow-said"));
      click(allElements(tag()).find((item) => item.localName === "button"));
      await waitUntil(() => location.hash === "#new/office/bakery", 5000, "the whole office"); await pause(150);
      first(); await pause(300);
      console.log(JSON.stringify({ saving, stuck: /Guardando/.test(words(root)), off: Boolean(named("Permitir en esta oficina")?.disabled), allowed: W.allowed, summary: Boolean(summary()) }));
    """, options=[CODEX], allowed=False)
    assert out["saving"].startswith("Guardando") and out["allowed"] is True
    assert out["stuck"] is False and out["off"] is False


# --- coming back ------------------------------------------------------------------------------------------------------------

THREAD_MODEL = json.dumps((JS / "thread-model.js").as_uri())


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("area_, tag", [("orders", "Pedidos"), ("closed", ""), ("", "")])
def test_a_text_comes_back_to_its_office_and_its_area(mode, area_, tag):
    out = kit(f"""
      const {{ saveFollowUpDraft, consumeFollowUpDraft }} = await import({THREAD_MODEL});
      window.localStorage.getItem = storage.getItem = (key) => (/mode/.test(key) ? "single" : null);
      saveFollowUpDraft({{ fromRunId: "r", projectName: "Panadería Luz", followUpText: "Las entregas del martes", officeId: "bakery", officeArea: {json.dumps(area_)} }});
      mount("#new", {{ mode: {json.dumps(mode)} }});
      const link = () => allElements(root).find((item) => item.localName === "a" && item.getAttribute("href") === "#new/office/bakery" && words(item) === "Abrir esa oficina");
      await waitUntil(() => link() && words(root).includes("Panadería Luz"), 5000, "where the text waits"); await pause(120);
      const here = [location.hash, box()?.value || ""];
      location.hash = link().getAttribute("href");
      await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "its office");
      await pause(120);
      if (here[0] !== "#new" || here[1]) throw new Error("a new chat stays one: " + here);
      const back = {{ box: box().value, tag: tag() ? tagName() : "", note: words(root).includes(t("new_session.follow_up_ready")), left: consumeFollowUpDraft(), runs: posts("/gui/api/runs").length }};
      console.log(JSON.stringify(back));
    """, options=[CODEX])
    assert out == {"box": "Las entregas del martes", "tag": tag, "note": False, "left": None, "runs": 0}


@needs_node
def test_what_was_written_for_an_office_that_is_gone_goes_to_a_new_chat():
    out = kit(ELSEWHERE + f"""
      const {{ saveFollowUpDraft, consumeFollowUpDraft }} = await import({THREAD_MODEL});
      saveFollowUpDraft({{ fromRunId: "r", projectName: "Panadería Luz", followUpText: "Las entregas del martes", officeId: "gone", officeArea: "" }});
      mount("#new/office/gone", {{ mode: "advanced" }});
      await waitUntil(() => location.hash === "#new" && box(), 5000, "a new chat"); await pause(200);
      console.log(JSON.stringify([box().value, words(root).includes(t("new_session.office_unavailable")), consumeFollowUpDraft()]));
    """)
    assert out == ["Las entregas del martes", True, None]


@needs_node
def test_leaving_in_the_middle_of_the_questions_keeps_the_answers():
    out = node("""
      const question = (key, label) => ({ key, label, source: "input" }), questions = [question("topic", "Tema"), question("tone", "Tono"), question("size", "Tamaño"), { key: "project", label: "Proyecto", source: "project" }];
      const state = { phase: "ask", requestKey: "topic", request: "", pendingText: "", questions, pendingPrefill: ["size"], answers: { topic: "Sopa y pan", tone: "Cercano", size: "Largo", project: "Panadería" } };
      console.log(JSON.stringify([o.writtenSoFar(state), o.writtenSoFar({ ...state, phase: "confirm", pendingPrefill: [] }), o.writtenSoFar({ ...state, phase: "choose", pendingText: "Algo" })]));
    """)
    assert out == ["Sopa y pan\nTono: Cercano", "Sopa y pan\nTono: Cercano\nTamaño: Largo", "Algo"]


@needs_node
def test_going_to_solve_a_reason_keeps_what_was_written():
    out = kit(f"""
      const {{ consumeFollowUpDraft }} = await import({THREAD_MODEL});
      await wants("Sopa y pan", "Pedidos");
      type("sin sal"); await pause();
      await choose("Codex"); await pause(80);
      const link = allElements(summary()).find((item) => item.localName === "a"), before = calls.length;
      const href = link?.getAttribute("href");
      type(""); await pause(60);
      type("sin sal"); await pause(60);
      const kept = [];
      const away = allElements(root).find((item) => item.localName === "a" && item.getAttribute("href") === "#offices/bakery");
      away.emit("click", {{ target: away, currentTarget: away }});
      kept.push(consumeFollowUpDraft());
      away.emit("click", {{ target: away, currentTarget: away, ctrlKey: true }});
      kept.push(consumeFollowUpDraft());
      console.log(JSON.stringify({{ href, kept }}));
    """.replace('await choose("Codex"); await pause(80);', 'click(chip()); await pause();'), options=[CODEX], levels={"orders": "sensitive"})
    kept = out["kept"]
    assert kept[0]["followUpText"] == "Sopa y pan\nsin sal" and kept[0]["officeId"] == "bakery" and kept[0]["officeArea"] == "orders"
    assert kept[1] is None                                     # in a new tab nothing is left behind


@needs_node
@pytest.mark.parametrize("office", [True, False])
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_what_follows_a_job_of_a_model_goes_back_to_its_office(office, mode):
    from test_ofa_t19a import page as thread_page
    out = thread_page(r"""
      const { consumeFollowUpDraft } = await import(__THREAD_MODEL__);
      await show(); await waitUntil(() => box() && !box().disabled, 4000, "the box: " + read());
      const first = location.hash;
      await write("Y otro más corto"); enter();
      await waitUntil(() => location.hash !== first, 4000, "it goes: " + location.hash);
      done({ hash: location.hash, draft: consumeFollowUpDraft(), posts: server.posts.length });
    """, mode=mode, server={"office": office, "status": "completed", "reason": "review", "texts": [
        {"title": "Un texto", "content": "Hola.", "provider": "ollama", "model": "local", "kind": "model"}]})
    if office:
        assert out["hash"] == "#new/office/equipo-web" and out["draft"]["officeId"] == "equipo-web" and out["draft"]["officeArea"] == "redaccion-clara"
    else:
        assert out["hash"] == "#new" and "officeId" not in out["draft"]
    assert out["draft"]["followUpText"] == "Y otro más corto" and out["posts"] == 0


# --- names and errors -------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_jobs_of_an_office_are_listed_by_name(mode):
    runs = [{"id": "r1", "workflow_id": "draft", "bundle": "bakery__menu", "project_name": "Panadería Luz", "status": "waiting_human", "created_at": "2026-12-28T10:00:00Z",
             "display_name": "Panadería Luz · Menú", "job_state": "working"},
            {"id": "r2", "workflow_id": "price_list", "bundle": "bakery__menu", "project_name": "Panadería Luz", "status": "waiting_human", "created_at": "2026-12-28T10:00:00Z", "job_state": "decision"}]
    out = kit(f"""
      await open(2, "#new/office/bakery", {{ mode: {json.dumps(mode)} }});
      await send(t("new_session.starter.continue") || ""); await pause();
      await waitUntil(() => allByClass("ns-run").length > 0, 5000, "the jobs: " + said().join(" | "));
      console.log(JSON.stringify({{ rows: allByClass("ns-run").map(words) }}));
    """.replace('await send(t("new_session.starter.continue") || ""); await pause();', 'await send("/continuar");'), runs=runs)
    first, second = out["rows"]
    assert first.startswith("Panadería Luz · Menú") and "Trabajando" in first
    assert second.startswith("Bakery · Menu") and "Espera tu decisión" in second       # UX-T39: without its name, the package says the place
    assert ("bakery__menu" in first and "price_list" in second) is (mode == "advanced")


@needs_node
def test_a_failure_is_a_sentence_and_its_code_waits_in_closed_details():
    out = kit("""
      await wants("Sopa y pan"); await canStart();
      const before = words(byClass("ns-office-start"));
      W.fail["/gui/api/runs"] = { status: 422, code: "invalid_request", method: "POST" };
      click(startButton());
      await waitUntil(() => Boolean(byClass("ns-launch-error")), 5000, "the failure");
      await pause(60);
      const card = byClass("ns-launch-error"), folded = allElements(card).find((item) => item.localName === "details");
      const alert = allElements(card).find((item) => item.getAttribute("role") === "alert");
      const { errorText, errorParts } = await import(__TEXT__);
      const { ApiError } = await import(__API__);
      const same = ["invalid_request", "invalid_state", "strange", "network_error"].map((code) => { const error = new ApiError({ status: 400, code, message: "raw" }); return [errorText(error), errorParts(error, {})]; });
      console.log(JSON.stringify({ alert: words(alert), folded: words(folded), open: Boolean(folded.open) || folded.getAttribute("open") !== null, start: !startButton().disabled, before, after: words(byClass("ns-office-start")), order: order(), same }));
    """.replace("__TEXT__", json.dumps((JS / "text.js").as_uri())).replace("__API__", json.dumps((JS / "api.js").as_uri())), options=[CODEX])
    assert out["alert"] == "No se pudo empezar. Revisa los datos o elige otra app." and out["open"] is False
    assert "invalid_request" in out["folded"] and "raw server text" in out["folded"] and out["folded"].startswith("Detalles")
    assert out["start"] is True                                # it can be tried again
    assert "Todo listo" in out["before"] and "Todo listo" not in out["after"]      # UX-T39: never «Ready» beside an error
    for joined, parts in out["same"]:                          # the places with one line say the same as before
        assert parts["text"] and (parts["detail"] in joined if parts["detail"] else parts["text"] == joined)


# --- criterion 1: the whole way, with the real server --------------------------------------------------------------------

VERSIONS = ["Un aparato que reparte internet sin cables.", "Reparte internet sin cables.", "Internet sin cables."]

# The page keeps its cookie and what a browser tab keeps over a reload; `BROWSER` is what the screen of a run asks of a browser.
BROWSER = r"""
  const kept = new Map(Object.entries(__KEPT__));
  globalThis.sessionStorage = window.sessionStorage = { getItem: (key) => kept.get(key) ?? null, setItem: (key, value) => { kept.set(key, String(value)); }, removeItem: (key) => { kept.delete(key); } };
  document.addEventListener ||= () => {}; document.removeEventListener ||= () => {};
  document.hidden = false;
  document.scrollingElement = { scrollTop: 0, clientHeight: 100, scrollHeight: 100 };
  document.getElementById = (id) => byId(id) || null;
  FakeNode.prototype.contains ||= function contains(item) { for (let at = item; at; at = at.parentNode) if (at === this) return true; return false; };
  globalThis.getComputedStyle = () => ({ overflowY: "visible" });
  globalThis.addEventListener ||= () => {}; globalThis.removeEventListener ||= () => {};
  let cookie = __COOKIE__;
  answer = async ({ path }, options) => {
    if (path.startsWith("/gui/api/composer/options")) return reply({ options: __APPS__ });      // what is installed here is a double too
    const got = await nativeFetch(__BASE__ + path, { ...options, headers: { ...options.headers, Authorization: "Bearer " + __TOKEN__, ...(cookie ? { Cookie: cookie } : {}) } });
    cookie = got.headers.get("set-cookie")?.split(";")[0] || cookie;
    return got;
  };
  const count = (text) => words(root).split(text).length - 1;
  const has = (text) => waitUntil(() => words(root).includes(text), 30000, text + " | " + words(root));
  const release = async (name) => (await import("node:fs")).writeFileSync(__FOLDER__ + "/" + name, "go");
  const done = (value) => process.stdout.write(JSON.stringify({ ...value, hash: location.hash, cookie, kept: Object.fromEntries(kept), sent: sent() }) + "\n", () => process.exit(0));
"""


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    """A real server with an office of four areas and no local model. Its app is a double that answers when the page lets it."""
    import test_ofa_t17
    from multiagent.config import Settings
    monkeypatch.setattr(test_ofa_t17, "make_settings", lambda root: Settings(
        _env_file=None, local_dir=root, worker_enabled=True, mock_mode=True, bundle_scan="off", gemini_api_key="", openai_api_key="",
        openai_enabled=False, gui_token_file=root.parent / "gui-token"))
    office = RealOffice(tmp_path)
    services, office.launches, office.folder = office.services, [], tmp_path
    (Path(services.settings.executor_workdir_root) / ".git").mkdir(parents=True, exist_ok=True)
    office.server.config.app.state.approval_sessions.bootstrap_code = START_CODE
    monkeypatch.setattr(services.executors, "_executor", lambda executor_id: (object(), object(), {}))
    monkeypatch.setattr(services.executors, "_check_model", lambda *args: None)
    monkeypatch.setattr(services.review_requests, "enforces_read_only", lambda executor_id: True)

    def run_task(task_id, executor_id, model, **kwargs):
        office.launches.append(executor_id)
        end = time.monotonic() + 60
        while not (tmp_path / f"go-{len(office.launches)}").exists() and time.monotonic() < end:
            time.sleep(0.02)
        return {"outcome": "submitted"}

    monkeypatch.setattr(services.executors, "run_task", run_task)
    monkeypatch.setattr(services.envelopes, "get_result", lambda task_id: {"summary": f"Versión {len(office.launches)}", "decisions": [VERSIONS[len(office.launches) - 1]]})
    office.walk = lambda steps, cookie="", kept=None: run_page(
        SCENE + BROWSER.replace("__KEPT__", json.dumps(kept or {})) + STEPS + steps, COOKIE=cookie, APPS=[CODEX, {**CLAUDE, "available": False, "selectable": False,
        "reason": "consent_required"}], BASE=office.base, TOKEN=office.token, FOLDER=tmp_path.as_posix())
    yield office
    for number in range(1, 6):
        (tmp_path / f"go-{number}").write_text("go")
    office.close()


@needs_node
def test_from_writing_to_using_the_text_without_leaving_the_chat(pilot):
    out = pilot.walk(f"""
      await fetch("/gui/api/approvals/session", {{ method: "POST", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify({{ code: {json.dumps(START_CODE)} }}) }});
      mount("#new/office/{OFFICE}");
      await waitUntil(() => allByClass("ns-area-what").length === 4 && whoName() === "Codex", 30000, "the office: " + whoName());
      click(area("Redacción clara"));
      await send("Explica qué es un punto de acceso Wi-Fi"); await ready();
      await has("¿Permitirlo en esta oficina?");
      const asked = words(summary()), before = sent();
      click(named("Permitir en esta oficina"));
      await waitUntil(() => Boolean(startButton()) && !startButton().disabled, 30000, "it can start: " + words(summary()));
      const allowed = sent(), offered = words(summary());
      click(startButton());
      await has("Codex está preparando tu texto");
      done({{ asked, before, allowed, line: offered }});
    """)
    assert not [name for name in out["before"] + out["allowed"] if name.startswith("runs")] and "Todo listo." in out["line"]      # the permission starts nothing
    assert "Redacción clara va a preparar tu texto con Codex" in out["line"] and "Codex trabaja de verdad" in out["line"]
    assert out["hash"].startswith("#new/run/") and pilot.launches == ["codex_cli"]
    run_id = out["hash"].rsplit("/", 1)[1]
    runs = pilot.services.runs
    assert runs.get(run_id)["execution_mode"] == "auto" and runs.get(run_id)["waiting_reason"] == "execute_step"

    # The page is loaded again while the app works; then the text comes, two changes are asked for and the last version is used.
    again = pilot.walk(f"""
      mount({json.dumps(out["hash"])});
      await has("Codex está preparando tu texto");
      const waiting = {{ start: sent().length, text: count({json.dumps(VERSIONS[0])}) }};
      const field = () => byId("thread-inbox-text");
      const write = async (text) => {{ await waitUntil(() => field() && !field().disabled, 30000, "the box"); field().value = text; field().emit("input", {{ target: field(), currentTarget: field() }}); await pause(60);
        field().emit("keydown", {{ key: "Enter", target: field() }}); }};
      const counts = [];
      await release("go-1"); await has({json.dumps(VERSIONS[0])}); await pause(300); counts.push(count({json.dumps(VERSIONS[0])}));
      await waitUntil(() => Boolean(named("Usar este texto")), 30000, "what can be done: " + words(root));
      const real = [words(root).includes("Codex"), words(root).includes("ejemplo")];
      for (const [number, change, version] of [[2, "Hazlo más corto", {json.dumps(VERSIONS[1])}], [3, "Todavía más corto", {json.dumps(VERSIONS[2])}]]) {{
        await release("go-" + number); await write(change); await has("Versión " + number);
        await waitUntil(() => Boolean(named("Usar este texto")), 30000, "what can be done: " + words(root));
        counts.push(count(version)); }}
      const text = words(root);
      click(named("Usar este texto"));
      await waitUntil(() => !named("Usar este texto"), 30000, "it ends: " + words(root)); await pause(300);
      done({{ waiting, real, counts, text, end: words(root), launches: sent().filter((name) => name.endsWith("app-step")).length }});
    """, cookie=out["cookie"], kept=out["kept"])
    assert again["waiting"] == {"start": 0, "text": 0} and again["counts"][0] == 1 and again["hash"] == out["hash"]
    assert again["real"] == [True, False] and "Versión 1" in again["text"] and "Versión 2" in again["text"] and "Versión 3" in again["text"]
    assert "Hazlo más corto" in again["text"] and "Todavía más corto" in again["text"]
    assert pilot.launches == ["codex_cli"] * 3 and again["launches"] == 4        # each change is one click: asked and confirmed
    run = runs.get(run_id)
    assert run["status"] == "completed" and [item["data"]["content"] for item in run["artifacts"] if item["step_id"] == "write_draft"] == VERSIONS


def test_by_hand_works_with_no_model_and_sends_no_model_settings(tmp_path):
    """The reason for sending no settings: the server refuses them for a step that no model does."""
    from fastapi.testclient import TestClient
    from multiagent.api import create_app
    from multiagent.config import Settings
    from multiagent.gui.token import ensure_token
    from multiagent.services import ApplicationServices
    from multiagent.services.office_draft import OfficeDraftServices
    from test_office_install_card import _install
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=False, bundle_scan="off", gemini_api_key="",
                        openai_api_key="", openai_enabled=False, gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=False, bundles={"general": Path(__file__).parents[1] / "examples" / "bundles" / "general"})
    try:
        _install(services, services.offices.stage_zip(OfficeDraftServices(services).package_bytes({
            "name": "Equipo", "description": "Prepara textos.", "areas": [{"name": "Menu", "purpose": "Escribir.", "asks": "Qué.", "delivers": "Un texto.",
                                                                          "rules": ["Frases cortas."], "sensitive": False}]}, language="es"), filename="equipo.zip"))
        body = {"workflow_id": "draft", "bundle": "equipo__menu", "project_name": "Pilot", "inputs": {"request": "Una carta"}, "execution_mode": "human_guided", "sensitive": False}
        with TestClient(create_app(services=services), base_url="http://localhost") as client:
            headers = {"Authorization": f"Bearer {ensure_token(settings.gui_token_file)}"}
            made, refused = (client.post("/gui/api/runs", headers=headers, json={**body, "routing_preferences": settings_, "idempotency_key": f"key-{number}"})
                             for number, settings_ in enumerate(({}, {"write_draft": {"effort": "medium"}})))
            # The same with a step that has a routing profile, and no model that can do it.
            answer = {**body, "workflow_id": "ask_once", "bundle": "general", "inputs": {"task": "Una carta"}, "routing_preferences": {}}
            routing = client.post("/gui/api/runs/preview", headers=headers, json={key: value for key, value in answer.items() if key != "project_name"})
            profiled = client.post("/gui/api/runs", headers=headers, json={**answer, "idempotency_key": "key-profile"})
        assert made.status_code == 202 and made.json()["execution_mode"] == "human_guided" and refused.status_code == 422
        assert routing.status_code == 200, routing.text
        assert routing.json()["routing"]["steps"][0]["profile_id"] and not routing.json()["routing"]["steps"][0]["model"]
        assert profiled.status_code == 202, profiled.text
    finally:
        services.bundle_scans.close()
        services.runs.close()


# --- a question that is open, or an answer on its way, when the person goes elsewhere --------------------------------------

# «Ninguna» has its own workflows, and `held()` leaves a text of the bakery waiting for a review.
ELSEWHERE = TWO_OFFICES + r"""
  const flows = answer;
  answer = (call, options) => (call.path === "/gui/api/workflows" ? reply([{ id: "write_draft", bundle: null, description: "Escribe un borrador." }, { id: "review_text", bundle: null, description: "Revisa un texto." }])
    : /^\/gui\/api\/workflows\/\w+\/inputs$/.test(call.path) ? reply({ description: "Escribe.", steps: [], inputs: [{ name: "topic", label: "Tema", type: "text", required: true }] }) : flows(call, options));
  const asks = () => Boolean(named("Reenviar") || named("No enviar") || named(t("office_level.question.normal")));
  const decided = (decision) => { for (const listener of windowListeners.get("multiagent:approval-decided")) listener({ detail: { id: "apr-1", decision } }); };
  const at = { "#new": () => Boolean(byClass("ns-composer")) && !byClass("ns-office-chat"), "#new/office/shop": () => words(root).includes("Taller Sol") && areas().length === 2 && !areas()[0].disabled,
    "#new/office/bakery": () => words(root).includes("Panadería Luz") && Boolean(byClass("ns-office-chat")) };
  const go = async (hash, again = false, options = {}) => { if (again) mount(hash, options); else location.hash = hash; await waitUntil(at[hash], 5000, "the page " + hash); await pause(150); };
  const interpreted = () => posts("/gui/api/new-session/interpret").map((call) => call.body);
  const held = async () => { read((body) => reply(!body.approval_id && /Ana/.test(JSON.stringify(body)) ? SECRET : NOTHING));
    await open(); await send("Ordena las entregas a Ana"); await waitUntil(asks, 5000, "the review"); };
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("again", [False, True], ids=["same_page", "opened_again"])
@pytest.mark.parametrize("where", ["#new", "#new/office/shop"])
def test_a_text_that_waits_for_a_review_never_goes_out_from_another_office(where, again, mode):
    out = kit(ELSEWHERE + """
      const again = AGAIN, options = { mode: MODE };
      await held();
      if (again) { render(null, root); decided("approved"); }
      await go(WHERE, again, options);
      if (!again) { decided("approved"); await go(WHERE === "#new" ? "#new/office/shop" : "#new"); await go(WHERE); }
      const other = { asks: asks(), text: words(root).includes("Ana") || box().value.includes("Ana"), blocked: Boolean(box().disabled), sent: interpreted().length };
      await go("#new/office/bakery", again, options);
      await ready().catch(() => {}); await pause(150);
      console.log(JSON.stringify({ other, last: interpreted().at(-1), sent: interpreted().length, back: look() }));
    """.replace("AGAIN", json.dumps(again)).replace("MODE", json.dumps(mode)).replace("WHERE", json.dumps(where)))
    assert out["other"] == {"asks": False, "text": False, "blocked": False, "sent": 1}
    assert out["sent"] == 2 and out["last"]["approval_id"] == "apr-1" and out["last"]["office"] == "bakery"      # once, and as a text of its office
    assert out["back"]["order"] == "Ordena las entregas a Ana"


@needs_node
@pytest.mark.parametrize("again", [False, True], ids=["same_page", "opened_again"])
def test_a_text_that_waits_for_a_review_is_kept_for_its_office(again):
    out = kit(ELSEWHERE + """
      const again = AGAIN, see = () => ({ asks: asks(), box: box().value, blocked: Boolean(box().disabled), sent: interpreted().length });
      await held();
      const start = see();
      await go("#new/office/shop", again);
      const other = see();
      await go("#new/office/bakery", again);
      console.log(JSON.stringify({ start, other, back: see() }));
    """.replace("AGAIN", json.dumps(again)))
    assert out["start"] == {"asks": True, "box": "Ordena las entregas a Ana", "blocked": True, "sent": 1}
    assert out["other"] == {"asks": False, "box": "", "blocked": False, "sent": 1} and out["back"] == out["start"]


@needs_node
def test_leaving_an_office_that_is_still_being_read_does_not_send_its_approved_text():
    out = kit(ELSEWHERE + """
      await held();
      render(null, root); decided("approved");
      W.slow["/gui/api/offices/bakery"] = { until: gate, method: "GET" };
      mount("#new/office/bakery"); await waitUntil(asks, 5000, "the office again"); await pause(100);
      await go("#new");
      const early = interpreted().length;
      release(); await pause(150);
      console.log(JSON.stringify([early, interpreted().length, asks()]));
    """)
    assert out == [1, 1, False]


@needs_node
def test_starting_over_out_of_the_offices_keeps_the_text_that_waits_in_one():
    out = kit(ELSEWHERE + """
      await held();
      await go("#new", true, { mode: "advanced" }); await waitUntil(() => !box().disabled, 5000, "the box"); await pause(150);
      await send("Escribe una carta"); await waitUntil(() => Boolean(byClass("ns-suggest")), 5000, "the cards"); await pause(60);
      click(named(t("chat_switch.plus_clear"))); await pause(100);
      const cleared = said().length;
      await go("#new/office/bakery", true);
      console.log(JSON.stringify({ cleared, asks: asks(), box: box().value }));
    """)
    assert out == {"cleared": 0, "asks": True, "box": "Ordena las entregas a Ana"}


@needs_node
def test_a_text_of_no_office_that_waits_for_a_review_stays_out_of_the_offices():
    out = kit(ELSEWHERE + """
      read((body) => reply(!body.approval_id && /Ana/.test(JSON.stringify(body)) ? SECRET : NOTHING));
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box"); await pause(200);
      await send("Escribe una carta a Ana"); await waitUntil(asks, 5000, "the review");
      await go("#new/office/bakery");
      const inside = [asks(), box().value, Boolean(box().disabled)];
      await go("#new");
      console.log(JSON.stringify({ inside, back: [asks(), box().value], sent: interpreted().length }));
    """)
    assert out == {"inside": [False, "", False], "back": [True, "Escribe una carta a Ana"], "sent": 1}


@needs_node
@pytest.mark.parametrize("kind", ["cloud", "secret", "level"])
def test_touching_an_area_answers_the_question_about_the_first_text(kind):
    out = kit(ELSEWHERE + """
      const level = () => refuse(409, "invalid_state", { reason: "office_level_required", area: "menu" });
      read(() => ({ cloud: () => reply(CLOUD), secret: () => reply(SECRET), level })[KIND]());
      await open();
      await send("Hola, algo para el lunes"); await waitUntil(asks, 5000, "the question");
      click(area("Pedidos"));
      await ready(); await pause(150);
      const seen = { ...look(), asks: asks(), blocked: Boolean(box().disabled), sent: interpreted().length };
      await go("#new/office/shop"); await go("#new/office/bakery");
      console.log(JSON.stringify({ ...seen, kept: asks() }));
    """.replace("KIND", json.dumps(kind)))
    assert out["order"] == "Hola, algo para el lunes" and out["title"] == "Pedidos" and out["box"] == ""
    assert out["asks"] is False and out["blocked"] is False and out["kept"] is False
    assert out["sent"] == 1                                    # nothing else left for a model of the internet
    assert out["said"] == ["> Hola, algo para el lunes", "Se lo paso a Pedidos, el área que elegiste.", "Listo para iniciar: Pedidos."]


LATE = ELSEWHERE + r"""
  let first, second;
  const one = new Promise((resolve) => { first = resolve; }), two = new Promise((resolve) => { second = resolve; });
"""


@needs_node
@pytest.mark.parametrize("back", [False, True], ids=["other_office", "same_office_again"])
@pytest.mark.parametrize("what", ["submit", "cloud", "secret"])
def test_a_late_answer_does_not_free_nor_change_the_new_conversation(what, back):
    out = kit(LATE + """
      const what = WHAT;
      read(async (body) => {
        if (/silla/.test(JSON.stringify(body))) { await two; return reply(NOTHING); }
        if (what === "cloud" && !body.confirm_cloud) return reply(CLOUD);
        if (what === "secret" && !body.approval_id) return reply(SECRET);
        await one; return reply(NOTHING);
      });
      await open(); await send("Hola, algo para el lunes");
      if (what !== "submit") { await waitUntil(asks, 5000, "the question"); click(named(what === "cloud" ? "Enviar" : "Reenviar")); }
      await waitUntil(() => interpreted().length === (what === "submit" ? 1 : 2), 5000, "the text on its way");
      await go("#new/office/shop");
      if (BACK) {
        await go("#new/office/bakery"); await waitUntil(() => allByClass("ns-area-what").length === 2, 5000, "the areas");
        if (what === "secret") { click(named("Editar mensaje")); await pause(60); }      // it still waits here
      }
      await send("Arregla una silla"); await pause(60);
      first(); await pause(200);
      const now = { busy: Boolean(box().disabled), said: said(), box: box().value };
      second(); await free(); await pause(100);
      console.log(JSON.stringify({ ...now, end: said() }));
    """.replace("WHAT", json.dumps(what)).replace("BACK", json.dumps(back)))
    assert out["busy"] is True and out["said"] == [] and out["box"] == "Arregla una silla"
    assert out["end"] == ["> Arregla una silla", "¿Quién lo prepara?"]


@needs_node
@pytest.mark.parametrize("what", ["pick", "list", "failed_list"])
def test_a_workflow_that_is_read_late_does_not_open_in_an_office(what):
    out = kit(LATE + """
      const what = WHAT, early = answer;
      answer = async (call, options) => {
        const mine = what === "pick" ? call.path.endsWith("/inputs") && Boolean(byClass("ns-suggest")) : call.path === "/gui/api/bundles" || call.path === "/gui/api/workflows";
        if (mine) { await one; if (what === "failed_list") return refuse(500, "internal"); }
        return early(call, options);
      };
      read(async (body) => { if (/silla/.test(JSON.stringify(body))) await two; return reply(NOTHING); });
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box"); await pause(100);
      if (what === "pick") { await send("Escribe una carta"); await waitUntil(() => Boolean(byClass("ns-suggest")), 5000, "the cards"); await pause(60);
        click(allElements(byClass("ns-suggest")).find((item) => item.localName === "button" && hasClass(item, "ns-card"))); }
      else { type("/workflow"); await pause(); submit(); }
      await pause(80);
      const going = Boolean(box().disabled);
      await go("#new/office/bakery"); await waitUntil(() => allByClass("ns-area-what").length === 2 && !box().disabled, 5000, "the areas");
      await send("Arregla una silla"); await pause(60);
      first(); await pause(250);
      const now = { busy: Boolean(box().disabled), said: said(), box: box().value };
      second(); await free(); await pause(100);
      console.log(JSON.stringify({ going, ...now, end: said() }));
    """.replace("WHAT", json.dumps(what)))
    assert out["going"] is True and out["busy"] is True and out["said"] == [] and out["box"] == "Arregla una silla"
    assert out["end"] == ["> Arregla una silla", "¿Quién lo prepara?"]


@needs_node
def test_outside_an_office_a_run_that_is_created_late_moves_nobody():
    out = kit(LATE + """
      const early = answer;
      answer = async (call, options) => { if (call.path === "/gui/api/runs" && call.method === "POST") await one; return early(call, options); };
      read(() => reply(NOTHING));
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(box()) && !box().disabled, 5000, "the box"); await pause(100);
      await send("Escribe una carta"); await waitUntil(() => Boolean(byClass("ns-suggest")), 5000, "the cards"); await pause(60);
      click(allElements(byClass("ns-suggest")).find((item) => item.localName === "button" && hasClass(item, "ns-card")));
      await waitUntil(() => box() && !box().disabled && said().length > 3, 5000, "the first question"); await pause(60);
      for (const text of ["Mi vecino", "Cartas", "x"]) { if (summary()) break; await send(text); await pause(120); }
      await waitUntil(() => Boolean(named("Lanzar")) && !named("Lanzar").disabled, 5000, "it can be launched: " + said().join(" | "));
      click(named("Lanzar")); await pause(80);
      render(null, root); location._hash = "#apps";
      first(); await pause(150);
      console.log(JSON.stringify({ hash: location.hash, runs: posts("/gui/api/runs").length }));
    """)
    assert out == {"hash": "#apps", "runs": 1}


@needs_node
def test_leaving_an_office_leaves_its_name_too():
    out = kit(ELSEWHERE + """
      const { saveFollowUpDraft } = await import(__THREAD__);
      const project = async (name) => {
        saveFollowUpDraft({ fromRunId: "run-1", projectName: name, followUpText: "Ordena las entregas", officeId: "bakery", officeArea: "" });
        mount("#new/office/bakery", { mode: "advanced" });
        await waitUntil(() => box()?.value === "Ordena las entregas" && !box().disabled, 5000, "the text"); await pause(300);      // UX-T34: the second time the text is there at once
        await go("#new");
        await send("Escribe una carta"); await waitUntil(() => Boolean(byClass("ns-suggest")), 5000, "the cards"); await pause(60);
        click(allElements(byClass("ns-suggest")).find((item) => item.localName === "button" && hasClass(item, "ns-card")));
        await waitUntil(() => said().length > 3, 5000, "the first question"); await pause(60);
        await send("Mi vecino"); await pause(150);
        return summary() ? "in the summary" : box().value;
      };
      console.log(JSON.stringify([await project("Panadería Luz"), await project("Sitio")]));
    """.replace("__THREAD__", json.dumps((JS / "thread-model.js").as_uri())))
    assert out == ["", "Sitio"]


@needs_node
def test_continuing_a_job_leaves_the_text_that_waited_for_an_area():
    out = kit(ELSEWHERE + """
      read(() => reply(NOTHING));
      await open(); await who("Hola, algo para el lunes");
      await send("/continuar"); await waitUntil(() => said().includes("> /continuar"), 5000, "the jobs"); await free(); await pause(60);
      await who("Buenos días");
      click(area("Menú")); await ready(); await pause(150);
      console.log(JSON.stringify({ order: order() }));
    """)
    assert out == {"order": "Buenos días"}


# --- outside an office ------------------------------------------------------------------------------------------------------

@needs_node
def test_without_an_office_nothing_of_this_is_there():
    out = kit("""
      office.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-6"], efforts: ["high"], enabled: true }];
      office.connections = [{ id: "codex_cli", kind: "executor", enabled: true, available: true }];
      mount("#new");
      await waitUntil(() => Boolean(byId("ns-composer-input")), 5000, "the box");
      await pause(120);
      const simple = { chip: Boolean(chip()), app: Boolean(byId("ns-single-executor-trigger")) || words(root).includes("Codex"), support: calls.filter((call) => call.path.includes("app-step") || call.path.includes("privacy")).length };
      mount("#new", { mode: "advanced" });
      await waitUntil(() => Boolean(byId("ns-composer-input")), 5000, "the box");
      await pause(120);
      console.log(JSON.stringify({ simple, advanced: { chip: Boolean(chip()), picker: Boolean(byClass("ns-picker-slot")) } }));
    """, options=[CODEX])
    assert out["simple"] == {"chip": False, "app": True, "support": 0} and out["advanced"] == {"chip": False, "picker": True}


@needs_node
def test_the_words_are_the_same_in_both_languages_and_say_no_codes():
    out = node("""
      const en = (await import(__EN__)).default, es = (await import(__ES__)).default;
      const mine = Object.keys(en).filter((key) => /^new_session\\.office_(who|start|allow)_/.test(key));
      const holes = (text) => (text.match(/\\{\\w+\\}/g) || []).sort().join();
      console.log(JSON.stringify({ count: mine.length, holes: mine.filter((key) => holes(en[key]) !== holes(es[key] || "")), texts: mine.flatMap((key) => [en[key], es[key]]) }));
    """.replace("__EN__", json.dumps((STATIC_DIR / "i18n/en/new-session.js").as_uri())).replace("__ES__", json.dumps((STATIC_DIR / "i18n/es/new-session.js").as_uri())))
    assert out["count"] >= 50 and out["holes"] == []
    for word in ("workflow", "executor", "mock", "cloud", "permission_required", "ejecutor", "nube"):
        assert not [text for text in out["texts"] if word in text.lower()], word


# --- the real page ---------------------------------------------------------------------------------------------------------

# What is installed is a double, and `__real` says that the server is not in test mode, so nobody is ready then.
INSTALLED = """(() => { const own = window.fetch.bind(window), json = (value) => new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } });
  const real = REAL, options = OPTIONS;
  window.fetch = async (path, init) => {
    const url = String(path);
    if (url.startsWith("/gui/api/composer/options")) return json({ options });
    const answer = await own(path, init);
    return real && url.split("?")[0] === "/gui/api/session" ? json({ ...(await answer.json()), mock: false }) : answer;
  }; })()"""

SHAPE = """(() => {
  const shown = (node) => node.getClientRects().length > 0 && !node.closest(".sr-only"), shell = document.querySelector(".ns-office-chat > .ns-composer-shell")?.getBoundingClientRect();
  const parts = [...document.querySelectorAll(".ns-confirm button, .ns-confirm a.btn, #ns-who-trigger, #ns-who-popover button, #ns-who-popover a.btn, #ns-who-popover select")].filter(shown);
  const menu = document.querySelector("#ns-who-popover")?.getBoundingClientRect(), start = person.button(".ns-confirm", "Empezar") || person.button(".ns-confirm", "Permitir en esta oficina");
  return { over: document.documentElement.scrollWidth - innerWidth, targets: parts.length,
    small: parts.filter((node) => { const box = node.getBoundingClientRect(); return box.height < 44 || box.width < 44; }).map((node) => [node.innerText.trim() || node.className, Math.round(node.getBoundingClientRect().width), Math.round(node.getBoundingClientRect().height)]),
    wide: [...document.querySelectorAll(".ns-confirm *, #ns-who-popover *")].filter(shown).filter((node) => node.getBoundingClientRect().right > innerWidth + 1 || node.getBoundingClientRect().left < -1).map((node) => node.className || node.localName),
    menu: menu && menu.height > 0 ? menu.top >= -1 && menu.bottom <= innerHeight + 1 : null, under: start && shell ? Math.round(start.getBoundingClientRect().bottom - shell.top) : null };
})()"""


@needs_node
@needs_edge
@pytest.mark.parametrize("width, height", [(1280, 800), (375, 812)])
def test_in_edge_the_person_chooses_allows_and_starts(pilot, tmp_path, width, height):
    from tests.test_chat_switch_flow import PERSON, Edge, Page
    shots = os.environ.get("MAF_EDGE_SHOTS", "")
    options = [CODEX, {**CLAUDE, "available": False, "selectable": False, "reason": "consent_required"},
               {**COPILOT, "available": False, "selectable": False, "reason": "executor_unavailable"}]
    edge = Edge(tmp_path / "profile")
    shapes = {}

    class Screen(Page):
        def __init__(self, real: bool):
            self.edge = edge
            self.id = edge.ask("open", scripts=["try { localStorage.setItem('multiagent.gui.language', 'es') } catch (_) { /* about:blank */ }", PERSON,
                                                INSTALLED.replace("REAL", json.dumps(real)).replace("OPTIONS", json.dumps([] if real else options))])
            self.address = f"{pilot.base}/gui/#token={pilot.token}" + ("" if real else f"&approval={START_CODE}")

        def start(self):                                       # this list of chats is still empty, so it waits for the box
            self.look(width, height, "light")
            self.cdp("Page.navigate", url=self.address)
            self.until("person.shown(document.querySelector('#ns-composer-input')) && !location.hash.includes('token')")
            return self

        def shot(self, name: str):
            shapes[name] = self.get(SHAPE)
            if shots:
                import base64
                (Path(shots) / f"{width}-{name}.png").write_bytes(base64.b64decode(self.cdp("Page.captureScreenshot", format="png")["data"]))

        def key(self, name: str, code: int, modifiers: int = 0):
            for kind in ("rawKeyDown", "keyUp"):
                self.cdp("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code, modifiers=modifiers)

        def office(self):
            self.look(width, height, "light")
            self.get(f"location.hash = '#new/office/{OFFICE}'")
            self.until("document.querySelectorAll('.ns-area-what').length === 4 && !document.querySelector('.ns-area').disabled")

        def says(self, text: str):
            self.until(f"document.body.innerText.includes({json.dumps(text)})", 40)

    try:
        screen = Screen(False).start()
        screen.office()
        screen.until("person.text('#ns-who-trigger').endsWith('Codex')")
        # The whole menu with the keyboard: it opens, the arrows skip the rows that are off, and the focus comes back to the button.
        screen.get("document.querySelector('#ns-who-trigger').focus()")
        screen.enter()
        screen.until("person.all('#ns-who-popover .ns-auto-option').length === 5")
        screen.shot("1-menu")
        rows = screen.get("[...document.querySelectorAll('#ns-who-popover .ns-auto-option')].map((node) => [node.innerText.trim().split('\\n')[0], node.disabled])")
        screen.until("document.querySelector('#ns-who-popover').contains(document.activeElement)")
        walked = []
        for _ in range(4):
            walked.append(screen.get("document.activeElement.innerText.trim().split('\\n')[0]"))
            screen.key("ArrowDown", 40)
        for _ in range(6):
            if screen.get("document.activeElement.innerText.trim().split('\\n')[0]") == "Texto de ejemplo":
                break
            screen.key("ArrowDown", 40)
        screen.enter()
        screen.until("person.text('#ns-who-trigger').endsWith('Texto de ejemplo') && document.activeElement.id === 'ns-who-trigger'")
        screen.press(".ns-area")
        screen.until("Boolean(document.querySelector('.ns-area-tag'))")
        screen.write("#ns-composer-input", "Explica en dos frases qué es un punto de acceso Wi-Fi")
        screen.enter()
        screen.says("Todo listo.")
        screen.until("document.activeElement.id === 'ns-composer-input'")
        screen.shot("2-modelo")
        screen.press("#ns-who-trigger")
        screen.until("person.press([...document.querySelectorAll('#ns-who-popover .ns-auto-option')].find((node) => node.innerText.trim().startsWith('Codex')))")
        screen.says("¿Permitirlo en esta oficina?")
        # Choosing brings its question into view: its button is not left under the box.
        screen.until("(() => { const node = person.button('.ns-allow', 'Permitir en esta oficina');"
                     " return Boolean(node) && node.getBoundingClientRect().bottom <= document.querySelector('.ns-composer').getBoundingClientRect().top; })()")
        screen.shot("3-permiso")
        screen.button(".ns-confirm", "Ahora no")
        screen.says("Sin tu permiso, Codex no puede hacerlo.")
        screen.button(".ns-confirm", "Permitir en esta oficina")
        screen.says("Todo listo.")
        focus = screen.get("document.activeElement.className")
        screen.shot("4-app")
        assert pilot.launches == [] and pilot.services.runs.list() == []
        screen.button(".ns-confirm", "Empezar")
        screen.says("Codex está preparando tu texto")
        screen.shot("5-esperando")
        (tmp_path / "go-1").write_text("go")
        screen.says(VERSIONS[0])
        screen.until("Boolean(person.button('body', 'Usar este texto'))")
        screen.shot("6-texto")
        problems = [entry for entry in screen.seen()["log"] if entry[0] in ("exception", "error")]
        real = Screen(True).start()
        real.office()
        real.press(".ns-area")
        real.write("#ns-composer-input", "Explica qué es un punto de acceso")
        real.enter()
        real.says("No hay ninguna app ni modelo listos.")
        real.shot("7-nadie-listo")
        text = real.get("person.text('.ns-confirm')")
        problems += [entry for entry in real.seen()["log"] if entry[0] in ("exception", "error")]
    finally:
        edge.close()
    assert dict(rows) == {"Texto de ejemplo": False, "Codex": False, "Claude": True, "Copilot": True, "Hacerlo a mano": False}
    assert {"Codex", "Hacerlo a mano"} <= set(walked) and not {"Claude", "Copilot"} & set(walked)
    assert "ns-confirm" in focus and "Listo" not in text and "Todo listo" not in text and problems == []
    for name, shape in shapes.items():
        where = (width, name, shape)
        assert shape["over"] <= 0 and shape["small"] == [] and shape["wide"] == [], where
        assert shape["menu"] in (None, True), where
        if name in ("2-modelo", "3-permiso", "4-app"):                      # the button that starts is not under the box
            assert shape["under"] is not None and shape["under"] <= 0, where

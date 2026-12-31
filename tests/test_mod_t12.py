# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""MOD-T12: each app box shows its models count, when they were read, new/retired models, and a per-app Refresh button."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services import app_ways
from tests.test_exa_t27 import _row
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_mod_t10 import (
    AGY,
    AGY_MODELS,
    CODEX,
    CODEX_ROWS,
    agy_text,
    box as server_box,  # noqa: F401 - pytest fixture
    open_page,
    read_all,
)
from tests.test_ux_t23 import CLOCK

APPS = STATIC_DIR / "extensions" / "apps"
JS = STATIC_DIR / "js"
VENDOR = STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

FORBIDDEN_SIMPLE = re.compile(r"\b(?:CLI|ACP|MCP|API|JSON|MOCK|agy|prompt|workflow)\b", re.I)
EMPTY = {"read_at": None, "models": [], "new": [], "retired": [], "reason": None, "reading": False}
SAVED = {**EMPTY, "read_at": "2026-12-30T22:09:00Z", "models": ["gpt-6-luna", "gpt-6-codex"]}
NOW = "2026-12-31T22:30:00Z"

PAGE = DOM_PRELUDE + CLOCK + f"""
Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
globalThis.setInterval = () => 0;
const {{ setCurrentMode }} = await import({json.dumps((JS / "gui-mode.js").as_uri())});
const {{ setLanguage }} = await import({json.dumps((JS / "i18n.js").as_uri())});
const {{ AppsView }} = await import({json.dumps((APPS / "index.js").as_uri())});
const {{ AgentBox }} = await import({json.dumps((APPS / "agent-box.js").as_uri())});
const {{ render, html }} = await import({json.dumps(VENDOR.as_uri())});
const {{ RENEW_AGAIN_MS, RENEW_TRIES }} = await import({json.dumps((JS / "renewing-read.js").as_uri())});
""" + r"""
// The pause before the page asks again waits until the test ends it.
const pauses = new Map(); let pauseId = 2e9;
const setBefore = globalThis.setTimeout, clearBefore = globalThis.clearTimeout;
globalThis.setTimeout = (run, delay = 0, ...rest) => {
  if (delay !== RENEW_AGAIN_MS) return setBefore(run, delay, ...rest);
  pauses.set(++pauseId, run); return pauseId;
};
globalThis.clearTimeout = (id) => { if (!pauses.delete(id)) clearBefore(id); };
const endPause = async () => { const due = [...pauses.values()]; pauses.clear(); due.forEach((run) => run()); await settle(); };
const calls = [];
const held = [];
const hold = new Set();
const server = {};
const keyOf = (path) => {
  if (path.includes("/connections/models/refresh")) return "models_refresh";
  const check = /connections\/([a-z_]+)\/check/.exec(path);
  if (check) return "check:" + check[1];
  if (path.includes("/connections?cached=1")) return "snapshot";
  if (path.includes("/connections/discovery")) return "discovery";
  if (path.includes("/executors/activations")) return "activations";
  if (path.includes("/setup/status")) return "setup";
  if (path.includes("/composer/options")) return "options";
  return path;
};
const reply = (payload, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => payload });
globalThis.fetch = (path, options = {}) => {
  const key = keyOf(String(path));
  const body = options.body ? JSON.parse(options.body) : null;
  calls.push({ method: options.method || "GET", key, path: String(path), body });
  if (hold.has(key)) {
    return new Promise((resolve, reject) => held.push({
      key, body,
      answer: (payload, status = 200) => resolve(reply(payload, status)),
      fail: () => reject(new Error("network down")),
    }));
  }
  const value = server[key];
  const resolved = typeof value === "function" ? value(body, String(path)) : value ?? {};
  if (resolved && resolved.__error) return Promise.resolve(reply(resolved.payload || {}, resolved.status || 500));
  return Promise.resolve(reply(resolved));
};
const take = async (key) => {
  await waitUntil(() => held.some((item) => item.key === key), 5000, "request " + key);
  return held.splice(held.findIndex((item) => item.key === key), 1)[0];
};
const settle = () => new Promise((resolve) => realSet(resolve, 150));
const root = document.createElement("div");
const wait = () => allElements(root).find((node) => hasClass(node, "wait")) || null;
const parts = (scope, name) => allElements(scope).filter((node) => hasClass(node, name));
const boxes = () => parts(root, "apps-box");
const nameOf = (scope) => words(parts(scope, "apps-card-name")[0]);
const box = (name) => boxes().find((node) => nameOf(node) === name);
const words = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
const buttons = (scope) => allElements(scope).filter((node) => node.localName === "button");
const button = (scope, label) => buttons(scope).find((node) => words(node) === label);
const open = (mode, language = "en") => { setCurrentMode(mode); setLanguage(language); render(html`<${AppsView} token="fake" />`, root); };
const load = async (count, language = "en") => { open("simple", language); await waitUntil(() => boxes().length === count && !wait(), 5000, "boxes"); await settle(); };
const section = (name) => parts(box(name), "apps-box-models")[0];
const refresh = (name) => parts(box(name), "apps-box-refresh")[0];
const waits = (name) => refresh(name).disabled === true || refresh(name).getAttribute("aria-disabled") === "true";
const look = (name) => ({ button: words(refresh(name)), waits: waits(name), text: words(section(name)) });
const said = (name) => allElements(section(name)).filter((node) => node.getAttribute("role") === "status").map(words);
const asked = (key) => calls.filter((call) => call.key === key).length;
"""


def run_node(script: str, now_iso: str = NOW):
    clock_patch = f"""
const _RealDate = Date;
const _fixedNow = _RealDate.parse({json.dumps(now_iso)});
const _wallStart = _RealDate.now();
globalThis.Date = class FixedDate extends _RealDate {{
  constructor(...args) {{ super(...(args.length ? args : [_fixedNow])); }}
  static now() {{ return _fixedNow + (_RealDate.now() - _wallStart); }}
}};
"""
    done = subprocess.run(
        [NODE, "--input-type=module"],
        input=clock_patch + script,
        capture_output=True, text=True, encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def base_page_js_static(claude_models: list[str] | None = None,
                        acp_agents: list[dict] | None = None, recipes: list[dict] | None = None):
    options = []
    if claude_models is not None:
        options.append({"id": "claude_cli", "kind": "app", "models": claude_models, "default_model": claude_models[0] if claude_models else None})
    return {
        "activations": {"executors": [{"id": id_, "state": "active"} for id_ in ("claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli")]},
        "setup": {"allow_launch": True, "console_supported": True, "help_links": {}, "plans": {}},
        "options": {"options": options},
        "/gui/api/acp-agents": {"agents": acp_agents or []},
        "/gui/api/cli-recipes": {"recipes": recipes or []},
    }


def base_page_payload(snapshot: dict, *, claude_models: list[str] | None = None,
                      acp_agents: list[dict] | None = None, recipes: list[dict] | None = None):
    static = base_page_js_static(claude_models=claude_models, acp_agents=acp_agents, recipes=recipes)
    return f"""
      Object.assign(server, {{
        snapshot: {json.dumps(snapshot)},
        activations: {json.dumps(static["activations"])},
        discovery: {{ answer: "accepted", at: {json.dumps(snapshot["connections"][0]["checked_at"])}, presets: [], reads: {{}} }},
        setup: {json.dumps(static["setup"])},
        options: {json.dumps(static["options"])},
        "/gui/api/acp-agents": {json.dumps(static["/gui/api/acp-agents"])},
        "/gui/api/cli-recipes": {json.dumps(static["/gui/api/cli-recipes"])},
      }});
    """


def simple_snapshot(app_models: dict, *, now_iso: str = NOW, extra_agents=()):
    row = lambda id_: {"id": id_, "kind": "executor", "measured": True, "installed": True, "session": "signed_in",
                       "available": True, "enabled": True, "notice_accepted": True, "checked_at": now_iso}
    rows = [row("claude_cli"), row("codex_cli"), row("codex_acp"), row("copilot_cli"), row("antigravity_cli")]
    for agent in extra_agents:
        for way in agent.get("ways", []):
            if way.get("connection_id"):
                rows.append(row(way["connection_id"]))
    return {"connections": rows, "agents": [*app_ways.agents_view(), *extra_agents], "app_models": app_models}


# --- 1. What the box says of a list (the pure model) ------------------------------------------------------------------------

def view(entry: dict, language: str = "en", now: str = NOW, **reader):
    return run_node(f"""
      const {{ setLanguage }} = await import({json.dumps((JS / "i18n.js").as_uri())});
      const {{ modelsView }} = await import({json.dumps((APPS / "agent-box-model.js").as_uri())});
      setLanguage({json.dumps(language)});
      console.log(JSON.stringify(modelsView({{ name: "Copilot", models: [], reader: {json.dumps({"entry": entry, **reader})}, now: new Date({json.dumps(now)}) }})));
    """)


@needs_node
@pytest.mark.parametrize("language, today, before", [
    ("en", "Read from Copilot today, 22:09", "Read from Copilot on Dec 30, 22:09"),
    ("es", "Leídos de Copilot hoy, 22:09", "Leídos de Copilot el 30 dic, 22:09"),
])
def test_the_time_of_a_list_is_today_or_a_day(language, today, before):
    assert view({**SAVED, "read_at": "2026-12-31T22:09:00Z"}, language)["read"] == today
    assert view(SAVED, language)["read"] == before


@needs_node
def test_an_app_with_the_level_in_the_name_is_shown_by_model():
    out = view({**SAVED, "models": [
        "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low", "gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh",
        "gemini-4-neon-low", "gemini-4-neon-medium", "gemini-pro-orchestrator", "gemini-pro-orchestrator-neon"],
        "new": ["gemini-4-neon-low", "gemini-4-neon-medium", "gemini-4-hydrogen-xhigh"],
        "retired": ["gemini-4-argon-low", "gemini-4-argon-high", "gemini-3.8-flash-medium", "gemini-4-hydrogen-max"]}, grouped=True)
    assert out["items"] == [
        {"name": "gemini-4-hydrogen", "isNew": False},         # one more level does not make a model new
        {"name": "gemini-4-neon", "isNew": True},
        {"name": "gemini-pro-orchestrator", "isNew": False},
        {"name": "gemini-pro-orchestrator-neon", "isNew": False},
    ]
    assert out["retired"] == ["gemini-4-argon", "gemini-3.8-flash"]                 # one level less does not retire it


@needs_node
def test_only_the_server_says_what_is_new():
    """The server keeps the date of each model (NEW_FOR); the page has no second count, so its clock and the age of the list do not matter."""
    out = view({**SAVED, "new": ["gpt-6-codex"]}, now="2027-01-20T09:00:00Z")
    assert [item["name"] for item in out["items"] if item["isNew"]] == ["gpt-6-codex"]


# --- 2. End-to-end with the real MOD-T10 server + AppsView (Criteria 1-5) -------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_real_server_models_show_count_read_time_new_for_seven_days_retired_and_claude_families(server_box, lang):
    read_time = datetime(2026, 12, 31, 22, 9, tzinfo=timezone.utc)
    server_box.now = read_time
    read_all(server_box)

    # Second reading 1 hour later: adds a new model in Codex & Antigravity, retires old ones
    second_read = read_time + timedelta(hours=1)
    server_box.now = second_read
    server_box.apps.codex = [r for r in [*CODEX_ROWS, _row("gpt-8-new", ("low", "high"))] if r["model"] != "gpt-6.1-sol"]
    server_box.apps.agy = agy_text([m for m in AGY_MODELS if not m.startswith("gemini-helium")] + ["gemini-5-first-low", "gemini-5-first-high"])
    server_box.services.connections.refresh_models(CODEX)
    server_box.services.connections.refresh_models(AGY)

    snap_within_week = open_page(server_box, cached=1)
    # Advance server clock to 6d 23h after second_read -> still within 7*24h
    server_box.now = second_read + timedelta(days=6, hours=23)
    snap_still_new = open_page(server_box, cached=1)
    # Advance server clock to exactly 7*24h after second_read -> "New" expires
    server_box.now = second_read + timedelta(days=7)
    snap_expired = open_page(server_box, cached=1)

    static_payload = base_page_js_static(claude_models=["opus", "sonnet", "haiku", "fable"])
    out = run_node(PAGE + f"""
      const staticPayload = {json.dumps(static_payload)};
      const readScenario = async (snapshot) => {{
        render(null, root);
        Object.assign(server, staticPayload, {{
          snapshot,
          discovery: {{ answer: "accepted", at: snapshot.connections[0].checked_at, presets: [], reads: {{}} }},
        }});
        open("simple", {json.dumps(lang)});
        await waitUntil(() => boxes().length === 4 && !wait(), 5000, "boxes"); await settle();
        const copilotText = words(box("Copilot"));
        const codexNew = parts(box("Codex"), "apps-box-model-badge").map(words);
        const codexRetired = words(parts(box("Codex"), "apps-box-retired")[0]);
        const agyHead = words(parts(box("Antigravity"), "apps-box-models-head")[0]);
        const moreBtn = allElements(box("Antigravity")).find((n) => hasClass(n, "apps-box-more"));
        const moreLabel = words(moreBtn);
        moreBtn.emit("click"); await settle();
        const agyChips = parts(box("Antigravity"), "apps-box-model").map(words);
        const agyNew = parts(box("Antigravity"), "apps-box-model-badge").map(words);
        const agyRetired = words(parts(box("Antigravity"), "apps-box-retired")[0]);
        const claudeModels = words(parts(box("Claude"), "apps-box-models")[0]);
        const claudeButtons = buttons(parts(box("Claude"), "apps-box-models")[0]).map(words);
        return {{ copilotText, codexNew, codexRetired, agyHead, moreLabel, agyChips, agyNew, agyRetired, claudeModels, claudeButtons }};
      }};
      const initial = await readScenario({json.dumps(snap_within_week)});
      const day6 = await readScenario({json.dumps(snap_still_new)});
      const day7 = await readScenario({json.dumps(snap_expired)});
      console.log(JSON.stringify({{ initial, day6, day7 }}));
      render(null, root);
    """, now_iso=second_read.isoformat())

    s_init = out["initial"]
    if lang == "en":
        assert "Models: 16 · Read from Copilot today, 22:09 · Refresh" in s_init["copilotText"]
        assert s_init["codexNew"] == ["New"]
        assert s_init["codexRetired"] == "Retired: gpt-6.1-sol"
        assert s_init["agyHead"].startswith("Models: 8 · Read from Antigravity today, 23:09 · Refresh")
        assert s_init["moreLabel"] == "and 5 more"
        assert s_init["agyNew"] == ["New"]
        assert s_init["agyRetired"] == "Retired: gemini-helium"
        assert "Claude always uses the current version of each family." in s_init["claudeModels"]
        assert "Read from" not in s_init["claudeModels"] and "Refresh" not in s_init["claudeButtons"]
    else:
        assert "Modelos: 16 · Leídos de Copilot hoy, 22:09 · Actualizar" in s_init["copilotText"]
        assert s_init["codexNew"] == ["Nuevo"]
        assert s_init["codexRetired"] == "Retirados: gpt-6.1-sol"
        assert s_init["agyHead"].startswith("Modelos: 8 · Leídos de Antigravity hoy, 23:09 · Actualizar")
        assert s_init["moreLabel"] == "y 5 más"
        assert s_init["agyNew"] == ["Nuevo"]
        assert s_init["agyRetired"] == "Retirados: gemini-helium"
        assert "Claude usa siempre la versión actual de cada familia." in s_init["claudeModels"]
        assert "Leídos de" not in s_init["claudeModels"] and "Actualizar" not in s_init["claudeButtons"]
    # Antigravity groups 23 variants -> 8 base models (none ending with -low/-medium/-high/-xhigh)
    assert len(s_init["agyChips"]) == 8
    assert not [c for c in s_init["agyChips"] if re.search(r"-(?:low|medium|high|xhigh|max)\b", c)]
    # 6d 23h still shows New; 7d clears New: only the clock of the server moved
    assert out["day6"]["codexNew"] == (["New"] if lang == "en" else ["Nuevo"])
    assert out["day7"]["codexNew"] == [] and out["day7"]["agyNew"] == []


# --- 3. Refresh behavior: per-app only, "Reading...", failure & no-reading-yet (Criteria 4 & Notes) ------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_refresh_reads_only_that_app_shows_reading_and_handles_failures_with_or_without_saved_date(lang):
    snap = simple_snapshot({"codex_cli": SAVED, "copilot_cli": EMPTY,
                            "antigravity_cli": {**SAVED, "read_at": "2026-12-31T21:00:00Z", "models": ["gemini-4-hydrogen-medium"]}})
    refresh_lbl = "Refresh" if lang == "en" else "Actualizar"
    reading_lbl = "Reading…" if lang == "en" else "Leyendo…"

    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      hold.add("models_refresh");
      open("simple", {json.dumps(lang)});
      await waitUntil(() => boxes().length === 4 && !wait(), 5000, "boxes"); await settle();
      const foldAll = () => boxes().forEach((b) => {{ const t = parts(b, "apps-box-toggle")[0]; if (t.getAttribute("aria-expanded") === "false") t.emit("click"); }});
      foldAll(); await settle();
      const before = {{ copilot: words(parts(box("Copilot"), "apps-box-models")[0]), codex: words(parts(box("Codex"), "apps-box-models")[0]) }};
      calls.length = 0;

      // 1. Copilot has no saved reading yet: press Refresh and fail -> "Could not read." without date
      button(box("Copilot"), {json.dumps(refresh_lbl)}).emit("click");
      const req1 = await take("models_refresh"); await settle();
      const during1 = {{
        calls: calls.map((c) => [c.method, c.key, c.body]),
        copilot: look("Copilot"), codex: look("Codex"), said: said("Copilot"),
        keepsFocus: refresh("Copilot").getAttribute("aria-disabled") === "true" && !refresh("Copilot").disabled,
      }};
      refresh("Copilot").emit("click"); await settle();
      during1.presses = asked("models_refresh");
      req1.answer({{ apps: {{ copilot_cli: {{ ...{json.dumps(EMPTY)}, reason: "failed" }} }} }});
      await waitUntil(() => !waits("Copilot"), 5000, "done 1"); await settle();
      const failedEmpty = look("Copilot").text, saidFailed = said("Copilot");

      // 2. Press Refresh on Copilot again and succeed -> Copilot updates, Codex stays unchanged
      button(box("Copilot"), {json.dumps(refresh_lbl)}).emit("click");
      const req2 = await take("models_refresh");
      req2.answer({{ apps: {{ copilot_cli: {{ read_at: "2026-12-31T22:09:00Z", models: ["gpt-6-luna", "gpt-6.1-luna"], new: ["gpt-6.1-luna"], retired: [], reason: null, reading: false }} }} }});
      await waitUntil(() => parts(box("Copilot"), "apps-box-model").length === 2, 5000, "updated"); await settle();
      const afterSuccess = look("Copilot").text, saidDone = said("Copilot"), saidOther = said("Codex");

      // 3. Press Refresh on Codex (from Dec 30) and fail via HTTP 500 -> keeps previous list and shows Dec 30 date
      button(box("Codex"), {json.dumps(refresh_lbl)}).emit("click");
      const req3 = await take("models_refresh");
      req3.answer({{ detail: {{ message: "boom" }} }}, 500);
      await waitUntil(() => !waits("Codex"), 5000, "done 3"); await settle();
      const codexFailed = {{
        text: words(parts(box("Codex"), "apps-box-models")[0]),
        chips: parts(box("Codex"), "apps-box-model").map(words),
        others: calls.filter((c) => c.key !== "models_refresh").length,
      }};

      console.log(JSON.stringify({{ before, during1, failedEmpty, saidFailed, afterSuccess, saidDone, saidOther, codexFailed }}));
      render(null, root);
    """)

    assert out["during1"]["calls"] == [["POST", "models_refresh", {"app": "copilot_cli"}]]
    assert out["during1"]["copilot"]["button"] == reading_lbl and out["during1"]["copilot"]["waits"] is True
    assert out["during1"]["codex"]["button"] == refresh_lbl and out["during1"]["codex"]["waits"] is False
    assert out["during1"]["keepsFocus"] is True and out["during1"]["presses"] == 1   # it waits without losing the focus, and asks once
    # The line that a screen reader hears is there from the start, and it speaks only when a reading ends well.
    assert out["during1"]["said"] == [""] and out["saidFailed"] == [""] and out["saidOther"] == [""]
    assert out["saidDone"] == ["List updated." if lang == "en" else "Lista actualizada."]
    if lang == "en":
        assert "No models read yet · Refresh" in out["before"]["copilot"]
        assert "Could not read." in out["failedEmpty"] and "Keeping the list" not in out["failedEmpty"]
        assert "Models: 2 · Read from Copilot today, 22:09 · Refresh" in out["afterSuccess"]
        assert "Could not read. Keeping the list from Dec 30, 22:09." in out["codexFailed"]["text"]
    else:
        assert "Todavía no se han leído los modelos · Actualizar" in out["before"]["copilot"]
        assert "No se pudieron leer." in out["failedEmpty"] and "Sigue la lista" not in out["failedEmpty"]
        assert "Modelos: 2 · Leídos de Copilot hoy, 22:09 · Actualizar" in out["afterSuccess"]
        assert "No se pudieron leer. Sigue la lista del 30 dic, 22:09." in out["codexFailed"]["text"]
    assert out["codexFailed"]["chips"] == ["gpt-6-luna", "gpt-6-codex"]
    assert out["codexFailed"]["others"] == 0   # never reloaded other endpoints or other apps


@needs_node
def test_while_an_app_is_being_read_the_page_asks_again_and_takes_only_its_models():
    snap = simple_snapshot({"codex_cli": {**SAVED, "reading": True}, "copilot_cli": {**EMPTY, "reading": True}, "antigravity_cli": EMPTY})
    later = deepcopy(snap)
    later["app_models"] = {"codex_cli": {**SAVED, "read_at": "2026-12-31T22:29:00Z", "models": ["gpt-7-new"]},
                           "copilot_cli": {**EMPTY, "reading": True}, "antigravity_cli": {**SAVED, "models": ["gemini-4-hydrogen-low"]}}
    later["connections"] = [{**row, "available": False, "reason": "limit_reached"} for row in later["connections"]]
    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      const later = {json.dumps(later)};
      await load(4);
      const chips = () => boxes().map((node) => words(parts(node, "status-chip")[0]));
      const out = {{ before: [look("Codex"), look("Copilot"), look("Antigravity")], chips: chips() }};
      refresh("Codex").emit("click"); await settle(); out.pressed = asked("models_refresh");

      server.snapshot = later; await endPause();
      out.after = [look("Codex"), look("Copilot"), look("Antigravity")]; out.chipsAfter = chips();
      server.snapshot = {{ __error: true }}; await endPause();                    // an answer that is lost is one try
      out.lost = look("Copilot");
      server.snapshot = later;
      let tries = 2;
      while (pauses.size && tries < 40) {{ await endPause(); tries += 1; }}
      out.tries = [tries, RENEW_TRIES]; out.end = look("Copilot"); out.snapshots = asked("snapshot");

      // The person presses «Refresh» on one app while another is being read: the answer of that press stays.
      render(null, root); calls.length = 0;
      server.snapshot = {{ ...{json.dumps(snap)}, app_models: {{ codex_cli: {json.dumps({**SAVED, "reading": True})}, copilot_cli: {json.dumps(EMPTY)} }} }};
      server.models_refresh = {{ apps: {{ copilot_cli: {json.dumps({**EMPTY, "reason": "no_session"})} }} }};
      await load(4); refresh("Copilot").emit("click"); await settle();
      out.pressedText = look("Copilot").text; await endPause(); out.stays = look("Copilot").text;

      // The page goes away: nothing is asked again, and an answer that comes late changes nothing.
      hold.add("snapshot"); const due = endPause(); const late = await take("snapshot"); await due;
      render(null, root); await settle(); const before = asked("snapshot");
      late.answer(later); await settle(); await endPause();
      out.gone = [pauses.size, asked("snapshot") - before];
      console.log(JSON.stringify(out));
    """)
    assert [(row["button"], row["waits"]) for row in out["before"]] == [("Reading…", True), ("Reading…", True), ("Refresh", False)]
    assert out["pressed"] == 0
    codex, copilot, agy = out["after"]
    assert "Read from Codex today, 22:29" in codex["text"] and "gpt-7-new" in codex["text"] and codex["button"] == "Refresh" and codex["waits"] is False
    assert copilot["button"] == "Reading…" and out["lost"]["button"] == "Reading…"
    assert agy == out["before"][2]                                 # nobody was reading it: what its box says stays
    assert out["chipsAfter"] == out["chips"]                       # never the rows: each check already updates its own
    assert out["tries"][0] == out["tries"][1] and out["snapshots"] == 1 + out["tries"][1]
    assert out["end"]["button"] == "Refresh" and out["end"]["waits"] is False and "No models read yet" in out["end"]["text"]
    assert "Sign in to the app first." in out["pressedText"] and out["stays"] == out["pressedText"]
    assert out["gone"] == [0, 0]


@needs_node
def test_a_list_is_said_to_be_updated_only_when_a_newer_one_came():
    slow = {**SAVED, "reading": True}                              # the server answers the press while its reading still runs
    snap = simple_snapshot({"codex_cli": SAVED})
    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      const answer = (entry) => ({{ ...{json.dumps(snap)}, app_models: {{ codex_cli: entry }} }});
      server.models_refresh = {{ apps: {{ codex_cli: {json.dumps(slow)} }} }};
      await load(4); server.snapshot = answer({json.dumps(slow)});
      const press = async () => {{ refresh("Codex").emit("click"); await settle(); }};
      await press(); const out = {{ waits: look("Codex"), pauses: pauses.size }};
      for (let i = 0; i < RENEW_TRIES; i += 1) await endPause();
      out.never = [waits("Codex"), said("Codex"), pauses.size];
      await press(); server.snapshot = answer({json.dumps({**SAVED, "read_at": "2026-12-31T22:29:00Z"})}); await endPause();
      out.came = [waits("Codex"), said("Codex"), pauses.size];
      console.log(JSON.stringify(out));
      render(null, root);
    """)
    assert out["waits"]["waits"] is True and out["pauses"] == 1
    assert out["never"] == [False, [""], 0]
    assert out["came"] == [False, ["List updated."], 0]


FAILED = {
    "en": ("Could not read.", "Keeping the list from Dec 30, 22:09.", "Keeping the list from today, 21:00."),
    "es": ("No se pudieron leer.", "Sigue la lista del 30 dic, 22:09.", "Sigue la lista de hoy, 21:00."),
}
NEXT = {   # only what the person can do about it, in the words the program already uses
    "en": {"consent_required": "To read them, allow “Search for apps on this computer” on this page.",
           "mock_mode": "You are in test mode: switch to real models to read them.", "no_session": "Sign in to the app first."},
    "es": {"consent_required": "Para leerlos, permite «Buscar apps en este equipo» en esta página.",
           "mock_mode": "Estás en modo de prueba: para leerlos, pasa a modelos reales.", "no_session": "Primero inicia sesión en la app."},
}


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_a_failure_always_begins_with_the_same_words_and_adds_only_what_to_do(language):
    failed, kept, kept_today = FAILED[language]
    reasons = ["failed", "timed_out", "oversized", "unreadable", "empty", "not_found", "not_measured", "not_installed", "closing", "odd_code",
               *NEXT[language]]
    today = {**SAVED, "read_at": "2026-12-31T21:00:00Z"}
    snap = simple_snapshot({"codex_cli": SAVED, "copilot_cli": EMPTY, "antigravity_cli": today})
    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      const entries = {json.dumps({"codex_cli": SAVED, "copilot_cli": EMPTY, "antigravity_cli": today})}, out = {{}};
      const {{ default: dict }} = await import({json.dumps((APPS / "i18n.js").as_uri())});
      let reason = null;
      server.models_refresh = (body) => ({{ apps: {{ [body.app]: {{ ...entries[body.app], reason }} }} }});
      await load(4, {json.dumps(language)});
      const error = (name) => parts(section(name), "apps-box-models-error").map((node) => [node.getAttribute("role"), words(node)]);
      for (reason of {json.dumps(reasons)}) {{
        for (const name of ["Codex", "Copilot", "Antigravity"]) refresh(name).emit("click");
        await settle(); out[reason] = [error("Codex"), error("Copilot"), error("Antigravity")];
      }}
      const answers = server.models_refresh;                       // no answer at all: the cause of the time before says nothing of this one
      reason = "no_session"; refresh("Codex").emit("click"); await settle();
      server.models_refresh = {{ __error: true }}; refresh("Codex").emit("click"); await settle(); out.lost = error("Codex");
      server.models_refresh = answers;
      reason = null; refresh("Codex").emit("click"); await settle(); out.good = error("Codex");
      out.permission = dict[{json.dumps(language)}]["ext.apps.discovery.title"];
      console.log(JSON.stringify(out)); render(null, root);
    """)
    for reason in reasons:
        more = f" {NEXT[language][reason]}" if reason in NEXT[language] else ""
        assert out[reason] == [[["alert", f"{failed} {kept}{more}"]], [["alert", f"{failed}{more}"]], [["alert", f"{failed} {kept_today}{more}"]]], reason
    assert out["lost"] == [["alert", f"{failed} {kept}"]]
    assert out["good"] == [] and out["permission"] in NEXT[language]["consent_required"]


# --- 4. Server-driven reader visibility & person-added apps have no section (Note 3) ---------------------------------------

@needs_node
def test_only_server_declared_readers_get_the_models_section_and_own_apps_keep_none():
    newcomer = {"id": "newcomer", "name": "Newcomer", "ways": [{"kind": "tasks", "connection_id": "newcomer_cli", "recommended": True, "status": "connected"}]}
    plain = {"id": "plain", "name": "Plain", "ways": [{"kind": "tasks", "connection_id": "plain_cli", "recommended": True, "status": "connected"}]}
    snap = simple_snapshot({
        "codex_cli": {"read_at": None, "models": [], "new": [], "retired": [], "reason": None, "reading": False},
        "newcomer_cli": {"read_at": "2026-12-31T22:09:00Z", "models": ["alpha", "beta"], "new": [], "retired": [], "reason": None, "reading": False},
    }, extra_agents=[newcomer, plain])
    out = run_node(PAGE + f"""
      {base_page_payload(snap, claude_models=[])}
      open("simple", "en");
      await waitUntil(() => boxes().length === 6 && !wait(), 5000, "all boxes"); await settle();
      const info = (name) => ({{
        sections: parts(box(name), "apps-box-models").length,
        text: words(parts(box(name), "apps-box-models")[0]),
        refresh: parts(box(name), "apps-box-refresh").length,
      }});
      const appsResult = {{
        codex: info("Codex"),
        newcomer: info("Newcomer"),
        plain: info("Plain"),
        claude: info("Claude"),
      }};
      // Also verify an own/recipe AgentBox called directly with models=[] (the contract used by add-agent.js & recipe.js)
      const ownHost = document.createElement("div");
      const ownBox = {{
        id: "own_tool", key: "own_tool", name: "My Agent",
        chip: {{ status: "active", label: "Active", tone: "ok" }},
        asks: false, quota: [], quotaShort: null, warning: null, notice: null,
        items: [{{ id: "own_tool" }}],
        ways: [{{ id: "own_tool", label: "App", kind: "tasks", recommended: false, hasKey: false }}],
      }};
      const ownRows = new Map([["own_tool", {{ step: () => html`<p>Own</p>` }}]]);
      render(html`<${{AgentBox}} box=${{ownBox}} mode="simple" models=${{[]}} defaults="" rows=${{ownRows}}
        startOpen=${{true}} tech=${{false}} setTech=${{() => {{}}}} onService=${{() => {{}}}} />`, ownHost);
      const own = {{
        sections: parts(ownHost, "apps-box-models").length,
        text: words(parts(ownHost, "apps-box-models")[0]),
        refresh: parts(ownHost, "apps-box-refresh").length,
      }};
      render(null, ownHost);
      console.log(JSON.stringify({{ ...appsResult, own }}));
      render(null, root);
    """)
    assert out["codex"]["refresh"] == 1
    assert out["newcomer"]["sections"] == 1 and out["newcomer"]["refresh"] == 1 and "alpha" in out["newcomer"]["text"]
    assert out["plain"] == {"sections": 0, "text": None, "refresh": 0}
    assert out["own"] == {"sections": 0, "text": None, "refresh": 0}
    assert out["claude"]["sections"] == 1 and out["claude"]["refresh"] == 0
    assert "Claude always uses the current version of each family." in out["claude"]["text"]


@needs_node
def test_an_app_that_is_not_installed_keeps_the_box_it_had():
    """Its reading could only answer that it is not installed: nothing is offered, not even the list of another day."""
    snap = simple_snapshot({"codex_cli": SAVED, "copilot_cli": EMPTY, "antigravity_cli": EMPTY})
    for row in snap["connections"]:
        if row["id"] != "antigravity_cli":
            row.update(installed=False, available=False, reason="not_installed", missing_step="install", session="unknown")
    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      server.options = {{ options: [{{ id: "codex_cli", kind: "app", models: ["one", "two"] }}] }};
      server.activations.executors.forEach((item) => {{ if (item.id !== "antigravity_cli") item.state = "not_installed"; }});
      await load(4);
      console.log(JSON.stringify(Object.fromEntries(boxes().map((node) => [nameOf(node),
        {{ text: words(parts(node, "apps-box-models")[0]), buttons: parts(node, "apps-box-refresh").length }}]))));
      render(null, root);
    """)
    assert out["Claude"] == out["Copilot"] == {"text": None, "buttons": 0}
    assert out["Codex"]["text"].startswith("Models: 2") and "Read from" not in out["Codex"]["text"] and out["Codex"]["buttons"] == 0
    assert "No models read yet" in out["Antigravity"]["text"] and out["Antigravity"]["buttons"] == 1


@needs_node
def test_the_models_are_grouped_by_the_app_that_gave_them():
    mixed = {"id": "newcomer", "name": "Newcomer", "ways": [
        {"kind": "tasks", "connection_id": "newcomer_cli", "recommended": True, "status": "connected"},
        {"kind": "live", "connection_id": "antigravity_cli", "recommended": False, "status": "connected"}]}
    snap = simple_snapshot({"newcomer_cli": {**SAVED, "models": ["alpha-high", "alpha-low"]}}, extra_agents=[mixed])
    snap["connections"] = list({row["id"]: row for row in snap["connections"]}.values())
    out = run_node(PAGE + f"""
      {base_page_payload(snap)}
      await load(5);
      console.log(JSON.stringify(parts(box("Newcomer"), "apps-box-model").map(words))); render(null, root);
    """)
    assert out == ["alpha-high", "alpha-low"]


def test_the_page_names_only_the_two_apps_with_a_rule_of_their_own():
    """Which apps can say their models comes from the server; the page knows the one with the level in the name of the model and the one
    with a sentence instead of a list."""
    source = (APPS / "index.js").read_text(encoding="utf-8")
    card = source[source.index("function AgentCard("):source.index("function ExecutableChoice(")]
    assert sorted(re.findall(r'"(\w+_(?:cli|acp))"', card)) == ["antigravity_cli", "claude_cli"]


# --- 5. Hygiene, i18n, simple mode, CSS & help rules (Criterion 6) --------------------------------------------------------

@needs_node
def test_new_i18n_keys_match_in_both_languages_and_have_no_technical_words():
    out = run_node(f"""
      import dict from {json.dumps((APPS / "i18n.js").as_uri())};
      import {{ HELP }} from {json.dumps((APPS / "help.js").as_uri())};
      console.log(JSON.stringify({{ en: dict.en, es: dict.es, help: HELP }}));
    """)
    en, es, help_entries = out["en"], out["es"], out["help"]
    new_keys = [k for k in en if k.startswith("ext.apps.box.models_")]
    assert len(new_keys) >= 15
    for key in new_keys:
        assert key in es, key
        assert re.findall(r"\{\w+\}", en[key]) == re.findall(r"\{\w+\}", es[key]), key
        assert not FORBIDDEN_SIMPLE.search(en[key]), (key, en[key])
        assert not FORBIDDEN_SIMPLE.search(es[key]), (key, es[key])
    assert "apps.box_models_refresh" in help_entries and "help.apps.box_models_refresh" in es


def test_agent_box_stays_generic_safe_and_css_targets_44px():
    for name in ("agent-box.js", "agent-box-model.js"):
        source = (APPS / name).read_text(encoding="utf-8")
        assert not [app for app in ("claude", "codex", "copilot", "antigravity", "gemini", "openai", "ollama") if app in source.lower()], name
        assert "innerHTML" not in source and "style=" not in source
        assert "xhigh" not in source and "7 *" not in source, name      # the levels are in model-picker-model.js; the 7 days, in the server
    css = (APPS / "style.css").read_text(encoding="utf-8")
    for cls in (".apps-box-models-head", ".apps-box-refresh", ".apps-box-model-badge", ".apps-box-retired"):
        assert cls in css, cls
    assert "forced-colors: active" in css
    # No dynamic t(var) in modified JS modules for new box keys
    for name in ("agent-box.js", "agent-box-model.js", "index.js"):
        source = (APPS / name).read_text(encoding="utf-8")
        assert not re.search(r'\bt\(\s*"ext\.apps\.box\.models_[^"]*"\s*\+', source), name

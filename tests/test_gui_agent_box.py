# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""AGE-T01: «Apps» draws each app once, in one box with every way to use it, and says which way is recommended.

The table of the ways is the real one of the server (``app_ways``). The page runs in Node with a small DOM and a double of the
server (test_ux_t23.py); one test measures the boxes in Edge at 390 px. Nothing here opens a real program."""
from __future__ import annotations

import functools
import http.server
import json
import subprocess
import threading
from pathlib import Path

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, STYLES_IN_JS, EdgeServer, needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.services import app_ways
from tests.test_ux_t23 import NODE, PAGE, needs_node, run_node

APPS = STATIC_DIR / "extensions" / "apps"
MODES = pytest.mark.parametrize("mode", ["simple", "advanced"])

# One list of rows as the server sends it, with every app ready, and the readings of a box as a person sees them.
ROWS = f"const agents = {json.dumps(app_ways.agents_view())};" + r"""
const week = (used) => ({ windows: [{ window: "weekly", used_percent: used, resets_at: "2027-01-04T15:00:00Z" }] });
const ready = (id, extra = {}) => ({ ...codex, id, available: true, reason: null, missing_step: null, enabled: true, ...extra });
const absent = (id) => ({ ...codex, id, installed: false, reason: "not_installed", missing_step: "install" });
const live = (extra = {}) => ready("codex_acp", { compatible: true, activated: true, ...extra });
const unprobed = () => live({ available: false, reason: "acp_probe_required", missing_step: "probe" });
const service = (id, extra = {}) => ({ id, kind: "model", measured: true, available: false, reason: "key_missing", missing_step: "key", checked_at: now, ...extra });
const names = (count) => Array.from({ length: count }, (_, index) => "model-" + (index + 1));
const everything = () => ({
  rows: [ready("claude_cli"), ready("codex_cli", { quota: week(69.4) }), live(), ready("copilot_cli"), ready("antigravity_cli", { notice_accepted: true }),
    service("gemini"), service("openai"), service("ollama", { available: true, reason: null, missing_step: null, installed: true, reachable: true })],
  states: { claude_cli: "active", codex_cli: "active", codex_acp: "active", copilot_cli: "active", antigravity_cli: "active" },
  models: { codex_cli: names(16) }, agents,
});
const states = (map) => ({ executors: Object.entries(map).map(([id, state]) => (typeof state === "string" ? activation(id, state) : { id, ...state })) });
const options = (models) => ({ options: Object.entries(models).map(([id, list]) => ({ id, kind: "app", models: list, default_model: list[0], default_effort: "high" })) });
const seed = (data) => Object.assign(server, {
  snapshot: { connections: data.rows, ...(data.agents ? { agents: data.agents } : {}) }, activations: states(data.states), options: options(data.models),
  setup: { allow_launch: true, console_supported: true, help_links: {}, plans: Object.fromEntries(["claude_cli", "codex_cli", "codex_acp", "copilot_cli", "antigravity_cli"]
    .map((id) => [id, { install: { command: ["tool", "install", id] }, login: { command: ["tool", "login"] }, notice: { command: ["tool"] } }])) } });
const load = async (data, mode = "simple", language = "en") => {
  render(null, root); seed(data); open(mode, language);
  await waitUntil(() => cards().length > 0 && !wait(), 5000, "the page"); await settle();
};
const parts = (scope, name) => allElements(scope).filter((node) => hasClass(node, name));
const boxes = () => parts(root, "apps-box");
const nameOf = (scope) => words(parts(scope, "apps-card-name")[0]);
const box = (name) => boxes().find((node) => nameOf(node) === name);
const chip = (name) => words(parts(box(name), "status-chip")[0]);
const toggle = (name) => parts(box(name), "apps-box-toggle")[0];
const unfolded = (name) => toggle(name).getAttribute("aria-expanded") === "true";
const line = (name, kind) => parts(box(name), "apps-way").find((node) => node.getAttribute("data-way") === kind);
const labels = (scope) => allElements(scope).filter((node) => hasClass(node, "btn")).map(words);
const state = (name, kind) => words(parts(line(name, kind), "apps-way-state")[0]);
const ways = (name) => parts(box(name), "apps-way").map((node) => ({ kind: node.getAttribute("data-way"), name: words(parts(node, "apps-way-name")[0]),
  recommended: words(parts(node, "apps-way-recommended")[0]), state: words(parts(node, "apps-way-state")[0]), buttons: labels(node) }));
const main = (scope) => allElements(scope).filter((node) => hasClass(node, "btn") && !hasClass(node, "secondary")).map(words);
const loose = () => cards().filter((node) => !hasClass(node, "apps-box")).map(nameOf);
const tab = async (label) => { allElements(root).find((node) => node.getAttribute("role") === "tab" && node.textContent.trim() === label).emit("click"); await settle(); };
"""


def page(body: str):
    return run_node(PAGE + ROWS + body + "\nrender(null, root);")


TEXTS = {
    "en": {"tasks": "Give it work", "live": "Talk live", "own_app": "Open its own app", "key": "Use it with a key",
           "recommended": "Recommended", "on": "✓ Activated", "not_yet": "Not from here yet", "by_hand": "Open it yourself on your computer",
           "go": "Go to {name}", "open": "Open app", "ready": "Ready to use",
           "sentence": "The app is the program; the model is the engine it uses to answer."},
    "es": {"tasks": "Pedirle trabajos", "live": "Conversar en vivo", "own_app": "Abrir su propia app", "key": "Usarla con una clave",
           "recommended": "Recomendada", "on": "✓ Activada", "not_yet": "Todavía no desde aquí", "by_hand": "Ábrela tú desde tu equipo",
           "go": "Ir a {name}", "open": "Abrir app", "ready": "Listo para usar",
           "sentence": "La app es el programa; el modelo es el motor que usa para responder."},
}


@needs_node
@MODES
@pytest.mark.parametrize("language", ["en", "es"])
def test_each_app_is_one_box_with_the_lines_of_today(mode, language):
    out = page(f"""
      await load(everything(), {json.dumps(mode)}, {json.dumps(language)});
      console.log(JSON.stringify({{ boxes: Object.fromEntries(boxes().map((node) => [nameOf(node), {{ ways: ways(nameOf(node)), chip: chip(nameOf(node)) }}])),
        order: boxes().map(nameOf), cards: cards().filter((node) => hasClass(node.parentNode, "apps-boxes") || {json.dumps(mode)} === "advanced").length,
        text: words(root), visible: boxes().map((node) => words(node)).join(" ") }}));
    """)
    say = TEXTS[language]

    def way(kind, state="on", recommended=False, buttons=()):
        return {"kind": kind, "name": say[kind], "recommended": say["recommended"] if recommended else None,
                "state": say[state] if state else None, "buttons": list(buttons)}

    tasks, by_hand, not_yet = way("tasks", recommended=True), way("own_app", "by_hand"), way("live", "not_yet")
    opened = way("own_app", None, buttons=[say["open"]])
    assert out["order"] == ["Claude", "Codex", "Copilot", "Antigravity"] and out["cards"] == 4
    assert {name: item["ways"] for name, item in out["boxes"].items()} == {
        "Claude": [tasks, opened],
        "Codex": [tasks, way("live"), opened, way("key", None, buttons=[say["go"].format(name="OpenAI")])],
        "Copilot": [tasks, not_yet, opened],
        "Antigravity": [tasks, not_yet, by_hand, way("key", None, buttons=[say["go"].format(name="Gemini")])],
    }
    assert {item["chip"] for item in out["boxes"].values()} == {say["ready"]}
    assert say["sentence"] in out["text"]
    if mode == "simple":
        for word in ("CLI", "ACP", "MCP", "API", "prompt", "workflow", "JSON"):
            assert word not in out["visible"], word
    assert ("It is another account and it may cost money." if language == "en" else "Es otra cuenta y puede costar.") in out["visible"]


@needs_node
@MODES
def test_what_a_way_is_for_depends_on_its_kind_and_a_new_entry_of_the_table_needs_no_code(mode):
    out = page(f"""
      const data = everything();
      data.agents = [...agents, {{ id: "newcomer", name: "Newcomer", ways: [
        {{ kind: "tasks", connection_id: "newcomer_cli", recommended: true, status: "connected" }},
        {{ kind: "telepathy", connection_id: null, recommended: false, status: "someday" }},
        {{ kind: "own_app", connection_id: null, recommended: false, status: "by_hand" }}] }}];
      data.rows.push(ready("newcomer_cli")); data.states.newcomer_cli = "active";
      await load(data, {json.dumps(mode)});
      const why = (name, kind) => words(parts(line(name, kind), "apps-way-why")[0]);
      console.log(JSON.stringify({{ ways: ways("Newcomer"), chip: chip("Newcomer"), order: boxes().map(nameOf), loose: loose().includes("newcomer_cli"),
        same: ["Claude", "Codex", "Copilot", "Antigravity", "Newcomer"].map((name) => why(name, "tasks")),
        live: [why("Codex", "live"), why("Copilot", "live")], checked: calls.includes("POST check:newcomer_cli") }}));
    """)
    say = TEXTS["en"]
    assert out["order"][-1] == "Newcomer" and out["chip"] == say["ready"] and out["loose"] is False
    assert [(item["kind"], item["state"], item["buttons"]) for item in out["ways"]] == [
        ("tasks", say["on"], []), ("telepathy", say["not_yet"], []), ("own_app", say["by_hand"], [])]
    assert out["ways"][1]["name"] and out["ways"][1]["name"] != "telepathy"        # a kind this page does not know has plain words too
    assert set(out["same"]) == {"You send the job and it gives you the result. It works for chats, projects and offices.",
                                "You send the job and it gives you the result. It works for chats, projects and offices. Does not use your app's personal connectors."}
    assert set(out["live"]) == {"You see what it does while it works. Only inside an area of an office."}


@needs_node
@MODES
def test_a_new_entry_of_the_table_is_called_by_its_name_when_it_is_activated(mode):
    out = page(f"""
      const data = everything();
      data.agents = [...agents, {{ id: "newcomer", name: "Newcomer", ways: [{{ kind: "tasks", connection_id: "newcomer_cli", recommended: true, status: "connected" }}] }}];
      data.rows.push({{ ...codex, id: "newcomer_cli" }}); data.states.newcomer_cli = "ready";
      server["/gui/api/executors/newcomer_cli/activation"] = {{ approval_id: "a1", text: "Note." }};
      await load(data, {json.dumps(mode)});
      button(line("Newcomer", "tasks"), "Activate").emit("click"); await settle();
      console.log(JSON.stringify({{ main: main(box("Newcomer")), parts: parts(box("Newcomer"), "apps-box-part-title").map(words), id: words(box("Newcomer")).includes("newcomer_cli") }}));
    """)
    assert out["main"] == ["Activate Newcomer"] and out["id"] is False            # never the id of the row
    assert out["parts"] == (["Give it work"] if mode == "simple" else ["Give it work · Newcomer"])


@needs_node
@MODES
def test_a_retry_that_fails_says_so_beside_its_button(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      const data = everything();
      data.rows = data.rows.map((row) => (row.id === "codex_cli" ? { ...codex, detection_timed_out: true, installed: null, reason: "detection_timed_out", missing_step: null } : row));
      await load(data, mode); hold.add("check:codex_cli");
      const errors = () => parts(line("Codex", "tasks"), "error").map(words), out = { before: errors() };
      button(line("Codex", "tasks"), "Retry").emit("click"); (await take("check:codex_cli")).fail();
      await waitUntil(() => Boolean(button(line("Codex", "tasks"), "Retry")), 5000, "the answer"); await settle();
      out.after = errors(); out.alerts = allElements(box("Codex")).filter((node) => node.getAttribute("role") === "alert").length;
      console.log(JSON.stringify(out));
    """)
    assert out["before"] == [] and len(out["after"]) == 1 and out["after"][0]
    assert out["alerts"] == 1                                                     # the details repeat it, but it is announced once


@needs_node
def test_rows_without_an_agent_and_answers_without_the_table_keep_every_app():
    out = page(r"""
      const out = {};
      const before = everything(); delete before.agents;
      for (const mode of ["simple", "advanced"]) {
        await load(before, mode); out[mode] = { boxes: boxes().length, cards: loose().slice(0, 5) };
        const more = everything(); more.rows.push(ready("other_cli", { label: "Other app" })); more.states.other_cli = "active";
        more.agents = [...agents, null, { id: "broken" }, { id: 4, name: "x", ways: "none" }];
        await load(more, mode); out[mode + "_more"] = { boxes: boxes().map(nameOf), other: loose().includes("Other app") };
        const partial = everything(); partial.agents = agents.filter((item) => item.id !== "codex");
        await load(partial, mode); out[mode + "_partial"] = { boxes: boxes().map(nameOf), loose: loose().slice(0, 2) };
      }
      const missing = everything(); missing.rows = missing.rows.filter((row) => row.id !== "codex_acp");
      await load(missing); out.missing = { state: state("Codex", "live"), buttons: labels(line("Codex", "live")) };
      console.log(JSON.stringify(out));
    """)
    assert out["simple"] == {"boxes": 0, "cards": ["Claude", "Codex", "Codex live", "Copilot", "Antigravity"]}
    assert out["advanced"] == {"boxes": 0, "cards": ["Claude Code", "Codex CLI", "Codex ACP", "GitHub Copilot CLI", "Antigravity (agy)"]}
    for mode in ("simple", "advanced"):
        assert out[mode + "_more"] == {"boxes": ["Claude", "Codex", "Copilot", "Antigravity"], "other": True}
        assert out[mode + "_partial"]["boxes"] == ["Claude", "Copilot", "Antigravity"]
    assert out["simple_partial"]["loose"] == ["Codex", "Codex live"] and out["advanced_partial"]["loose"] == ["Codex CLI", "Codex ACP"]
    assert out["missing"] == {"state": "Unknown", "buttons": []}


@needs_node
@MODES
def test_each_state_is_said_once_and_only_on_its_way(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      const out = {};
      const read = async (key, change, name = "Codex") => { const data = everything(); change(data); await load(data, mode);
        out[key] = { chip: chip(name), open: unfolded(name), tasks: state(name, "tasks"), tasksDo: labels(line(name, "tasks")),
          live: state(name, "live"), liveDo: labels(line(name, "live")), notice: words(parts(box(name), "apps-box-notice")[0]), main: main(box(name)) }; };
      const swap = (data, row) => { data.rows = data.rows.map((item) => (item.id === row.id ? row : item)); };
      await read("fine", () => {});
      await read("live_absent", (data) => { swap(data, absent("codex_acp")); data.states.codex_acp = "not_installed"; });
      await read("none", (data) => { for (const id of ["codex_cli", "codex_acp"]) { swap(data, absent(id)); data.states[id] = "not_installed"; } });
      await read("tasks_paused", (data) => { swap(data, { ...codex }); data.states.codex_cli = "paused"; });
      await read("live_paused", (data) => { data.states.codex_acp = "paused"; });
      await read("only_live", (data) => { swap(data, { ...codex }); data.states.codex_cli = "ready"; });
      await read("live_off", (data) => { swap(data, live({ available: false, activated: false, reason: "disabled", missing_step: "enable" })); data.states.codex_acp = "ready"; });
      await read("restart", (data) => { swap(data, unprobed()); data.states.codex_acp = { state: "active", probe_required: true }; });
      await read("signed_out", (data) => { swap(data, { ...codex, session: "signed_out", reason: "session_missing", missing_step: "session" }); data.states.codex_cli = "no_session"; });
      await read("only_live_absent", (data) => { swap(data, absent("codex_cli")); data.states.codex_cli = "not_installed"; });
      await read("only_live_timed_out", (data) => { swap(data, { ...codex, detection_timed_out: true, installed: null, reason: "detection_timed_out", missing_step: null }); data.states.codex_cli = "ready"; });
      await read("timed_out", (data) => { swap(data, { ...codex, detection_timed_out: true, installed: null, reason: "detection_timed_out", missing_step: null }); });
      await read("unsearched", (data) => { data.rows = data.rows.map((row) => row.id.startsWith("codex") ? { id: row.id, kind: "executor", measured: true, checked_at: now, installed: null, available: false, reason: "consent_required", missing_step: null } : row); });
      console.log(JSON.stringify(out));
    """)
    say = TEXTS["en"]
    on, review = say["on"], "Paused · Review"
    resume = "Resume" if mode == "simple" else "Review and activate"
    guided = ["Do it for me", "Guide me"]

    def brief(key):
        return {name: out[key][name] for name in ("chip", "tasks", "tasksDo", "live", "liveDo")}

    assert out["fine"]["main"] == [] and out["fine"]["notice"] is None
    assert brief("fine") == {"chip": "Ready to use", "tasks": on, "tasksDo": [], "live": on, "liveDo": []}
    assert brief("live_absent") == {"chip": "Ready to use", "tasks": on, "tasksDo": [], "live": "Install needed", "liveDo": guided}
    assert brief("none") == {"chip": "Not installed", "tasks": "Install needed", "tasksDo": guided, "live": "Install needed", "liveDo": []}
    assert brief("tasks_paused") == {"chip": "Paused", "tasks": review, "tasksDo": [resume], "live": on, "liveDo": []}
    assert brief("live_paused") == {"chip": "Ready to use", "tasks": on, "tasksDo": [], "live": review, "liveDo": [resume]}
    assert brief("only_live") == {"chip": "Live only", "tasks": "Activation needed", "tasksDo": ["Activate"], "live": on, "liveDo": []}
    assert out["only_live"]["notice"] == "It is only activated to talk live. For chats, projects and offices, activate “Give it work”."
    assert brief("live_off") == {"chip": "Ready to use", "tasks": on, "tasksDo": [], "live": "Activation needed", "liveDo": ["Activate"]}
    assert brief("restart") == {"chip": "Ready to use", "tasks": on, "tasksDo": [], "live": "Live: check again", "liveDo": ["Check"]}
    assert brief("signed_out") == {"chip": "Live only", "tasks": "Sign in needed", "tasksDo": guided, "live": on, "liveDo": []}
    assert brief("only_live_absent") == {"chip": "Live only", "tasks": "Install needed", "tasksDo": guided, "live": on, "liveDo": []}
    # whatever the recommended way needs, the person reads that only the other one is on; a pause is not that: its line says it
    assert {key for key, item in out.items() if item["notice"]} == {"only_live", "signed_out", "only_live_absent", "only_live_timed_out"}
    assert len({item["notice"] for item in out.values() if item["notice"]}) == 1
    assert out["only_live_timed_out"]["chip"] == "Did not respond in time" and out["only_live_timed_out"]["tasksDo"] == ["Retry"]
    assert out["timed_out"]["chip"] == "Did not respond in time" and out["timed_out"]["tasksDo"] == ["Retry"]
    assert out["unsearched"]["chip"] == "Not searched yet" and out["unsearched"]["tasksDo"] == [] and out["unsearched"]["tasks"] == "Not searched yet"
    # what asks for something is open; an optional way that is simply not active asks for nothing
    asks = {"tasks_paused", "live_paused", "only_live", "restart", "signed_out", "timed_out", "only_live_absent", "only_live_timed_out"}
    assert {key for key, item in out.items() if item["open"]} == asks, {key: item["open"] for key, item in out.items()}
    for key, item in out.items():
        assert len(item["main"]) <= 1, (key, item["main"])
    assert out["only_live"]["main"] == ["Activate"] and out["none"]["main"] == [] and out["live_off"]["main"] == []


@needs_node
def test_the_sentence_of_an_app_that_only_talks_live_is_the_same_in_spanish():
    out = page(r"""
      const data = everything(); data.rows = data.rows.map((row) => (row.id === "codex_cli" ? { ...codex } : row)); data.states.codex_cli = "ready";
      await load(data, "simple", "es");
      const restart = everything(); restart.rows = restart.rows.map((row) => (row.id === "codex_acp" ? unprobed() : row)); restart.states.codex_acp = { state: "active", probe_required: true };
      const first = { chip: chip("Codex"), notice: words(parts(box("Codex"), "apps-box-notice")[0]) };
      await load(restart, "simple", "es");
      console.log(JSON.stringify({ first, restart: state("Codex", "live") }));
    """)
    assert out["first"] == {"chip": "Solo en vivo",
                            "notice": "Solo está activada para conversar en vivo. Para chats, proyectos y oficinas, activa «Pedirle trabajos»."}
    assert out["restart"] == "En vivo: comprobar otra vez"


@needs_node
@MODES
def test_quota_limit_and_models_are_said_once_per_app(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      const count = (text, piece) => text.split(piece).length - 1;
      const data = everything();
      data.rows = data.rows.map((row) => (row.id === "codex_acp" ? { ...row, quota: week(69.4) } : row));
      await load(data, mode);
      const text = () => words(box("Codex"));
      const out = { quota: words(parts(box("Codex"), "apps-box-quota")[0]), times: count(text(), "69.4 % used"), folded: words(parts(box("Codex"), "apps-box-line")[0]) };
      const models = () => parts(box("Codex"), "apps-box-model").map(words);
      out.models = { title: count(text(), "Models: 16"), first: models() };
      const more = button(box("Codex"), "and 13 more"); out.closed = more.getAttribute("aria-expanded"); more.emit("click"); await settle();
      out.models.all = models().length; out.less = Boolean(button(box("Codex"), "Show fewer"));
      const limit = everything(); const at = "2027-01-04T15:00:00Z";
      limit.rows = limit.rows.map((row) => (row.id.startsWith("codex") ? { ...row, available: false, reason: "limit_reached", limit: { resets_at: at }, quota: week(100) } : row));
      await load(limit, mode);
      out.limit = { chip: chip("Codex"), times: count(text().toLowerCase(), "limit reached"), ways: [state("Codex", "tasks"), state("Codex", "live")], open: unfolded("Codex"), main: main(box("Codex")) };
      const single = everything(); single.models = { codex_cli: names(2) };
      await load(single, mode); out.two = { first: models(), more: labels(box("Codex")).filter((label) => label.startsWith("and ")) };
      out.claude = {
        sections: parts(box("Claude"), "apps-box-models").length,
        text: words(parts(box("Claude"), "apps-box-models")[0]),
        refresh: parts(box("Claude"), "apps-box-refresh").length,
      };
      console.log(JSON.stringify(out));
    """)
    assert "69.4 % used" in out["quota"] and "30.6 % left" in out["quota"]
    assert out["times"] <= 2 and "16 models" in out["folded"] and "4 ways to use it, one with a key" in out["folded"]   # the folded line and the head
    assert out["models"] == {"title": 1, "first": ["model-1", "model-2", "model-3"], "all": 16}
    assert out["closed"] == "false" and out["less"] is True
    assert out["limit"]["chip"].startswith("Usage limit reached · resets at ") and out["limit"]["times"] == 1
    assert out["limit"]["ways"] == ["✓ Activated", "✓ Activated"] and out["limit"]["open"] is False and out["limit"]["main"] == []
    assert out["two"] == {"first": ["model-1", "model-2"], "more": []}
    assert out["claude"]["sections"] == 1 and out["claude"]["refresh"] == 0
    assert "Claude always uses the current version of each family." in out["claude"]["text"]
    assert "Read from" not in out["claude"]["text"]


@needs_node
@MODES
def test_turning_one_way_on_or_off_leaves_the_other_as_it_was(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      const act = "/gui/api/executors/codex_acp/activate", off = "/gui/api/executors/codex_acp/deactivate";
      const data = everything();
      data.rows = data.rows.map((row) => (row.id === "codex_acp" ? live({ available: false, activated: false, reason: "disabled", missing_step: "enable" }) : row));
      data.states.codex_acp = "ready";
      Object.assign(server, { "/gui/api/executors/codex_acp/activation": { approval_id: "a1", text: "This note is of the server." },
        "/gui/api/approvals/a1/challenge": { code: "1234" }, "/gui/api/approvals/a1/decision": {}, "check:codex_acp": () => (active ? live() : data.rows[2]),
        [act]: () => { active = true; server.activations = states({ ...data.states, codex_acp: "active" }); return activation("codex_acp", "active"); },
        [off]: () => { active = false; server.activations = states({ ...data.states, codex_acp: "ready" }); return activation("codex_acp", "ready"); } });
      let active = false;
      await load(data, mode);
      const both = () => [state("Codex", "tasks"), state("Codex", "live")];
      const out = { before: both() }; calls.length = 0;
      toggle("Codex").emit("click"); await settle();
      button(line("Codex", "live"), "Activate").emit("click"); await settle();
      out.note = { text: words(parts(line("Codex", "live"), "apps-activation-note")[0]).includes("This note is of the server."), main: main(box("Codex")) };
      button(line("Codex", "live"), mode === "simple" ? "Activate Codex live" : "Activate Codex ACP").emit("click");
      await waitUntil(() => both()[1].includes("Activated"), 5000, "the live way"); await settle();
      out.on = both(); out.open = unfolded("Codex");
      out.stops = labels(box("Codex")).filter((label) => label === "Turn off").length;
      const part = parts(box("Codex"), "apps-box-part").find((node) => node.getAttribute("data-way") === "live");
      button(part, "Turn off").emit("click"); await waitUntil(() => both()[1] === "Activation needed", 5000, "the live way off"); await settle();
      out.off = both(); out.paths = [...new Set(calls.filter((call) => call.startsWith("POST")))];
      console.log(JSON.stringify(out));
    """)
    assert out["before"] == ["✓ Activated", "Activation needed"] == out["off"] and out["on"] == ["✓ Activated", "✓ Activated"]
    assert out["note"]["text"] is True and len(out["note"]["main"]) == 1 and out["note"]["main"][0].startswith("Activate Codex")
    assert out["open"] is True and out["stops"] == 2                              # one per way, each beside the facts of its own way
    assert not [path for path in out["paths"] if "codex_cli" in path], out["paths"]
    assert "POST /gui/api/executors/codex_acp/activate" in out["paths"] and "POST /gui/api/executors/codex_acp/deactivate" in out["paths"]


@needs_node
def test_the_table_survives_the_answer_of_one_row_and_of_the_search():
    out = page(r"""
      const data = everything(); data.rows = data.rows.map((row) => (row.id === "claude_cli" ? { ...row, checked_at: old } : row));
      hold.add("check:claude_cli"); render(null, root); seed(data); server.discovery = { answer: null }; open("simple");
      const pending = await take("check:claude_cli"); const out = { before: boxes().length };
      hold.delete("check:claude_cli"); pending.answer(ready("claude_cli")); await waitUntil(() => !wait(), 5000, "the end"); await settle(); out.row = boxes().length;
      const answer = (saved) => { server.discovery = saved; button(root, "Search once").emit("click"); return waitUntil(() => !button(root, "Search once"), 5000, "the answer").then(settle); };
      await answer({ discovery: { answer: "accepted" }, connections: data.rows.map((row) => ({ ...row, checked_at: now })) }); out.search = boxes().length;
      render(null, root); server.discovery = { answer: null }; seed(everything()); open("simple"); await waitUntil(() => Boolean(button(root, "Search once")) && !wait(), 5000, "the question"); await settle();
      await answer({ discovery: { answer: "accepted" }, connections: everything().rows, agents: agents.slice(0, 2) }); out.newer = boxes().map(nameOf);
      console.log(JSON.stringify(out));
    """)
    assert out == {"before": 4, "row": 4, "search": 4, "newer": ["Claude", "Codex"]}


@needs_node
@MODES
def test_the_key_button_goes_to_the_card_of_that_service_and_leaves_the_focus_there(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      let focused = null;
      FakeNode.prototype.focus = function () { focused = this; };
      document.getElementById = (id) => allElements(root).find((node) => node.id === id || node.getAttribute("id") === id) || null;
      const out = {};
      const services = () => parts(root, "apps-other-services")[0];
      const cardOf = (node) => { let at = node; while (at && !hasClass(at, "apps-card")) at = at.parentNode; return at ? nameOf(at) : null; };
      for (const [name, label] of [["Codex", "Go to OpenAI"], ["Antigravity", "Go to Gemini"]]) {
        await load(everything(), mode); focused = null;
        if (mode === "simple") out.closed = services().open || null;
        button(line(name, "key"), label).emit("click"); await settle();
        out[name] = { card: cardOf(focused), summary: focused?.localName, open: mode === "simple" ? services().open === true : null };
      }
      const without = everything(); without.rows = without.rows.filter((row) => row.id !== "openai");
      await load(without, mode); out.without = labels(line("Codex", "key"));
      console.log(JSON.stringify(out));
    """)
    opened = True if mode == "simple" else None
    assert out["Codex"] == {"card": "OpenAI", "summary": "summary", "open": opened}
    assert out["Antigravity"] == {"card": "Gemini", "summary": "summary", "open": opened}
    assert out.get("closed") is None and out["without"] == []                     # no card of the service: no button that leads nowhere


@needs_node
@MODES
def test_a_question_in_one_way_takes_the_main_button_from_the_other(mode):
    out = page(f"const mode = {json.dumps(mode)};" + r"""
      const data = everything();
      data.rows = data.rows.map((row) => (row.id === "codex_cli" ? { ...codex } : row.id === "codex_acp" ? absent("codex_acp") : row));
      data.states.codex_cli = "ready"; data.states.codex_acp = "not_installed";
      server["/gui/api/executors/codex_cli/activation"] = { approval_id: "a1", text: "Note." };
      await load(data, mode);
      const out = { start: main(box("Codex")) };
      button(line("Codex", "live"), "Do it for me").emit("click"); await settle(); out.console = main(box("Codex"));
      button(line("Codex", "tasks"), "Activate").emit("click"); await settle(); out.both = main(box("Codex"));
      button(parts(line("Codex", "tasks"), "apps-activation-note")[0], "Cancel").emit("click"); await settle(); out.back = main(box("Codex"));
      button(parts(line("Codex", "live"), "apps-confirm")[0], "Cancel").emit("click"); await settle(); out.end = main(box("Codex"));
      console.log(JSON.stringify(out));
    """)
    assert out["start"] == out["end"] == ["Activate"]
    assert out["console"] == out["back"] and len(out["console"]) == 1 and out["console"][0] != "Activate"
    assert len(out["both"]) == 1 and out["both"][0].startswith("Activate Codex")


@needs_node
def test_a_box_folds_and_opens_only_when_the_person_says_so():
    out = page(r"""
      const out = {};
      await load(everything()); out.calm = boxes().map((node) => unfolded(nameOf(node)));
      const data = everything(); data.rows = data.rows.map((row) => (row.id === "copilot_cli" ? { ...codex, id: "copilot_cli" } : row)); data.states.copilot_cli = "ready";
      await load(data); out.asks = boxes().map((node) => unfolded(nameOf(node)));
      out.hidden = parts(box("Claude"), "apps-box-body")[0].hidden === true || parts(box("Claude"), "apps-box-body")[0].getAttribute("hidden") !== null;
      toggle("Claude").emit("click"); toggle("Copilot").emit("click"); await settle(); out.moved = boxes().map((node) => unfolded(nameOf(node)));
      const folded = (name) => words(parts(box(name), "apps-box-line")[0]); out.lines = [folded("Claude"), folded("Copilot"), folded("Antigravity")];
      out.help = boxes().every((node) => allElements(node).some((item) => item.id && item.id === parts(node, "apps-box-toggle")[0].getAttribute("aria-describedby")));
      console.log(JSON.stringify(out));
    """)
    assert out["calm"] == [True, False, False, False]                             # nothing to do: the first one shows what a box holds
    assert out["asks"] == [False, False, True, False] and out["hidden"] is True   # only what asks for something is open
    assert out["moved"] == [True, False, False, False]
    assert out["lines"] == [None, "3 ways to use it", "4 ways to use it, one with a key"]
    assert out["help"] is True


@needs_node
@MODES
def test_an_app_that_the_person_added_has_its_box_too(mode):
    out = page(rf"""
      const own = {{ id: "my-agent", name: "My agent", executable: "C:\\tools\\agent.exe", args: ["--acp"], installed: true, probed: true, probe: null,
        probe_required: false, activated_at: null, activated_by: null, paused: null, changes: [], scope: "acp_conversations", valid: true, reason: null }};
      server["/gui/api/acp-agents"] = {{ agents: [{{ ...own, state: "disabled" }}, {{ ...own, id: "other", name: "Other", state: "active" }}] }};
      await load(everything(), {json.dumps(mode)}); await waitUntil(() => box("Other"), 5000, "the added apps");
      console.log(JSON.stringify([box("My agent"), box("Other")].map((node) => ({{ chip: words(parts(node, "status-chip")[0]),
        way: words(parts(node, "apps-way-name")[0]), buttons: labels(parts(node, "apps-agent-content")[0]) }}))));
    """)
    more = ["Edit", "Remove"] if mode == "advanced" else []
    assert [row["way"] for row in out] == ["Talk live", "Talk live"] and all(row["chip"] for row in out)
    assert "Activate" in out[0]["buttons"] and "Turn off" in out[1]["buttons"]
    assert all(set(more) <= set(row["buttons"]) and (mode == "advanced" or "Edit" not in row["buttons"]) for row in out)


@needs_node
def test_uninstalled_apps_are_quiet_when_another_app_can_do_jobs():
    out = page(r"""
      const data = everything();
      data.rows = data.rows.map((row) => ["codex_cli", "codex_acp", "copilot_cli", "antigravity_cli"].includes(row.id) ? absent(row.id) : row);
      await load(data);
      const read = () => ["Codex", "Copilot", "Antigravity"].map((name) => ({ open: unfolded(name), main: main(box(name)), chip: chip(name) }));
      const withClaude = read();
      toggle("Copilot").emit("click"); await settle();
      const afterOpen = { open: unfolded("Copilot"), state: state("Copilot", "tasks"), buttons: labels(line("Copilot", "tasks")) };
      data.states.claude_cli = "ready";
      await load(data); const noActive = read();
      data.rows = data.rows.map((row) => row.id === "claude_cli" ? absent(row.id) : row);
      await load(data); const noneReady = read();
      console.log(JSON.stringify({ withClaude, afterOpen, noActive, noneReady }));
    """)
    assert all(not item["open"] and item["main"] == [] and item["chip"] == "Not installed" for item in out["withClaude"])
    assert out["afterOpen"]["open"] is True and out["afterOpen"]["state"] == "Install needed"
    assert all(item["open"] for item in out["noActive"])
    assert all(item["open"] for item in out["noneReady"])


@needs_node
def test_only_isolated_task_ways_show_the_personal_connector_notice():
    out = page(r"""
      const data = everything();
      data.agents = data.agents.map((agent) => ({ ...agent, ways: agent.ways.map((way) => ({ ...way,
        personal_connectors_isolated: way.kind === "tasks" && agent.id !== "copilot" })) }));
      for (const language of ["en", "es"]) {
        await load(data, "simple", language);
        globalThis.result ??= {};
        result[language] = ["Claude", "Codex", "Copilot", "Antigravity"].map((name) => words(line(name, "tasks")));
      }
      console.log(JSON.stringify(result));
    """)
    for language, phrase in (("en", "Does not use your app's personal connectors"),
                             ("es", "No usa los conectores personales de tu app")):
        assert phrase in out[language][0] and phrase in out[language][1] and phrase in out[language][3]
        assert phrase not in out[language][2]


@needs_node
def test_simple_mode_has_the_technical_part_in_one_fold_and_advanced_names_the_programs():
    out = page(r"""
      const out = {};
      for (const mode of ["simple", "advanced"]) { await load(everything(), mode);
        const folds = parts(box("Codex"), "apps-card-details");
        out[mode] = { folds: folds.length, title: words(parts(box("Codex"), "apps-card-summary")[0]), parts: parts(box("Codex"), "apps-box-part-title").map(words) }; }
      console.log(JSON.stringify(out));
    """)
    assert out["simple"]["folds"] == out["advanced"]["folds"] == 1
    assert out["simple"]["title"] == out["advanced"]["title"] == "Technical details"
    assert out["simple"]["parts"] == ["Give it work", "Talk live"]
    assert out["advanced"]["parts"] == ["Give it work · Codex CLI", "Talk live · Codex ACP"]


def test_the_box_names_no_app_and_writes_no_key():
    for name in ("agent-box.js", "agent-box-model.js"):
        source = (APPS / name).read_text(encoding="utf-8")
        assert not [app for app in ("claude", "codex", "copilot", "antigravity", "gemini", "openai", "ollama") if app in source.lower()], name
        assert "innerHTML" not in source and "style=" not in source and "<input" not in source and "apiPut" not in source, name


@needs_node
@MODES
def test_a_saved_pause_offers_lift_pause_while_limit_reached_does_not(mode):
    out = page(f"""
      const data = everything();
      data.rows = data.rows.map((r) =>
        r.id === "codex_cli" ? {{ ...r, available: false, reason: "quota_paused", pause: {{ until: null }} }}
        : r.id === "copilot_cli" ? {{ ...r, available: false, reason: "quota_paused", limit: {{ resets_at: "2030-01-05T07:00:00Z" }} }}
        : r.id === "claude_cli" ? {{ ...r, installed: false, available: false, reason: "quota_paused", pause: {{ until: null }} }}
        : r);
      data.states.claude_cli = "not_installed";
      await load(data, {json.dumps(mode)}, "en");
      const codexBefore = {{ open: unfolded("Codex"), btn: Boolean(button(box("Codex"), "Lift pause")) }};
      const copilotBtn = Boolean(button(box("Copilot"), "Lift pause"));
      const claudeBtn = Boolean(button(box("Claude"), "Lift pause"));
      button(box("Codex"), "Lift pause").emit("click"); await settle();
      const confirmGroup = parts(box("Codex"), "apps-confirm").find((n) => n.textContent.includes("ready to continue"));
      console.log(JSON.stringify({{ codexBefore, copilotBtn, claudeBtn, hasConfirm: Boolean(confirmGroup) }}));
    """)
    assert out == {"codexBefore": {"open": True, "btn": True}, "copilotBtn": False, "claudeBtn": False, "hasConfirm": True}


EDGE_PAGE = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>age-t01</title>
<link rel="icon" href="data:,"><link rel="stylesheet" href="/app.css"><link rel="stylesheet" href="/extensions/apps/style.css"><div id="root"></div>
<script type="module">
  import { setCurrentMode } from "/js/gui-mode.js";
  import { setLanguage } from "/js/i18n.js";
  import { AppsView } from "/extensions/apps/index.js";
  import { render, html } from "/vendor/htm-preact-standalone.module.js";
  const agents = __AGENTS__;
  const now = new Date().toISOString(), root = document.getElementById("root");
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  const row = (id, extra = {}) => ({ id, kind: "executor", measured: true, installed: true, session: "signed_in", available: true, enabled: true, notice_accepted: true, checked_at: now, ...extra });
  const off = { available: false, reason: "disabled", missing_step: "enable" }, out = { available: false, installed: false, reason: "not_installed", missing_step: "install" };
  const quota = (used) => ({ windows: [{ window: "monthly", used_percent: used, resets_at: "2027-02-01T06:00:00Z" }] });
  const model = (id) => ({ id, kind: "model", measured: true, available: false, reason: "key_missing", missing_step: "key", checked_at: now });
  const cases = {
    calm: { rows: [row("claude_cli"), row("codex_cli", { quota: quota(41) }), row("codex_acp", { compatible: true, activated: true }), row("copilot_cli", { quota: quota(69.4) }), row("antigravity_cli")],
      states: ["active", "active", "active", "active", "active"] },
    asks: { rows: [row("claude_cli", out), row("codex_cli", off), row("codex_acp", { compatible: true, activated: true }), row("copilot_cli", { ...off, quota: quota(69.4) }), row("antigravity_cli", { available: false, reason: "limit_reached", limit: { resets_at: "2027-01-04T15:00:00Z" } })],
      states: ["not_installed", "ready", "active", "paused", "active"] },
  };
  const list = (models, extra = {}) => ({ read_at: now, models, new: [], retired: [], reason: null, reading: false, ...extra });
  const long = Array.from({ length: 13 }, (_, index) => "engine-with-a-long-name-" + index);
  const firstModels = () => ({
    codex_cli: list(["gpt-6-luna", "gpt-6-codex", "one-name-that-is-much-longer-than-the-rest-of-them-and-has-no-spaces", ...long],
      { read_at: new Date(Date.now() - 86400_000).toISOString(), new: ["gpt-6-codex"], retired: ["gpt-5-old", "retired-engine-with-a-long-name-too"] }),
    copilot_cli: list([], { read_at: null }),
    antigravity_cli: list(["gemini-4-hydrogen-low", "gemini-4-hydrogen-high", "gemini-4-neon-low", "gemini-4-neon-high", "gemini-pro-orchestrator", "gemini-3.9-flash-low"],
      { new: ["gemini-4-neon-low", "gemini-4-neon-high"], retired: ["gemini-3.5-old-low"] }),
  });
  let current = cases.calm, appModels = firstModels();
  window.refreshCalls = [];
  window.fetch = async (path, options = {}) => {
    const url = String(path);
    if (url.includes("/connections/models/refresh")) {   // Codex says why it cannot; the others give a list. Each answer takes a moment
      const { app } = JSON.parse(options.body);
      window.refreshCalls.push(app);
      await new Promise((resolve) => setTimeout(resolve, 400));
      appModels[app] = app === "codex_cli" ? { ...appModels[app], reason: "consent_required" } : list(["read-just-now", ...long], { read_at: new Date().toISOString() });
      return reply({ apps: { [app]: appModels[app] } });
    }
    if (url.includes("cached=1")) return reply({ agents, app_models: appModels, connections: [...current.rows, model("gemini"), model("openai"), { ...model("ollama"), available: true, installed: true, reachable: true, reason: null, missing_step: null }] });
    if (url.includes("/executors/activations")) return reply({ executors: current.rows.map((item, index) => ({ id: item.id, state: current.states[index] })) });
    if (url.endsWith("/activation")) return reply({ approval_id: "a1", text: "The framework will be able to start this program on this computer.\\nIt never sends anything without your click." });
    if (url.includes("/discovery")) return reply({ answer: "accepted", at: now, presets: [], reads: {} });
    if (url.includes("/setup/status")) return reply({ allow_launch: true, console_supported: true, help_links: {}, plans: { claude_cli: { install: { command: ["winget", "install", "Example.App"] } } } });
    if (url.includes("/composer")) return reply({ options: [{ id: "copilot_cli", kind: "app", default_model: "example-model-luna", default_effort: "high",
      models: ["example-model-luna", "another-engine-hydrogen", "third-engine-5.6", ...Array.from({ length: 13 }, (_, index) => "engine-with-a-long-name-" + index)] }] });
    return reply({ agents: [] });
  };
  window.show = (which, mode, language) => { render(null, root); current = cases[which]; appModels = firstModels(); window.refreshCalls = []; setCurrentMode(mode); setLanguage(language); render(html`<${AppsView} token="fake" />`, root); };
</script>""".replace("__AGENTS__", json.dumps(app_ways.agents_view()))

EDGE_RUN = EDGE_CLOSE_JS + r"""
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import { createServer } from "node:net";
const [url, edge, profile, shots] = process.argv.slice(1);
const port = await new Promise((resolve) => { const probe = createServer();
  probe.listen(0, "127.0.0.1", () => { const value = probe.address().port; probe.close(() => resolve(value)); }); });
const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${port}`,
  "--remote-debugging-address=127.0.0.1", `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
let ws;
try {
  let ready;
  for (let i = 0; i < 150 && !ready; i++) {
    try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
    catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
  }
  if (!ready) throw new Error("Edge did not open its debugging port");
  const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json();
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let next = 0; const pending = new Map(), problems = [];
  ws.onmessage = ({ data }) => { const m = JSON.parse(data);
    if (pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
    else if (m.method === "Runtime.exceptionThrown") problems.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text); };
  const send = (method, params = {}) => new Promise((resolve) => { const id = ++next; pending.set(id, resolve); ws.send(JSON.stringify({ id, method, params })); })
    .then((m) => { if (m.error) throw new Error(method + ": " + m.error.message); return m.result; });
  const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true })).result.value;
  const until = async (expression, label) => { const deadline = Date.now() + 20000;
    while (Date.now() < deadline) { if (await evaluate(expression)) return; await new Promise((resolve) => setTimeout(resolve, 50)); }
    throw new Error("timeout: " + label + " | " + problems.join("; ") + " | " + await evaluate("document.body.innerText.slice(0, 600)")); };
  const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
  await send("Page.enable"); await send("Runtime.enable"); await size(390, 844);
  await send("Page.navigate", { url });
  await until("Boolean(window.show) && document.readyState === 'complete' && __STYLES__", "the page and its two style sheets");
  const measure = `(() => { const seen = (el) => el.getClientRects().length > 0;
    const controls = [...document.querySelectorAll(".apps-boxes .btn, .apps-boxes summary, .apps-boxes .apps-box-toggle")].filter(seen);
    const small = controls.map((el) => ({ text: el.textContent.trim().slice(0, 40), h: el.getBoundingClientRect().height, w: el.getBoundingClientRect().width })).filter((r) => r.h < 43.9 || r.w < 43.9);
    const wide = [...document.querySelectorAll(".apps-boxes *")].filter(seen).filter((el) => el.getBoundingClientRect().right > innerWidth + 0.5 && !el.closest(".help-block")).length;
    return { overflow: document.documentElement.scrollWidth - innerWidth, small, wide, controls: controls.length,
      openButtons: controls.filter((el) => el.textContent.trim() === "Abrir app" || el.textContent.trim() === "Open app").length,
      boxes: document.querySelectorAll(".apps-box").length }; })()`;
  const cases = [];
  for (const which of ["calm", "asks"]) for (const mode of ["simple", "advanced"]) for (const language of ["es", "en"]) {
    await size(390, 844);
    await evaluate(`window.show(${JSON.stringify(which)}, ${JSON.stringify(mode)}, ${JSON.stringify(language)})`);
    await until(`document.querySelectorAll(".apps-box").length === 4 && !document.querySelector(".apps-wait") && document.querySelector(".apps-box-model")`, "the boxes");
    await new Promise((resolve) => setTimeout(resolve, 150));
    if (shots && language === "es") for (const scheme of ["light", "dark"]) for (const width of [390, 1280]) {
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] }); await size(width, 1000);
      const height = await evaluate("document.documentElement.scrollHeight"); await size(width, Math.min(height, 3000));
      const shot = await send("Page.captureScreenshot", { format: "png" });
      writeFileSync(`${shots}/${which}-${mode}-${width}-${scheme}.png`, Buffer.from(shot.data, "base64"));
    }
    await size(390, 844);
    await evaluate(`document.querySelectorAll(".apps-box-toggle[aria-expanded=false]").forEach((el) => el.click())`);
    await evaluate(`document.querySelector(".apps-box-more")?.click()`);
    await evaluate(`document.querySelectorAll(".apps-boxes details").forEach((el) => { el.open = true; })`);
    await new Promise((resolve) => setTimeout(resolve, 200));
    cases.push({ which, mode, language, ...(await evaluate(measure)) });
  }
  // MOD-T12, by keyboard: the whole list, a reading that ends well and one that fails. The focus never leaves the button that was pressed.
  const press = async (key, code) => { for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key, code: key,
    windowsVirtualKeyCode: code, nativeVirtualKeyCode: code, ...(type === "keyDown" && key === "Enter" ? { text: "\r" } : {}) }); };
  const inBox = (app, name) => `document.querySelector('.apps-box[data-agent="${app}"] ${name}')`;
  const tabTo = async (app, name) => { for (let i = 0; i < 12; i++) { if (await evaluate(`document.activeElement === ${inBox(app, name)}`)) return true; await press("Tab", 9); } return false; };
  const button = (app) => evaluate(`(() => { const el = ${inBox(app, ".apps-box-refresh")}; return { text: el.textContent, focus: document.activeElement === el, waits: el.getAttribute("aria-disabled") === "true" }; })()`);
  const refreshBy = async (app) => {
    await evaluate(`${inBox(app, ".apps-box-toggle")}.focus()`);
    const reached = await tabTo(app, ".apps-box-refresh");
    await press("Enter", 13); await until(`${inBox(app, ".apps-box-refresh")}.getAttribute("aria-disabled") === "true"`, "the reading of " + app);
    const during = await button(app);
    await until(`${inBox(app, ".apps-box-refresh")}.getAttribute("aria-disabled") !== "true"`, "the end of the reading of " + app);
    return { reached, during, after: await button(app), said: await evaluate(`${inBox(app, ".apps-box-models [role=status]")}.textContent.trim()`) };
  };
  const keyboard = [];
  for (const language of ["es", "en"]) {
    await size(390, 844);
    await evaluate(`window.show("calm", "simple", ${JSON.stringify(language)})`);
    await until(`document.querySelectorAll(".apps-box").length === 4 && !document.querySelector(".apps-wait")`, "boxes before keyboard");
    await evaluate(`document.querySelectorAll(".apps-box-toggle[aria-expanded=false]").forEach((el) => el.click())`);
    const row = { language, copilot: await refreshBy("copilot"), codex: await refreshBy("codex"), calls: await evaluate("window.refreshCalls") };
    for (const app of ["codex", "copilot"]) {
      await tabTo(app, ".apps-box-more"); await press("Enter", 13);
      await until(`${inBox(app, ".apps-box-more")}.getAttribute("aria-expanded") === "true"`, "the whole list of " + app);
    }
    row.count = await evaluate(`["codex", "copilot"].map((app) => document.querySelectorAll('.apps-box[data-agent="' + app + '"] .apps-box-model').length)`);
    row.error = await evaluate(`${inBox("codex", ".apps-box-models-error")}.textContent`);
    row.retired = await evaluate(`${inBox("codex", ".apps-box-retired")}.textContent`);
    row.fits = await evaluate(measure);
    row.dots = await evaluate(`[...document.querySelectorAll(".apps-box-models-ask > .apps-box-muted")].filter((el) => el.offsetWidth > 0).length`);
    if (shots) for (const scheme of ["light", "dark"]) {
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
      const height = await evaluate("document.documentElement.scrollHeight"); await size(390, Math.min(height, 4000));
      const shot = await send("Page.captureScreenshot", { format: "png" });
      writeFileSync(`${shots}/models-${language}-390-${scheme}.png`, Buffer.from(shot.data, "base64")); await size(390, 844);
    }
    keyboard.push(row);
  }
  // the key button, for real: the services open and the focus is on the card of that service
  const focus = [];
  for (const mode of ["simple", "advanced"]) {
    await evaluate(`window.show("calm", ${JSON.stringify(mode)}, "en")`);
    await until(`document.querySelectorAll(".apps-box").length === 4 && !document.querySelector(".apps-wait")`, "the boxes");
    await evaluate(`[...document.querySelectorAll(".apps-box")].at(-1).querySelector(".apps-way[data-way=key] .btn").click()`);
    await until(`document.activeElement?.id === "apps-card-gemini"`, "the focus on the service");
    focus.push(await evaluate(`(() => { const r = document.activeElement.getBoundingClientRect(); return r.height > 0 && r.top >= 0 && r.bottom <= innerHeight; })()`));
  }
  console.log(JSON.stringify({ problems, cases, keyboard, focus }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__STYLES__", STYLES_IN_JS.replace('"', '\\"'))


def run_edge(profile: Path, shots: str = "", page: str = EDGE_PAGE, walk: str = EDGE_RUN):
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"   # one connection for many files (CI-T16)

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def do_GET(self):
            if self.path != "/age-t01.html":
                return super().do_GET()
            body = page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run([NODE, "--input-type=module", "-e", walk, f"http://127.0.0.1:{server.server_address[1]}/age-t01.html",
                               str(EDGE), str(profile), shots], capture_output=True, text=True, encoding="utf-8", timeout=200)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
@needs_edge
def test_in_edge_the_boxes_fit_at_390_px_and_the_key_button_leads_to_its_card(tmp_path):
    out = run_edge(tmp_path / "edge-profile")
    assert out["problems"] == [] and len(out["cases"]) == 8 and out["focus"] == [True, True]
    for case in out["cases"]:
        assert case["overflow"] <= 0 and case["wide"] == 0 and case["small"] == [] and case["boxes"] == 4 and case["controls"] > 10, case
        assert case["openButtons"] == 3, case  # at 390 px, each supported app keeps its own touch-sized button
    say = {"es": ("Leyendo…", "Actualizar", "Lista actualizada.", "No se pudieron leer. Sigue la lista del ", "Retirados: gpt-5-old, "),
           "en": ("Reading…", "Refresh", "List updated.", "Could not read. Keeping the list from ", "Retired: gpt-5-old, ")}
    assert [row["language"] for row in out["keyboard"]] == ["es", "en"]
    for row in out["keyboard"]:
        reading, refresh, updated, failed, retired = say[row["language"]]
        for app in ("copilot", "codex"):
            assert row[app]["reached"] is True and row[app]["during"] == {"text": reading, "focus": True, "waits": True}, row
            assert row[app]["after"] == {"text": refresh, "focus": True, "waits": False}, row
        assert row["copilot"]["said"] == updated and row["codex"]["said"] == "" and row["calls"] == ["copilot_cli", "codex_cli"], row
        assert row["dots"] == 0, row   # the button is on its own line here: no separator is left alone before it
        assert row["count"] == [16, 14] and row["error"].startswith(failed) and row["retired"].startswith(retired), row
        assert row["fits"]["overflow"] <= 0 and row["fits"]["wide"] == 0 and row["fits"]["small"] == [], row

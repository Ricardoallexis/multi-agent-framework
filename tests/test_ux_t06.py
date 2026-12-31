# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T06: «Inicio» becomes a «First steps» card on the welcome screen (simple mode only). While a setup step is missing the
card shows up to three of them, each with its first action. Simple mode always opens «New session» and never draws «Inicio»
as a row of the bar; the footer's «?» menu always has «First steps» (it opens #start); «Tiempos» (the technical times) is only
drawn in advanced mode. The card uses the model of «Inicio» (startRows and actionsFor), so a POST asks the same confirmation."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui3_context_panel import _shell_dom_prelude
from tests.test_gui5_t36 import _run_edge
from tests.test_gui_start import STEP_IDS, status
from tests.test_ux_t01a import _draw, run_scene

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__I18N__": JS / "i18n.js",
    "__MODE__": JS / "gui-mode.js", "__ROUTE__": JS / "route.js", "__MODEL__": JS / "sidebar-model.js",
    "__START_MODEL__": JS / "start-model.js", "__START__": JS / "start.js",
}


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body


def run_node(body: str):
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def pending(*ids: str, **extra) -> dict:
    """A GET /gui/api/start answer where only ``ids`` are still missing."""
    return status(done=[step for step in STEP_IDS if step not in ids], **extra)


# --- The model: up to three steps, each with its first action ---------------------------------------------------------------

@needs_node
def test_the_card_has_up_to_three_steps_and_none_when_nothing_is_missing():
    out = run_node("""
      const { firstSteps } = await import(__START_MODEL__);
      const ids = (value) => firstSteps(value).map((step) => step.id);
      console.log(JSON.stringify({ two: ids(%s), five: ids(%s), none: ids(%s), unknown: [ids(null), ids({}), ids(undefined)],
        withoutPending: ids(%s) }));
    """ % (json.dumps(pending("connect", "activate")), json.dumps(pending(*STEP_IDS)), json.dumps(pending()),
           json.dumps({**pending("connect"), "pending": []})))
    assert out["two"] == ["connect", "activate"]
    assert out["five"] == ["connect", "activate", "install"]          # the order of «Inicio», cut at three
    assert out["none"] == [] and out["unknown"] == [[], [], []] and out["withoutPending"] == []


@needs_node
def test_the_install_step_of_the_card_links_to_offices_and_uses_local_title():
    out = run_node("""
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const { firstSteps } = await import(__START_MODEL__);
      console.log(JSON.stringify(firstSteps(%s)));
    """ % json.dumps(pending("install", "connect")))
    assert out[0]["action"] == {"kind": "link", "label": "Connect an app", "href": "#apps"}
    assert out[1]["id"] == "install" and out[1]["title"] == "Install an office"
    assert out[1]["action"]["kind"] == "link" and out[1]["action"]["href"] == "#offices"


@needs_node
def test_the_cards_first_action_is_the_confirmed_post_of_the_model_of_inicio():
    out = run_node("""
      const { firstSteps, startRows, REAL_MODELS_NOTE } = await import(__START_MODEL__);
      const value = %s;
      console.log(JSON.stringify({ card: firstSteps(value)[0].action, row: startRows(value)[0].actions[0], note: REAL_MODELS_NOTE }));
    """ % json.dumps(pending("real_run", offer_real=True)))
    assert out["card"] == out["row"]                                  # the same object shape: no copy of the logic
    assert out["card"]["kind"] == "post" and out["card"]["confirm"] is True and out["card"]["note"] == out["note"]
    assert out["card"]["path"] == "/gui/api/settings/models" and out["card"]["body"] == {"models": "real"}


# --- Start and the bar ------------------------------------------------------------------------------------------------------

@needs_node
def test_simple_mode_always_opens_new_session_and_advanced_keeps_its_start():
    out = run_node("""
      const { initialSection } = await import(__ROUTE__);
      console.log(JSON.stringify({ simple: [initialSection("simple"), initialSection("simple", true), initialSection("simple", false)],
        advanced: [initialSection("advanced"), initialSection("advanced", true)] }));
    """)
    assert out["simple"] == ["new", "new", "new"]
    assert out["advanced"] == ["sessions", "sessions"]


@needs_node
def test_start_is_no_row_of_the_simple_bar_with_or_without_steps_and_advanced_is_as_before():
    out = run_node("""
      const { barRows, navigationSections } = await import(__MODEL__);
      const builtins = [{ id: "sessions", label: "Sessions", mode: "simple" }, { id: "usage", label: "Usage", mode: "simple" },
        { id: "start", label: "Start", mode: "simple" }];
      const extensions = [{ id: "offices", label: "Offices", group: "primary", mode: "simple" },
        { id: "apps", label: "Apps", group: "primary", mode: "simple" }];
      const ids = (rows) => rows.map((row) => row.id);
      const bar = (mode, start) => ids(barRows(navigationSections(builtins, extensions, [], mode, start),
        { mode, sections: [...builtins, ...extensions], startPending: start }));
      const primary = (mode, start) => ids(navigationSections(builtins, extensions, [], mode, start).primary);
      const more = (mode, start) => ids(navigationSections(builtins, extensions, [], mode, start).more);
      console.log(JSON.stringify({ simpleWith: bar("simple", true), simpleWithout: bar("simple", false),
        simplePrimary: primary("simple", true), simpleMore: more("simple", true),
        advancedWith: primary("advanced", true), advancedWithout: primary("advanced", false), advancedMore: more("advanced", false) }));
    """)
    assert "start" not in out["simpleWith"] and "start" not in out["simpleWithout"] and "start" not in out["simplePrimary"]
    assert "start" in out["simpleMore"]                                # still in Ctrl+K and at #start
    assert out["advancedWith"][0] == "start"                           # advanced: the behaviour of e44964a
    assert "start" not in out["advancedWithout"] and "start" in out["advancedMore"]


@needs_node
@pytest.mark.parametrize(("lang", "label"), [("en", "First steps"), ("es", "Primeros pasos")])
@pytest.mark.parametrize("start_pending", [True, False])
def test_the_help_menu_always_offers_first_steps_and_it_opens_start(lang, label, start_pending):
    out = run_scene(_draw("simple") + r"""
  const button = one("help-menu-btn");
  const menu = () => document.getElementById("help-menu");
  const items = () => all(menu()).filter((node) => /^menuitem/.test(node.getAttribute("role") || ""));
  click(button);
  await pause();
  const item = items().find((node) => text(node) === __LABEL__);
  const before = location.hash;
  if (item) click(item);
  await pause();
  console.log(JSON.stringify({ found: Boolean(item), role: item && item.getAttribute("role"), before, after: location.hash,
    closed: menu().hidden }));
""".replace("__LABEL__", json.dumps(label)), lang=lang, start_pending=start_pending)
    assert out["found"] is True and out["role"] == "menuitem"
    assert out["before"] != "#start" and out["after"] == "#start" and out["closed"] is True


# --- The card and «Inicio» in the DOM ------------------------------------------------------------------------------------

SCENE = r"""
  const { render, html } = await import(__PREACT__);
  const { setLanguage, t } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { FirstStepsCard, Start } = await import(__START__);
  setLanguage(__LANG__);
  setCurrentMode(__GUI_MODE__);
  const START = __STATUS__;
  const calls = [];
  globalThis.fetch = async (path, options = {}) => {
    const url = String(path), method = options.method || "GET";
    calls.push({ method, url, body: options.body ? JSON.parse(options.body) : null });
    const json = (body) => ({ ok: true, status: 200, json: async () => body });
    if (url.startsWith("/gui/api/start")) return json(START);
    if (url === "/gui/api/offices") return json({ offices: [], example_available: false });
    if (url === "/gui/api/settings/models") return json({ models: "real", text: "Saved." });
    return json({});
  };
  const root = document.createElement("div");
  document.body.appendChild(root);
  const all = (scope = root) => allElements(scope);
  const byClass = (name, scope = root) => all(scope).filter((node) => hasClass(node, name));
  const text = (node) => node.textContent.replace(/\s+/g, " ").trim();
  const click = (node) => node.emit("click", { target: node });
  const pause = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));
  const drawCard = () => render(html`<${FirstStepsCard} token="fake" />`, root);
"""


def run_dom(steps: str, *, mode: str = "simple", lang: str = "en", answer: dict | None = None):
    body = (SCENE.replace("__LANG__", json.dumps(lang)).replace("__GUI_MODE__", json.dumps(mode))
            .replace("__STATUS__", json.dumps(answer if answer is not None else status())))
    return run_node(_shell_dom_prelude() + body + steps + "\n  render(null, root);\n")


@needs_node
def test_the_card_draws_two_missing_steps_with_their_actions_and_a_link_to_all_of_them():
    out = run_dom("""
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  const card = byClass("first-steps")[0];
  console.log(JSON.stringify({ title: text(byClass("first-steps-title")[0]), steps: byClass("first-step").map((n) => text(byClass("first-step-title", n)[0])),
    actions: byClass("first-step-action").map((n) => [n.localName, n.getAttribute("href"), text(n)]),
    all: byClass("first-steps-all").map((n) => [n.getAttribute("href"), text(n)]), label: card.getAttribute("aria-label") }));
""", answer=pending("connect", "activate"))
    assert out["title"] == "First steps" and out["label"] == "First steps"
    assert out["steps"] == ["Connect an app", "Activate the app"]
    assert out["actions"] == [["a", "#apps", "Connect an app"], ["a", "#apps", "Activate an app"]]
    assert out["all"] == [["#start", "See all steps"]]


@needs_node
def test_the_card_text_is_spanish_in_spanish():
    out = run_dom("""
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  console.log(JSON.stringify({ title: text(byClass("first-steps-title")[0]), step: text(byClass("first-step-title")[0]),
    all: text(byClass("first-steps-all")[0]) }));
""", lang="es", answer=pending("connect"))
    assert out == {"title": "Primeros pasos", "step": "Conecta una app", "all": "Ver todos los pasos"}


@needs_node
def test_the_install_step_of_the_card_opens_offices():
    out = run_dom("""
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  const link = byClass("first-step-action")[0];
  console.log(JSON.stringify({ href: link.getAttribute("href"), name: text(link), steps: byClass("first-step").length }));
""", answer=pending("install", "try_mock", "real_run"))
    assert out == {"href": "#offices", "name": "Create or import an office", "steps": 3}


@needs_node
@pytest.mark.parametrize(("mode", "answer"), [("simple", pending()), ("advanced", pending("connect")),
                                              ("simple", {**pending("connect"), "pending": []})])
def test_the_card_is_not_drawn_without_missing_steps_or_in_advanced_mode(mode, answer):
    out = run_dom("""
  drawCard();
  await waitUntil(() => calls.some((call) => call.url.startsWith("/gui/api/start")), 3000, "the status read");
  await pause(150);
  console.log(JSON.stringify({ cards: byClass("first-steps").length }));
""", mode=mode, answer=answer)
    assert out == {"cards": 0}


@needs_node
def test_a_post_from_the_card_asks_the_same_confirmation_as_inicio_before_it_runs():
    answer = pending("real_run", offer_real=True)
    out = run_dom("""
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  const action = byClass("first-step-action")[0];
  const posts = () => calls.filter((call) => call.method === "POST").map((call) => [call.url, call.body]);
  const o = { label: text(action), tag: action.localName, beforeClick: posts() };
  click(action);
  await waitUntil(() => byClass("start-confirm").length === 1, 3000, "the confirmation");
  o.afterFirstClick = posts();
  o.note = text(byClass("start-confirm")[0].childNodes.find((n) => n.localName === "p"));
  const sure = byClass("start-confirm")[0].childNodes.filter((n) => n.localName === "button")[0];
  click(sure);
  await waitUntil(() => posts().length === 1, 3000, "the post");
  o.afterConfirm = posts();
  // the same note «Inicio» draws for the same step
  render(html`<${Start} token="fake" />`, root);
  await waitUntil(() => byClass("start-step").length === 1, 3000, "Inicio");
  click(byClass("start-actions")[0].childNodes.filter((n) => n.localName === "button")[0]);
  await waitUntil(() => byClass("start-confirm").length === 1, 3000, "the confirmation of Inicio");
  o.inicioNote = text(byClass("start-confirm")[0].childNodes.find((n) => n.localName === "p"));
  console.log(JSON.stringify(o));
""", answer=answer)
    assert out["label"] == "Switch to real models" and out["tag"] == "button"
    assert out["beforeClick"] == [] and out["afterFirstClick"] == []   # one click only opens the question
    assert out["note"] == out["inicioNote"] == ("Real models may cost money or use your quota. You can return to test mode later, in "
                                                "“First steps”.")
    assert out["afterConfirm"] == [["/gui/api/settings/models", {"models": "real"}]]


@needs_node
@pytest.mark.parametrize(("mode", "times"), [("simple", 0), ("advanced", 1)])
def test_the_technical_times_are_only_in_advanced_mode(mode, times):
    out = run_dom("""
  render(html`<${Start} token="fake" />`, root);
  await waitUntil(() => byClass("start-step").length > 0, 3000, "Inicio");
  console.log(JSON.stringify({ times: byClass("start-times").length, steps: byClass("start-step").length }));
""", mode=mode, answer=pending("connect", "activate"))
    assert out == {"times": times, "steps": 2}


# --- UX-T38: who will work with you, before anything else ------------------------------------------------------------------

def card_model(value: dict, lang: str = "en") -> list[dict]:
    return run_node("""
      const { setLanguage } = await import(__I18N__);
      setLanguage(%s);
      const { firstSteps } = await import(__START_MODEL__);
      console.log(JSON.stringify(firstSteps(%s)));
    """ % (json.dumps(lang), json.dumps(value)))


def with_activation(value: dict, applicable: bool) -> dict:
    """``value`` where an app that does jobs was found on this computer, or was not."""
    steps = [{**step, "applicable": applicable} if step["id"] == "activate" else step for step in value["steps"]]
    return {**value, "steps": steps, "pending": [step for step in value["pending"] if applicable or step != "activate"]}


@needs_node
@pytest.mark.parametrize(("discovery", "found", "label"), [
    (None, False, "Search for apps"), ("declined", False, "Search for apps"), ("accepted", True, "Activate an app"),
    ("accepted", False, "Connect an app")])
def test_with_nobody_to_work_the_card_has_one_step_and_it_leads_to_apps(discovery, found, label):
    value = with_activation(pending(*STEP_IDS, who_can_work="none", discovery=discovery), found)
    steps = card_model(value)
    assert [(step["title"], step["note"], step["action"]) for step in steps] == [
        ("Choose who will work with you", "It can be an app on this computer or a model.", {"kind": "link", "label": label, "href": "#apps"})]


@needs_node
@pytest.mark.parametrize("state", ["none", "paused"])
def test_the_one_step_is_there_when_every_step_was_done_before(state):
    assert len(card_model(pending(who_can_work=state, discovery="accepted"))) == 1


@needs_node
@pytest.mark.parametrize("extra", [{}, {"who_can_work": "unknown"}, {"who_can_work": "ready"}, {"who_can_work": "something new"},
                                   {"who_can_work": None}])
def test_ready_unknown_or_an_answer_without_the_state_changes_nothing(extra):
    assert [step["id"] for step in card_model(pending(*STEP_IDS, **extra))] == ["connect", "activate", "install"]
    assert card_model(pending(**extra)) == []


CARD_FACTS = """
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  const card = byClass("first-steps")[0];
  await pause(150);
  console.log(JSON.stringify({ title: text(byClass("first-steps-title")[0]), label: card.getAttribute("aria-label"),
    steps: byClass("first-step").map((n) => text(byClass("first-step-title", n)[0])),
    notes: byClass("first-steps-note").map(text), text: text(card),
    actions: byClass("first-step-action").map((n) => [n.localName, n.getAttribute("href"), text(n)]),
    all: byClass("first-steps-all").map((n) => n.getAttribute("href")), calls: calls.map((call) => [call.method, call.url]) }));
"""


@needs_node
@pytest.mark.parametrize(("lang", "title", "step", "action", "note"), [
    ("en", "First steps", "Choose who will work with you", "Search for apps", "It can be an app on this computer or a model."),
    ("es", "Primeros pasos", "Elige quién va a trabajar contigo", "Buscar apps", "Puede ser una app de este equipo o un modelo.")])
def test_the_card_asks_first_who_will_work_with_you_and_searches_for_nothing(lang, title, step, action, note):
    out = run_dom(CARD_FACTS, lang=lang, answer=pending(*STEP_IDS, who_can_work="none", discovery=None))
    assert out["title"] == out["label"] == title and out["steps"] == [step] and out["notes"] == [note]
    assert out["actions"] == [["a", "#apps", action]] and out["all"] == ["#start"]       # the other steps are one link away
    assert out["calls"] == [["GET", "/gui/api/start"]]


@needs_node
@pytest.mark.parametrize(("lang", "title", "step", "action", "note"), [
    ("en", "Your apps are paused", "Activate one again so it can work with you.", "Review and activate", "Your chats and documents stay open."),
    ("es", "Tus apps están en pausa", "Vuelve a activar una para que trabaje contigo.", "Revisar y activar",
     "Tus chats y documentos siguen abiertos.")])
@pytest.mark.parametrize("missing", [(), ("real_run",)])
def test_the_card_says_that_every_app_is_paused_also_when_no_step_is_missing(lang, title, step, action, note, missing):
    out = run_dom(CARD_FACTS, lang=lang, answer=pending(*missing, who_can_work="paused", discovery="accepted"))
    assert out["title"] == out["label"] == title and out["steps"] == [step] and out["notes"] == [note]
    assert out["actions"] == [["a", "#apps", action]] and out["calls"] == [["GET", "/gui/api/start"]]
    assert out["all"] == (["#start"] if missing else [])           # with no step left, that page would say «No steps remain»


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_card_never_says_mock_in_simple_mode(lang):
    for answer in (pending("install", "try_mock", "real_run"), pending("try_mock"), pending(*STEP_IDS, who_can_work="none"),
                   pending(who_can_work="paused")):
        assert "mock" not in run_dom(CARD_FACTS, lang=lang, answer=answer)["text"].lower()
    out = run_dom("""
  drawCard();
  await waitUntil(() => byClass("first-steps").length === 1, 3000, "the card");
  click(byClass("first-step-action")[0]);
  await waitUntil(() => byClass("start-confirm").length === 1, 3000, "the confirmation");
  console.log(JSON.stringify({ text: text(byClass("first-steps")[0]) }));
""", lang=lang, answer=pending("real_run", offer_real=True))
    assert "mock" not in out["text"].lower() and ("test mode" if lang == "en" else "modo de prueba") in out["text"]


@needs_node
def test_the_state_never_locks_the_program():
    """Decision 2: it is the first and only thing offered, and help, settings, chats and documents stay open."""
    out = run_node("""
      const { initialSection, parseRoute } = await import(__ROUTE__);
      const { inStartSidebar, startRows } = await import(__START_MODEL__);
      const value = %s;
      console.log(JSON.stringify({ first: initialSection("simple", inStartSidebar(value)), rows: startRows(value).map((row) => row.id),
        open: ["#new/run/r1", "#customize", "#usage", "#start"].map((hash) => parseRoute(hash).section) }));
    """ % json.dumps(pending(*STEP_IDS, who_can_work="none")))
    assert out == {"first": "new", "rows": STEP_IDS, "open": ["new", "customize", "usage", "start"]}
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    assert "who_can_work" not in view                                # the chat does not read it: nothing there depends on it


# --- Wiring and texts ---------------------------------------------------------------------------------------------------

def test_the_welcome_screen_mounts_the_card_and_the_texts_exist_in_both_languages():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    assert 'import { FirstStepsCard } from "./start.js";' in view
    assert "${welcome && !officeId && html`<${FirstStepsCard} token=${token} />`}" in view
    assert "<${FirstStepsCard} token=${token} />${folderStart}" not in view  # the single sessions' welcomes do not get it
    assert view.count("<${FirstStepsCard}") == 1
    shell = (JS / "shell.js").read_text(encoding="utf-8")
    assert 'navigate("start")' in shell and 't("shell.first_steps")' in shell
    for lang, expected in (("en", ("First steps", "See all steps")), ("es", ("Primeros pasos", "Ver todos los pasos"))):
        start = (STATIC_DIR / "i18n" / lang / "start.js").read_text(encoding="utf-8")
        shell_text = (STATIC_DIR / "i18n" / lang / "shell.js").read_text(encoding="utf-8")
        assert f'"start.card_title": "{expected[0]}"' in start and f'"start.card_all": "{expected[1]}"' in start
        assert f'"shell.first_steps": "{expected[0]}"' in shell_text


# --- Criterion 8: the box stays on the first screen at 390 px ---------------------------------------------------------------

EDGE_BODY = r"""
        const titles = {
          en: ["Install an office", "Do a job in test mode and view the document", "Connect an app"],
          es: ["Instala una oficina", "Haz un trabajo en modo de prueba y mira el documento", "Conecta una app"],
        };
        const labels = { en: ["Create or import an office", "Try in test mode", "Connect an app"], es: ["Crear o importar una oficina", "Hacer una prueba", "Conectar una app"] };
        // UX-T38: the one step of who works with you and the pause: a step, its action and a line under them.
        const who = {
          en: { none: ["First steps", "Choose who will work with you", "Search for apps", "It can be an app on this computer or a model."],
            paused: ["Your apps are paused", "Activate one again so it can work with you.", "Review and activate", "Your chats and documents stay open."] },
          es: { none: ["Primeros pasos", "Elige quién va a trabajar contigo", "Buscar apps", "Puede ser una app de este equipo o un modelo."],
            paused: ["Tus apps están en pausa", "Vuelve a activar una para que trabaje contigo.", "Revisar y activar", "Tus chats y documentos siguen abiertos."] },
        };
        const heading = { en: ["First steps", "See all steps", "Welcome"], es: ["Primeros pasos", "Ver todos los pasos", "Bienvenida"] };
        const [width, height] = [390, 844];
        await resize(width, height);
        for (const lang of ["en", "es"]) for (const count of [0, 2, 3, "none", "paused"]) {
          const only = who[lang][count];
          const rows = only ? `<li class="first-step"><span class="first-step-title">${only[1]}</span>
            <a class="btn secondary first-step-action" href="#apps">${only[2]}</a></li>` : [0, 1, 2].slice(0, count).map((i) => `<li class="first-step"><span class="first-step-title">${titles[lang][i]}</span>
            <a class="btn secondary first-step-action" href="#apps">${labels[lang][i]}</a></li>`).join("");
          const card = count ? `<section class="first-steps"><div class="first-steps-head"><h2 class="first-steps-title">${only ? only[0] : heading[lang][0]}</h2></div>
            <ul class="first-steps-list">${rows}</ul>${only ? `<span class="first-steps-note muted small">${only[3]}</span>` : ""}<a class="first-steps-all" href="#start">${heading[lang][1]}</a></section>` : "";
          const form = `<div class="ns-composer-shell"><form class="ns-composer"><textarea id="ns-composer-input" aria-label="Message"></textarea>
            <div class="ns-box-controls"><button type="button" class="ns-plus">＋</button><button type="submit" class="btn ns-send">↑</button></div></form></div>`;
          const markup = `<div style="padding-top:56px"><main class="content"><div class="ns ns-welcome">${card}
            <div class="ns-intro"><h1 class="ns-title">${heading[lang][2]}</h1><svg class="ns-home-mark" viewBox="0 0 10 10"></svg></div>${form}</div></main></div>`;
          await load(markup, ".ns-composer-shell");
          const m = await evaluate(`(() => { const box = document.getElementById("ns-composer-input").getBoundingClientRect();
            const cardEl = document.querySelector(".first-steps"); const c = cardEl && cardEl.getBoundingClientRect();
            return { textareaBottom: box.bottom, textareaTop: box.top, innerHeight, cardBottom: c ? c.bottom : null,
              cardRight: c ? c.right : null, innerWidth, noHScroll: document.documentElement.scrollWidth <= innerWidth,
              targets: [...document.querySelectorAll(".first-step-action, .first-steps-all")].map((el) => el.getBoundingClientRect().height) }; })()`);
          cases.push({ lang, count, ...m });
        }
"""


@needs_node
@needs_edge
def test_the_card_does_not_push_the_text_box_off_the_first_screen_at_390px(tmp_path):
    out = _run_edge(EDGE_BODY, tmp_path)
    assert len(out) == 10
    for case in out:
        assert case["textareaBottom"] <= case["innerHeight"], case          # the box is visible without scrolling
        assert case["noHScroll"] is True, case
        assert all(height >= 44 - 0.5 for height in case["targets"]), case   # every target of the card is at least 44 px
        if case["count"]:
            assert case["cardRight"] <= case["innerWidth"] + 0.5, case
            assert case["cardBottom"] < case["textareaTop"], case            # the card sits above the box

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T37: «Who prepares the drafts» says what a draft is, lists the active apps first, then the models that respond and, folded, the
rest; and the app the person leaves marked there comes already chosen in offices and projects.

The mark is a preference and nothing more: it has its own key, it changes no model, it starts and permits nothing, and an app that
cannot be used is said, never swapped. The services run over the recording adapters of UX-T28; the page and the chooser run in Node.
The block is measured at 390 px in ``test_ux_t28.py``."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import gui_settings
from multiagent.services.connections import APPS as CONNECTED_APPS
from multiagent.services.errors import ServiceError
from multiagent.services.gui_settings import GUI_SETTINGS_FILE, draft_model_in_use, load_file
from tests.test_ux_t23 import PAGE, needs_node, run_node
from tests.test_ux_t28 import (
    BLOCK, CHOSEN, JS, LOCAL, PAYLOAD, REMOTE, ROUTE, ask, world,  # noqa: F401  (world is a fixture)
)

APPS = STATIC_DIR / "extensions" / "apps"
LEFT = "claude_cli"


def saved(made):
    return load_file(made.settings.local_dir)


# --- the setting ------------------------------------------------------------------------------------------------------------

def test_the_app_is_saved_read_and_cleared_with_its_own_key(world):
    made = world()
    choose = made.services.gui_settings.set_draft_choice
    assert made.view()["app"] is None and "draft_app" not in saved(made)
    view = choose({"app": LEFT})
    assert view["app"] == LEFT == made.view()["app"]
    assert (view["model"], view["source"]) == (LOCAL, "config") and "draft_model" not in saved(made)
    assert saved(made)["draft_app"]["app"] == LEFT and saved(made)["draft_app"]["by"] == "user:gui@gui"
    assert choose({"app": None})["app"] is None and "draft_app" not in saved(made)


@pytest.mark.parametrize("order", [("app", "model"), ("model", "app")])
def test_the_app_and_the_model_are_kept_apart_in_both_orders(world, order):
    made = world()
    choose = made.services.gui_settings.set_draft_choice
    values = {"app": "codex_cli", "model": REMOTE}
    for field in order:
        choose({field: values[field]})
    assert (made.view()["app"], made.view()["model"], made.view()["source"]) == ("codex_cli", REMOTE, "gui")
    made.services.gui_settings.set_mode("advanced")                      # any other setting saved later keeps both
    assert (made.view()["app"], made.view()["model"]) == ("codex_cli", REMOTE)
    choose({order[0]: None})                                             # clearing one leaves the other
    assert (made.view()["app"], made.view()["model"]) == ((None, REMOTE) if order[0] == "app" else ("codex_cli", LOCAL))


def test_a_settings_file_from_before_and_a_broken_mark_read_as_no_app(world):
    made = world()
    path = made.settings.local_dir / GUI_SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    before = {"schema": "maf.gui-settings/1", "mode": "advanced", "draft_model": {"model": REMOTE, "at": "x", "by": "user:gui@gui"}}
    path.write_text(json.dumps(before), encoding="utf-8")
    assert (made.view()["app"], made.view()["model"], made.view()["source"]) == (None, REMOTE, "gui")
    assert json.loads(path.read_text(encoding="utf-8")) == before         # reading writes nothing
    for broken in ("codex_cli", {"app": "codex_cli"}, {"app": 4, "at": "x", "by": "y"}, {"app": ["codex_cli"], "at": "x", "by": "y"},
                   {"app": "codex_acp", "at": "x", "by": "y"}, {"app": "gone_cli", "at": "x", "by": "y"}):
        path.write_text(json.dumps({**before, "draft_app": broken}), encoding="utf-8")
        assert made.view()["app"] is None and made.view()["model"] == REMOTE


def test_only_the_person_at_the_gui_marks_and_only_an_app_of_the_chooser(world):
    made = world()
    choose = made.services.gui_settings.set_draft_choice
    for actor, channel in (("user:ana", "gui"), ("user:gui", "api"), ("system:worker", "gui")):
        with pytest.raises(ServiceError) as caught:
            choose({"app": LEFT}, actor=actor, channel=channel)
        assert caught.value.status == 422
    for value in ("", "missing", "codex_acp", "ollama", 3, True, ["codex_cli"]):
        with pytest.raises(ServiceError) as caught:
            choose({"app": value})
        assert caught.value.status == 422
    with pytest.raises(ServiceError):
        made.services.gui_settings.set_value("draft_app", LEFT)
    assert "draft_app" not in saved(made)


def test_a_refused_model_leaves_the_app_marked(world):
    made = world(gemini_api_key="")
    choose = made.services.gui_settings.set_draft_choice
    choose({"app": LEFT})
    for model, status in ((REMOTE, 409), ("missing", 422)):
        with pytest.raises(ServiceError) as caught:
            choose({"model": model, "app": None})
        assert caught.value.status == status and made.view()["app"] == LEFT
    assert choose({"model": LOCAL, "app": None})["app"] is None


@pytest.mark.parametrize("use", ["new_chat", "recipe", "office", "project", "stage", "export", "import"])
def test_a_marked_app_changes_no_model_and_never_runs_by_itself(world, monkeypatch, use):
    made = world()
    monkeypatch.setattr(made.services.executors, "run_task", lambda *args, **kwargs: pytest.fail("the mark started an app"))
    made.services.gui_settings.set_draft_choice({"app": LEFT})
    ask(made.services, use, confirm=True)
    assert set(made.calls) == {"ollama"} and draft_model_in_use(made.services) == LOCAL
    made.calls.clear()
    made.choose(REMOTE)                                                   # the model of before is what a chat and a recipe use
    assert made.view()["app"] == LEFT
    ask(made.services, use, confirm=True)
    assert set(made.calls) == {"gemini"}


def test_the_route_saves_each_part_and_only_what_it_receives(world):
    made = world()
    token = ensure_token(made.settings.gui_token_file)
    client, auth = TestClient(create_app(services=made.services), base_url="http://localhost"), {"Authorization": f"Bearer {token}"}
    put = lambda body: client.put(ROUTE, json=body, headers=auth)         # noqa: E731
    assert client.put(ROUTE, json={"app": LEFT}).status_code == 401
    for body in ({}, {"app": 3}, {"app": "codex_acp"}, {"app": "codex_cli", "actor": "system"}, {"app": "missing"}):
        assert put(body).status_code == 422
    assert put({"app": LEFT}).json()["app"] == LEFT
    kept = put({"model": REMOTE}).json()                                  # the body of UX-T28 still works and leaves the app
    assert (kept["app"], kept["model"], kept["source"]) == (LEFT, REMOTE, "gui")
    both = put({"model": None, "app": None}).json()
    assert (both["app"], both["model"], both["source"]) == (None, LOCAL, "config")
    assert client.get(ROUTE, headers=auth).json()["app"] is None and made.calls == []


# --- the section of «Apps and models» ----------------------------------------------------------------------------------------

VIEW = f"""
  Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
  const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
  const m = await import({json.dumps((APPS / 'model.js').as_uri())});
  const PAYLOAD = {json.dumps(PAYLOAD)}, CHOSEN = {json.dumps(CHOSEN)};
""" + r"""
  const good = (id, change = {}) => ({ id, kind: "executor", measured: true, installed: true, session: "signed_in", enabled: true, available: true, ...change });
  const limited = { available: false, reason: "limit_reached", limit: { resets_at: null } };
  const appsOf = (rows, states, mode = "simple") => m.buildAppsView({ connections: rows }, null, mode,
    { executors: Object.entries(states).map(([id, state]) => ({ id, state })) }, true).executors;
  const short = (rows) => rows.map((item) => [item.name, item.checked, item.usable]);
"""


def view_of(body):
    return run_node(VIEW + body)


@needs_node
def test_the_active_apps_come_first_then_the_models_that_respond_and_the_rest_is_folded():
    out = view_of(r"""
      const apps = appsOf([good("copilot_cli"), good("codex_acp"), good("antigravity_cli", { available: false, reason: "disabled" }), good("codex_cli", limited), good("claude_cli")],
        { claude_cli: "active", codex_cli: "active", codex_acp: "active", copilot_cli: "ready", antigravity_cli: "no_session" });
      const said = (language) => {
        setLanguage(language);
        const view = m.draftModelView(PAYLOAD, apps, "simple");
        return { apps: short(view.apps), models: short(view.models), off: short(view.off), label: view.offLabel, reasons: [...view.apps, ...view.off].map((item) => item.reasonText) };
      };
      console.log(JSON.stringify({ en: said("en"), es: said("es") }));
    """)
    for language in ("en", "es"):
        assert out[language]["apps"] == [["Claude", False, True], ["Codex", False, True]]         # Codex has no quota now: it says so
        assert out[language]["models"] == [["qwen3:8b", True, True], ["gemini-example", False, True]]
        assert out[language]["off"] == [["gpt-example", False, False]]
    assert (out["en"]["label"], out["es"]["label"]) == ("Not set up (1)", "Sin configurar (1)")
    assert out["en"]["reasons"][0] == "" and "imit" in out["en"]["reasons"][1] and out["en"]["reasons"][2] == "No API key is configured."


@needs_node
def test_only_one_row_is_marked_and_the_model_that_still_works_is_named():
    out = view_of(r"""
      setLanguage("en");
      const apps = appsOf([good("claude_cli"), good("codex_cli")], { claude_cli: "active", codex_cli: "active" });
      const see = (payload) => { const view = m.draftModelView(payload, apps, "simple");
        return { on: [...view.apps, ...view.models, ...view.off].filter((item) => item.checked).map((item) => item.id), rest: view.restText, clear: view.clear }; };
      const down = PAYLOAD.models.map((item) => (item.id === PAYLOAD.model ? { ...item, available: false, reason: "unreachable" } : item));
      console.log(JSON.stringify({ none: see(PAYLOAD), model: see(CHOSEN), app: see({ ...PAYLOAD, app: "codex_cli" }), both: see({ ...CHOSEN, app: "codex_cli" }),
        down: see({ ...PAYLOAD, app: "codex_cli", models: down }), alone: see({ ...PAYLOAD, models: down }), old: see({ ...PAYLOAD, app: undefined }) }));
    """)
    assert out["none"] == out["old"] == {"on": [LOCAL], "rest": "", "clear": ""}
    assert out["model"] == {"on": [REMOTE], "rest": "", "clear": "model"}
    assert out["app"] == {"on": ["codex_cli"], "rest": "Everything else is still prepared by qwen3:8b.", "clear": "app"}
    assert out["both"] == {"on": ["codex_cli"], "rest": "Everything else is still prepared by gemini-example.", "clear": "app"}
    assert "qwen3:8b" in out["down"]["rest"] and "Not responding." in out["down"]["rest"]
    assert out["alone"]["on"] == [LOCAL] and "qwen3:8b" in out["alone"]["rest"] and "Not responding." in out["alone"]["rest"]


@needs_node
def test_a_marked_app_that_cannot_be_used_stays_in_view_with_its_reason():
    out = view_of(r"""
      setLanguage("en");
      const see = (rows, states) => { const view = m.draftModelView({ ...PAYLOAD, app: "codex_cli" }, appsOf(rows, states), "simple");
        return view.apps.map((item) => [item.id, item.checked, item.usable, item.reasonText]); };
      const claude = good("claude_cli");
      console.log(JSON.stringify({
        limit: see([claude, good("codex_cli", limited)], { claude_cli: "active", codex_cli: "active" }),
        paused: see([claude, good("codex_cli", { available: false, reason: "disabled" })], { claude_cli: "active", codex_cli: "paused" }),
        off: see([claude, good("codex_cli", { available: false, reason: "disabled" })], { claude_cli: "active", codex_cli: "ready" }),
        gone: see([claude, good("codex_cli", { installed: false, available: false, reason: "not_installed" })], { claude_cli: "active", codex_cli: "not_installed" }),
        missing: see([claude], { claude_cli: "active" }),
      }));
    """)
    for case, rows in out.items():
        assert [item[:2] for item in rows] == [["claude_cli", False], ["codex_cli", True]], case      # never swapped for the other one
        assert rows[1][3], case
    assert "imit" in out["limit"][1][3] and out["limit"][1][2] is True          # a limit ends by itself: the mark can still be put
    assert (out["paused"][1][3], out["off"][1][3], out["gone"][1][3]) == ("Paused", "Activation needed", "Install needed")
    assert [out[case][1][2] for case in ("paused", "off", "gone", "missing")] == [False] * 4


@needs_node
def test_a_model_the_person_chose_is_never_hidden_and_a_page_without_apps_says_it():
    out = view_of(r"""
      setLanguage("en");
      const noKey = CHOSEN.models.map((item) => (item.id === CHOSEN.model ? { ...item, available: false, reason: "key_missing" } : item));
      const lost = m.draftModelView({ ...CHOSEN, models: noKey }, [], "simple"), plain = m.draftModelView(PAYLOAD, [], "simple");
      const old = m.draftModelView(PAYLOAD);
      console.log(JSON.stringify({ lost: [lost.models.map((item) => [item.id, item.checked, item.usable, item.reasonText]), lost.off.length],
        plain: [plain.apps.length, plain.models.length], nothing: [m.draftModelView(null), m.draftModelView({ models: [] })], old: old.models.length }));
    """)
    assert [REMOTE, True, False, "No API key is configured."] in out["lost"][0] and out["lost"][1] == 1
    assert out["plain"] == [0, 2] and out["nothing"] == [None, None] and out["old"] == 2


ACTIVE = r"""
      server.snapshot.connections = [server.snapshot.connections[0], { ...codex, available: true, reason: null, missing_step: null },
        { ...claude, available: true, reason: null, missing_step: null }, { ...codex, id: "copilot_cli" }];
      server.activations = { executors: [activation("claude_cli", "active"), activation("codex_cli", "active"), activation("copilot_cli", "ready")] };
      const fold = () => allElements(block()).find((node) => hasClass(node, "apps-draft-off")) || null;
      const nameOf = (node) => words(allElements(node).find((part) => part.localName === "strong"));
      const named = (name) => rows().find((node) => nameOf(node) === name);
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_press_saves_only_the_mark_and_a_model_takes_it_off(mode):
    out = run_node(PAGE + BLOCK + ACTIVE + f"""
      server[DRAFT] = {json.dumps(PAYLOAD)};
      open({json.dumps(mode)});
      await waitUntil(() => block() && rows().length === 5, 5000, "the block");
      await settle();
      const first = rows().map((node) => [nameOf(node), node.getAttribute("aria-pressed") === "true"]), shut = !fold().hasAttribute("open") && !fold().open;
      const from = calls.length;
      server[DRAFT] = {json.dumps({**PAYLOAD, "app": "codex_cli"})};
      named("Codex").emit("click");
      await waitUntil(() => named("Codex").getAttribute("aria-pressed") === "true", 5000, "the app");
      const marked = {{ text: words(block()), on: choices().filter((item) => item.checked).length }};
      server[DRAFT] = {json.dumps(PAYLOAD)};
      button(block(), "Do not mark any app").emit("click");
      await waitUntil(() => named("Codex").getAttribute("aria-pressed") === "false", 5000, "no app");
      server[DRAFT] = {json.dumps(CHOSEN)};
      named("gemini-example").emit("click");
      await waitUntil(() => named("gemini-example").getAttribute("aria-pressed") === "true", 5000, "the model");
      server[DRAFT] = {json.dumps(PAYLOAD)};
      button(block(), "Use the configured model").emit("click");
      await waitUntil(() => named("qwen3:8b").getAttribute("aria-pressed") === "true", 5000, "the configured one");
      console.log(JSON.stringify({{ first, shut, marked, bodies: bodies.map(([path, body]) => body), writes: calls.slice(from).filter((call) => !call.startsWith("GET")) }}));
      render(null, root);
    """)
    assert out["first"] == [["Claude", False], ["Codex", False], ["qwen3:8b", True], ["gemini-example", False], ["gpt-example", False]]
    assert out["shut"] is True and out["marked"]["on"] == 1
    assert "Codex" in out["marked"]["text"] and "Nothing was sent" in out["marked"]["text"]
    assert out["bodies"] == [{"app": "codex_cli"}, {"app": None}, {"model": REMOTE, "app": None}, {"model": None, "app": None}]
    assert out["writes"] == [f"PUT {ROUTE}"] * 4                         # no activation, no permission and no launch


@needs_node
def test_without_an_active_app_the_section_says_where_to_turn_one_on():
    out = run_node(PAGE + BLOCK + f"""
      server[DRAFT] = {json.dumps(PAYLOAD)};
      open("simple");
      await waitUntil(() => block() && rows().length === 3, 5000, "the block");
      await waitUntil(() => words(block()).includes("No app is active yet"), 5000, "the line");
      console.log(JSON.stringify(words(block())));
      render(null, root);
    """)
    assert "it will show here" in out and "Codex" not in out             # an app that is off has its own box: it is no row here


@needs_node
@pytest.mark.parametrize("language,title,draft,mark,places,only_advanced", [
    ("en", "Who prepares the drafts", "A draft is a written proposal that you review before anything is created.",
     "sends nothing, gives no permission and turns nothing on", ["a new office", "a new project", "a new stage", "export or import an office"],
     ["app recipes", "Coordinator"]),
    ("es", "Quién prepara los borradores", "Un borrador es una propuesta escrita que revisas antes de que se cree nada.",
     "no envía nada, no da permiso y no activa nada", ["una oficina nueva", "un proyecto nuevo", "una etapa nueva", "exportar o importar una oficina"],
     ["recetas de apps", "Coordinador"]),
])
def test_the_texts_say_what_a_draft_is_and_name_only_where_it_is_used(language, title, draft, mark, places, only_advanced):
    out = run_node(PAGE + BLOCK + ACTIVE + f"""
      server[DRAFT] = {json.dumps({**PAYLOAD, "app": "codex_cli"})};
      const seen = {{}};
      for (const mode of ["simple", "advanced"]) {{
        open(mode, {json.dumps(language)});
        await waitUntil(() => block() && rows().length === 5, 5000, "the block");
        await settle();
        seen[mode] = words(block());
        render(null, root);
      }}
      console.log(JSON.stringify(seen));
    """)
    for mode, text in out.items():
        assert title in text and draft in text and mark in text, (mode, text)
        assert all(place in text for place in places), (mode, text)
        assert [word in text for word in only_advanced] == [mode == "advanced"] * 2, (mode, text)
        own = text.replace("No API key is configured.", "")               # the reason of a row is a text from before
        assert mode == "advanced" or not re.search(r"\b(CLI|ACP|MCP|API|JSON|prompt|workflow)\b", own), text
        if language == "es":
            assert not re.search(r"\bdrafts?\b", text, re.I), text


@needs_node
def test_every_control_of_the_section_has_its_help_in_both_languages():
    out = run_node(PAGE + BLOCK + ACTIVE + f"""
      server[DRAFT] = {json.dumps({**PAYLOAD, "app": "codex_cli"})};
      const {{ default: texts }} = await import({json.dumps((APPS / 'i18n.js').as_uri())});
      const {{ HELP }} = await import({json.dumps((APPS / 'help.js').as_uri())});
      open("simple");
      await waitUntil(() => block() && rows().length === 5, 5000, "the block");
      const controls = allElements(block()).filter((node) => node.localName === "summary" || hasClass(node, "btn") || hasClass(node, "apps-draft-choice"));
      const topics = ["apps.draft_model", "apps.draft_model_clear", "apps.draft_app_clear", "apps.draft_off"];
      console.log(JSON.stringify({{ controls: controls.length, helped: controls.filter((node) => node.getAttribute("aria-describedby")).length,
        topics: topics.map((topic) => [HELP[topic], texts.es["help." + topic]]) }}));
      render(null, root);
    """)
    assert out["controls"] == out["helped"] == 7                         # five rows, the fold and «Do not mark any app»
    for english, spanish in out["topics"]:
        assert english and spanish and len(english["more"]) == len(spanish["more"])
        assert english["title"] != spanish["title"] and english["hint"] != spanish["hint"]
        assert not re.search(r"\bdrafts?\b", json.dumps(spanish, ensure_ascii=False), re.I)


def test_the_apps_that_can_be_marked_are_the_ones_of_the_chooser():
    assert set(gui_settings.DRAFT_APPS) == set(CONNECTED_APPS)
    picker = (JS / "model-picker-model.js").read_text(encoding="utf-8")
    ids = re.search(r"export const EXECUTOR_IDS = (\[[^\]]+\]);", picker).group(1)
    assert set(json.loads(ids)) == set(gui_settings.DRAFT_APPS)


# --- the chooser of offices and projects ---------------------------------------------------------------------------------------

def option(identifier, ready=True, **more):
    kind = "app" if identifier.endswith("_cli") else "local" if identifier == "ollama" else "cloud"
    return {"id": identifier, "kind": kind, "selectable": ready, "enabled": ready, "available": ready,
            "status": "available" if ready else "blocked", "models": [], "efforts": [], **more}


CHOOSER = f"""
  Object.defineProperty(globalThis, "navigator", {{ value: {{ language: "en-US" }}, configurable: true }});
  const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
  const w = await import({json.dumps((JS / 'who-prepares-model.js').as_uri())});
  const o = await import({json.dumps((STATIC_DIR / 'extensions' / 'offices' / 'create-model.js').as_uri())});
  setLanguage("en");
  const DRAFT = {json.dumps({**PAYLOAD, "app": None})};
  const pick = {json.dumps({"ollama": option("ollama"), "claude": option("claude_cli"), "codex": option("codex_cli"),
                            "codexLimit": option("codex_cli", False, enabled=True, limited=True, reason="limit_reached"),
                            "codexOff": option("codex_cli", False, reason="disabled", missing_step="enable"),
                            "codexGone": option("codex_cli", False, reason="not_installed"),
                            "copilot": option("copilot_cli", models=["gpt-b"])})};
""" + r"""
  // The two users of the chooser: «Create an office» keeps it in its own state, projects and stages in one of their own.
  const users = { office: () => o.createOfficeDraft({ now: () => 5 }), project: () => w.createWhoPrepares() };
  const read = (options, app, change = {}) => async (path) => {
    if (path === w.DRAFT_MODEL_PATH) { if (app === undefined) throw new Error("down"); return { ...DRAFT, app, ...change }; }
    return { options };
  };
  const both = async (run) => Object.fromEntries(await Promise.all(Object.entries(users).map(async ([name, make]) => [name, await run(make())])));
"""


def chooser(body):
    return run_node(CHOOSER + body)


@needs_node
def test_the_marked_app_comes_chosen_in_offices_and_projects_and_nothing_is_sent():
    out = chooser(r"""
      const all = [pick.ollama, pick.claude, pick.codex, pick.copilot];
      const start = (app, change) => both(async (made) => { await made.loadOptions(read(all, app, change)); const now = w.chosen(made.state);
        return [made.state.choice, now && now.id, w.whoView(made.state).hint]; });
      console.log(JSON.stringify({ app: await start("codex_cli"), model: await start(null), before: await start(null, { app: undefined }), named: await start("copilot_cli") }));
    """)
    for user in ("office", "project"):
        assert out["app"][user] == ["codex_cli", "codex_cli", ""]
        assert out["model"][user] == out["before"][user] == ["model", "model", ""]     # without a mark, as before
        assert out["named"][user][:2] == ["copilot_cli", None] and "Copilot" in out["named"][user][2]


@needs_node
@pytest.mark.parametrize("case", ["codexLimit", "codexOff", "codexGone"])
def test_a_marked_app_that_cannot_be_used_is_said_and_nobody_takes_its_place(case):
    out = chooser(f"""
      const seen = await both(async (made) => {{
        await made.loadOptions(read([pick.ollama, pick.claude, pick[{json.dumps(case)}]], "codex_cli"));
        const view = w.whoView(made.state), row = view.rows.find((item) => item.on);
        const before = [made.state.choice, w.chosen(made.state), row.usable, Boolean(row.note), view.hint];
        made.choose("claude_cli");
        return {{ before, note: row.note, after: w.chosen(made.state).id }};
      }});
      console.log(JSON.stringify(seen));
    """)
    for user in ("office", "project"):
        choice, sent, usable, noted, hint = out[user]["before"]
        assert (choice, sent, usable, noted) == ("codex_cli", None, False, True)
        assert hint.startswith("Codex: " + out[user]["note"].rstrip(".")) and hint.endswith("Choose who prepares it to continue.")
        assert out[user]["after"] == "claude_cli"                                      # the person chooses another one


@needs_node
def test_the_chooser_reads_the_mark_again_each_time_the_screen_opens():
    out = chooser(r"""
      const all = [pick.ollama, pick.claude, pick.codex];
      const seen = await both(async (made) => {
        const steps = [], open = async (app) => { await made.loadOptions(read(all, app)); steps.push(made.state.choice); };
        await open(null);                  // nothing marked: the model
        await open("codex_cli");           // marked in «Apps and models», here or in another window
        made.choose("claude_cli");         // for this visit the person wants another one
        await open("codex_cli");           // the mark is the same: the choice of the person stays
        await open(undefined);             // the mark could not be read: nothing moves
        await open(null);                  // taken off: as before
        return steps;
      });
      const late = await both(async (made) => { await made.loadOptions(read(all, undefined)); const first = made.state.choice;
        await made.loadOptions(read(all, "codex_cli")); return [first, made.state.choice]; });
      const failed = await both(async (made) => { await made.loadOptions(async () => { throw new Error("down"); }); made.choose("model");
        await made.loadOptions(read(all, "codex_cli")); return made.state.choice; });
      console.log(JSON.stringify({ seen, late, failed }));
    """)
    for user in ("office", "project"):
        assert out["seen"][user] == ["model", "codex_cli", "claude_cli", "claude_cli", "model"]
        assert out["late"][user] == ["model", "codex_cli"]
        assert out["failed"][user] == "model"                                          # what the person pressed is not undone


@needs_node
def test_a_new_mark_does_not_move_the_choice_while_a_draft_is_being_prepared():
    out = chooser(r"""
      const all = [pick.ollama, pick.claude, pick.codex], made = users.office(), sent = [];
      await made.loadOptions(read(all, null));
      made.setText("I sell cakes");
      made.ask((path, body) => new Promise(() => sent.push(body)));
      await made.loadOptions(read(all, "codex_cli"));
      const during = made.state.choice;
      made.stopWaiting();
      await made.loadOptions(read(all, "codex_cli"));
      console.log(JSON.stringify({ sent, during, after: made.state.choice }));
    """)
    assert out["during"] == "model" and out["after"] == "codex_cli" and len(out["sent"]) == 1 and "executor_id" not in out["sent"][0]


@needs_node
def test_a_new_mark_moves_the_choice_as_the_screen_opens_and_never_later():
    out = chooser(r"""
      // Who is ready may take seconds to measure; the mark is a saved setting. Each answer arrives here when the test says.
      const all = [pick.ollama, pick.claude, pick.codex], tick = () => new Promise((resolve) => setTimeout(resolve, 0));
      const held = () => { const give = {}, wait = (name) => new Promise((resolve) => { give[name] = resolve; });
        const answers = { mark: wait("mark"), options: wait("options") };
        return { read: (path) => (path === w.DRAFT_MODEL_PATH ? answers.mark : answers.options), mark: (app) => { give.mark({ ...DRAFT, app }); return tick(); }, options: () => give.options({ options: all }) }; };
      const seen = await both(async (made) => {
        await made.loadOptions(read(all, null));
        const second = held(), opened = made.loadOptions(second.read), steps = [made.state.choice];
        await second.mark("codex_cli"); steps.push(made.state.choice);                        // before anybody is measured
        made.choose("claude_cli"); second.options(); await opened; steps.push(made.state.choice);
        const third = held(), again = made.loadOptions(third.read);
        made.choose("model"); await third.mark("copilot_cli"); third.options(); await again;  // pressed before the mark was read
        steps.push(made.state.choice);
        return steps;
      });
      // With several apps ready and nobody chosen, a mark that is put later is there at once too.
      const nobody = await both(async (made) => {
        await made.loadOptions(read([pick.claude, pick.codex], null, { model: "gone" }));
        const next = held(), opened = made.loadOptions(next.read), steps = [made.state.choice];
        await next.mark("codex_cli"); steps.push(made.state.choice);
        next.options(); await opened; steps.push(made.state.choice);
        return steps;
      });
      // An answer that comes meanwhile keeps its question and who it was asked to.
      const made = users.office(), slow = held(); let answer;
      await made.loadOptions(read(all, null));
      made.setText("I sell cakes");
      const asked = made.ask(() => new Promise((resolve) => { answer = resolve; })), opened = made.loadOptions(slow.read);
      await slow.mark("codex_cli");
      answer({ schema: "x", draft: null, reason: "cloud_confirmation_required", model: "gemini-example", provider: "gemini" });
      await asked; const before = [made.state.choice, Boolean(made.state.pending)];
      slow.options(); await opened;
      console.log(JSON.stringify({ seen, nobody, before, after: [made.state.choice, Boolean(made.state.pending)] }));
    """)
    for user in ("office", "project"):
        assert out["seen"][user] == ["model", "codex_cli", "claude_cli", "model"], user
        assert out["nobody"][user] == ["", "codex_cli", "codex_cli"], user
    assert out["before"] == out["after"] == ["model", True]

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI2-T06: composer preview stays read-only; executor launches use a separate approval route."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from edge_gate import EDGE, needs_edge
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices, quota_groups
from test_orq_t71b import world  # noqa: F401 - the shared world of the fixtures below
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t68 import live  # noqa: F401
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import run_folder_scene
from tests.test_orq_t73b import chat as review_chat


def make_client(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings)
    token = ensure_token(settings.gui_token_file)
    client = TestClient(create_app(services=services), base_url="http://localhost")
    return services, client, {"Authorization": f"Bearer {token}"}


def test_executor_options_are_only_user_enabled_and_have_explicit_capabilities(tmp_path):
    services, client, auth = make_client(tmp_path)
    try:
        response = client.get("/gui/api/composer/executors", headers=auth)
        assert response.status_code == 200
        assert response.json() == {"executors": []}
    finally:
        client.close()
        services.runs.close()


def test_workflow_routing_preview_reports_persisted_selection_without_creating_a_run(tmp_path):
    services, client, auth = make_client(tmp_path)
    try:
        before = client.get("/gui/api/runs?limit=50", headers=auth).json()
        response = client.post("/gui/api/runs/preview", headers=auth, json={"workflow_id": "social_post", "inputs": {}, "execution_mode": "auto"})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == "social_post"
        assert isinstance(body["routing"], dict)
        assert body["routing"]["steps"]
        assert all({"step_id", "step_kind", "profile_id", "mode", "level", "model", "effort", "status",
                    "model_options", "effort_options", "budget_scope"} <= set(step)
                   for step in body["routing"]["steps"])
        assert all(isinstance(step["model_options"], list) and isinstance(step["effort_options"], list)
                   for step in body["routing"]["steps"])
        assert client.get("/gui/api/runs?limit=50", headers=auth).json() == before
    finally:
        client.close()
        services.runs.close()


def test_executor_launch_route_rejects_a_request_without_explicit_confirmation(tmp_path):
    services, client, auth = make_client(tmp_path)
    try:
        before = services.tasks.list_groups()
        response = client.post("/gui/api/executors/launch", headers=auth,
                               json={"task": "Do one task", "executor_id": "codex_cli"})
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "confirmation_required"
        assert services.tasks.list_groups() == before
    finally:
        client.close()
        services.runs.close()



class FakeExecutorAdapter:
    adapter_id = "fake"
    version = "test"

    def describe(self, config):
        from multiagent.routing.executor_capabilities import descriptor_from_declaration
        return descriptor_from_declaration("fake_exec", config)

    def build_command(self, request): return []
    def build_resume_command(self, request, session_id): return []
    def render_prompt(self, request): return ""
    def parse_output(self, stdout): return None, None, None
    def classify_failure(self, exit_code, stderr): return None
    def open_target(self, session_id): return None
    def launch(self, request): raise AssertionError("preview must not launch")
    def resume(self, request, session_id): raise AssertionError("preview must not resume")


def test_composer_lists_only_enabled_fake_executors_with_declared_choices(tmp_path):
    from multiagent.executors.registry import ExecutorRegistry
    from multiagent.services import ExecutorServices

    def evidence(values):
        return {"status": "supported", "source": "test fixture", "provenance": "test",
                "scope": "fake_exec", "observed_at": "2026-10-13", "values": values}

    services, client, auth = make_client(tmp_path)
    try:
        config = {"version": 1, "executors": {"fake_exec": {
            "surface": "fake", "adapter_id": "fake", "enabled": True,
            "model_support": evidence(["model-test"]),
            "effort_support": evidence(["low", "medium"]),
        }}}
        services.executors = ExecutorServices(services, registry=ExecutorRegistry(config, [FakeExecutorAdapter()]))
        response = client.get("/gui/api/composer/executors", headers=auth)
        assert response.status_code == 200
        executor = response.json()["executors"][0]
        assert executor["executor_id"] == "fake_exec"
        assert executor["available"] is True
        assert executor["models"] == ["model-test"]
        assert executor["efforts"] == ["low", "medium"]
    finally:
        client.close()
        services.runs.close()


# --- USO-T20: the menus get the quota of each model from the server ----------------------------------------------------

AGY = "antigravity_cli"
GEMINI, OTHERS, LATER = "Gemini Models", "Claude and GPT models", "2030-01-05T07:00:00Z"
AGY_MODELS = ["gemini-3-flash", "gemini-4-argon-high", "gpt-oss-120b"]


class KnownConnections:
    """The connections as they were last measured. Measuring them again for a menu is not allowed."""

    def __init__(self, **row):
        self.row = {"id": AGY, "kind": "executor", "enabled": True, "available": True, "reason": None, "measured": True, **row}

    def snapshot(self):
        return {"connections": [self.row, {"id": "claude_cli", "kind": "executor", "measured": False}]}

    fresh_snapshot = snapshot

    def list(self):
        raise AssertionError("a menu must not measure the apps")


class AgyOnly:
    """The executor service as the composer reads it: Antigravity is on and has these models."""

    def __init__(self, **status):
        self._status = {"executor_id": AGY, "enabled": True, "available": not status, "pause_reason": None, "paused_until": None,
                        "paused_open_ended": False, **status}

    def status(self, task_id=None):
        return {"executors": [self._status]}

    def _composer_options(self):
        return {"executors": [{"executor_id": AGY, "surface": AGY, "available": self._status["available"], "models": list(AGY_MODELS),
                               "efforts": []}]}


def quota(*windows):
    return {"status": "ok", "observed_at": None, "launch_floor_remaining_percent": 15.0, "pause_floor_remaining_percent": 10.0,
            "windows": [{"window": name, "group": group, "used_percent": used, "resets_at": LATER} for name, group, used in windows]}


def both_menus(tmp_path, connections, executors):
    """What the menu of the apps of a chat and the one of an office get for Antigravity."""
    services, client, auth = make_client(tmp_path)
    try:
        services.connections = connections
        services.executors = executors
        with TestClient(create_app(services=services), base_url="http://localhost") as again:
            chat = again.get("/gui/api/composer/executors", headers=auth)
            office = again.get("/gui/api/composer/options", headers=auth)
        assert chat.status_code == office.status_code == 200, (chat.text, office.text)
        return (next(row for row in chat.json()["executors"] if row["executor_id"] == AGY),
                next(row for row in office.json()["options"] if row["id"] == AGY))
    finally:
        client.close()
        services.runs.close()


def test_both_menus_say_what_each_model_has_left(tmp_path):
    row = {"quota": quota(("weekly", GEMINI, 7), ("weekly", OTHERS, 100), ("model_weekly", "Gemini 4 Argon", 95))}
    chat, office = both_menus(tmp_path, KnownConnections(**row), AgyOnly())
    assert chat["available"] is True and office["selectable"] is True
    assert chat["model_quota"] == office["model_quota"]
    found = chat["model_quota"]
    assert {name: entry["state"] for name, entry in found.items()} == {
        "": "spent", "gemini-3-flash": "ok", "gemini-4-argon-high": "least", "gpt-oss-120b": "spent"}
    assert found["gpt-oss-120b"] == {"state": "spent", "remaining_percent": 0, "resets_at": LATER,
                                     "windows": [{"window": "weekly", "group": OTHERS}]}
    assert found["gemini-4-argon-high"]["remaining_percent"] == 5
    assert "pause" not in chat and office["pause"] is None
    assert "models" not in office["quota"] and len(office["quota"]["windows"]) == 3       # the reading itself does not change


def test_an_app_with_one_quota_or_none_measured_says_nothing_of_its_models(tmp_path):
    for number, known in enumerate((None, quota(("weekly", None, 92)))):
        chat, office = both_menus(tmp_path / str(number), KnownConnections(quota=known), AgyOnly())
        assert "model_quota" not in chat and office["model_quota"] == {}
        assert chat["available"] is True


def test_a_saved_pause_reaches_both_menus_even_if_the_row_was_measured_before(tmp_path):
    fresh = {"quota": quota(("weekly", GEMINI, 7), ("weekly", OTHERS, 100))}
    for number, (until, open_ended) in enumerate(((LATER, False), (None, True))):
        chat, office = both_menus(tmp_path / str(number), KnownConnections(**fresh), AgyOnly(
            pause_reason="plan_limit", paused_until=until, paused_open_ended=open_ended))
        assert chat["available"] is False and office["selectable"] is False
        assert chat["pause"] == office["pause"] == {"until": until}
        assert office["reason"] == "quota_paused" and office["paused_until"] == until


# --- USO-T20 (screens): the menu and the chat read what the server said ------------------------------------------------

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run_node(body: str, **values) -> dict:
    """Runs a script with the pure models `m` (New session), `p` (the menu) and `i` (the language), and these values."""
    head = "".join(f"const {name} = await import({json.dumps((STATIC_DIR / 'js' / file).as_uri())});\n" for name, file in (
        ("m", "new-session-model.js"), ("p", "model-picker-model.js"), ("i", "i18n.js")))
    head += "".join(f"const {name} = {json.dumps(value)};\n" for name, value in values.items())
    done = subprocess.run([shutil.which("node"), "--input-type=module", "-"], input=head + body, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def measured(windows, models, app=AGY, **more):
    """A connection row of ``app`` and its row of the chat's menu, as the two routes give them."""
    row = {"id": app, "kind": "executor", "enabled": True, "available": True, "reason": None, "quota": quota(*windows), **more}
    if app != AGY:
        row["quota"] = {key: value for key, value in row["quota"].items() if not key.endswith("_percent")}
    found = quota_groups.models_quota(row, models)
    return {"connections": [row]}, {"executors": [{"executor_id": app, "available": True, "models": models, "efforts": [],
                                                    **({"model_quota": found} if found else {})}]}


PANEL = """
  const joined = m.withAppQuota(CONNECTIONS, OPTIONS), row = joined.connections[0], option = OPTIONS.executors[0];
  const item = p.pickerGroups(joined, OPTIONS).apps[0];
  const panel = (model) => m.executorPanel({ executorId: item.id, models: item.models, variants: item.modelVariants, modelQuota: item.modelQuota, available: true,
    selected: { executorId: item.id, model, effort: "" } });
"""


@needs_node
def test_the_menu_draws_the_models_without_quota_apart_and_never_changes_the_choice():
    connections, options = measured([("weekly", GEMINI, 7), ("weekly", OTHERS, 100), ("model_weekly", "Gemini 4 Argon", 95)], AGY_MODELS)
    out = run_node(PANEL + """
      const said = {};
      for (const lang of ["en", "es"]) {
        i.setLanguage(lang);
        const ctx = (model) => ({ executorId: item.id, models: item.models, variants: item.modelVariants, modelQuota: item.modelQuota, available: true, selected: { executorId: item.id, model, effort: "" } });
        said[lang] = { selectable: item.selectable, models: panel("gemini-3-flash").models.map((entry) => [entry.value, entry.spent || ""]),
          spent: p.spentChoiceText(panel("gpt-oss-120b")), free: p.spentChoiceText(panel("gemini-3-flash")), kept: m.settleChoice(ctx("gpt-oss-120b")).model,
          press: [m.pickExecutorChoice(ctx("gemini-3-flash"), "model", "gpt-oss-120b"), m.pickExecutorChoice(ctx("gpt-oss-120b"), "model", "gemini-3-flash")?.model] };
      }
      console.log(JSON.stringify(said));
    """, CONNECTIONS=connections, OPTIONS=options)
    for lang, text, rest in (("en", "no usage left · resets 5 Jan, 07:00", "Choose one with usage left: gemini-3-flash, gemini-4-argon."),
                             ("es", "sin cuota · reinicia el 5 ene, 07:00", "Elige uno con cuota: gemini-3-flash, gemini-4-argon.")):
        found = out[lang]
        assert found["selectable"] is True, lang
        assert [name for name, spent in found["models"] if spent] == ["gpt-oss-120b"], lang
        state = dict(map(tuple, found["models"]))["gpt-oss-120b"]
        assert state.replace("Jan 5", "5 Jan") == text, lang
        assert found["spent"] == f"gpt-oss-120b: {state}. {rest}" and found["free"] == "", lang
        assert found["kept"] == "gpt-oss-120b" and found["press"] == [None, "gemini-3-flash"], lang   # a model is never changed by itself


@needs_node
def test_the_warning_and_the_acceptance_are_of_the_chosen_model():
    connections, options = measured([("weekly", GEMINI, 7), ("weekly", OTHERS, 92), ("model_weekly", "Gemini 4 Argon", 95)], AGY_MODELS)
    out = run_node(PANEL + """
      i.setLanguage("es");
      const of = (model) => { const mine = m.rowForModel(row, model), facts = { folder: null, connection: mine, choice: item };
        return { reasons: m.launchConfirmReasons(facts), lines: m.launchConfirmLines(m.launchConfirmReasons(facts), { connection: mine, app: "Antigravity" }), low: Boolean(mine.warning),
          warning: m.quotaWarningText(mine.warning), short: m.executorQuotaShort(mine).used, available: mine.available }; };
      console.log(JSON.stringify(Object.fromEntries(["gemini-3-flash", "gemini-4-argon-high", "gemini-4-argon", "gpt-oss-120b", ""].map((model) => [model, of(model)]))));
    """, CONNECTIONS=connections, OPTIONS=options)
    assert out["gemini-3-flash"] == {"reasons": [], "lines": [], "low": False, "warning": None, "short": 7, "available": True}
    assert out["gemini-4-argon-high"] == out["gemini-4-argon"]                    # the level in the id is not another quota
    for model, used in (("gemini-4-argon-high", 95), ("gpt-oss-120b", 92), ("", 95)):
        assert out[model]["reasons"] == ["quota_near", "app_warning"] and out[model]["low"] is True and out[model]["short"] == used, model
        assert out[model]["warning"] == f"{used} % usado (queda {100 - used} %); bajo el piso del 15 %", model


@needs_node
def test_an_app_of_the_menu_with_three_groups_nobody_knows_needs_no_change_in_the_pages():
    windows = [("weekly", "Alpha models", 100), ("weekly", "Beta and Delta models", 30), ("five_hour", "Gamma", 100), ("monthly", None, 1)]
    connections, options = measured(windows, ["alpha-1", "beta-2", "delta-mini", "gamma-pro"], app="codex_cli")
    out = run_node(PANEL + """
      i.setLanguage("en");
      const marks = (model) => m.quotaWindowLines(row, [model]).map((line) => line.endsWith("used by the chosen model"));
      const mine = (model) => { const found = m.rowForModel(row, model); return [found.available, m.connectionPaused(found), m.launchConfirmReasons({ connection: found })]; };
      console.log(JSON.stringify({ app: [item.selectable, item.limited], models: panel("beta-2").models.map((entry) => [entry.value, Boolean(entry.spent)]), marks: marks("beta-2"),
        unknown: marks("other"), beta: mine("beta-2"), alpha: mine("alpha-1"), text: p.spentChoiceText(panel("alpha-1")) }));
    """, CONNECTIONS=connections, OPTIONS=options)
    assert out["app"] == [True, False]
    assert dict(map(tuple, out["models"])) == {"alpha-1": True, "beta-2": False, "delta-mini": False, "gamma-pro": True}
    assert out["marks"] == [False, True, False, True] and out["unknown"] == [False] * 4
    assert out["beta"] == [True, False, []] and out["alpha"][:2] == [False, True]
    assert out["text"].endswith("Choose one with usage left: beta-2, delta-mini.")


@needs_node
def test_the_model_an_app_starts_with_is_never_said_to_be_spent_for_sure():
    """Claude's own model has no name here: one week that ended may not be its own, so the page says «may»."""
    row = {"id": "claude_cli", "enabled": True, "available": True, "quota": {"windows": [
        {"window": "model_weekly", "group": "Opus", "used_percent": None, "resets_at": LATER, "state": "limit_reached"}]}}
    models = ["opus", "sonnet"]
    option = {"executor_id": "claude_cli", "available": True, "own_model": True, "models": models, "model_quota": quota_groups.models_quota(row, models)}
    out = run_node("""
      const said = {};
      for (const lang of ["en", "es"]) {
        i.setLanguage(lang);
        const panel = m.executorPanel({ executorId: "claude_cli", models: OPTION.models, modelQuota: OPTION.model_quota, available: true, ownDefault: true,
          selected: { executorId: "claude_cli", model: "", effort: "" } });
        said[lang] = [p.spentChoiceText(panel), panel.models.map((entry) => Boolean(entry.spent))];
      }
      console.log(JSON.stringify(said));
    """, OPTION=option)
    assert out["en"][1] == [True, True, False]                                       # its own, Opus and Sonnet
    assert out["en"][0].startswith("App's default: may have no usage left · resets ") and out["en"][0].endswith("Choose one with usage left: Sonnet.")
    assert out["es"][0].startswith("Modelo de la app: puede estar sin cuota · ") and out["es"][0].endswith("Elige uno con cuota: Sonnet.")


@needs_node
def test_a_saved_pause_is_called_a_pause_in_the_menu_and_says_until_when():
    connections, options = measured([("weekly", GEMINI, 7), ("weekly", OTHERS, 100)], AGY_MODELS)
    out = run_node("""
      const at = (until, row = {}) => { const options = { executors: [{ ...OPTIONS.executors[0], available: false, pause: { until } }] };
        const rows = { connections: [{ ...CONNECTIONS.connections[0], ...row }] };
        const joined = m.withAppQuota(rows, options), [found] = joined.connections;
        const chat = p.pickerGroups(joined, options).apps[0], office = p.pickerGroups(null, { options: [{ ...rows.connections[0], id: "antigravity_cli", kind: "app", selectable: false, available: false,
          reason: "quota_paused", pause: { until }, models: OPTIONS.executors[0].models }] }).apps[0];
        return { chat: [chat.reason, chat.selectable, chat.limited], office: [office.reason, office.selectable, office.limited], row: [found.available, m.connectionPaused(found), p.connectionReason(found)],
          notice: m.buildLimitNotice({ code: "limit_reached", target: "antigravity_cli", resets_at: until }, joined).text }; };
      const said = {};
      for (const lang of ["en", "es"]) { i.setLanguage(lang); said[lang] = [at("2030-01-05T07:00:00Z"), at(null)]; }
      said.other = m.buildLimitNotice({ code: "limit_reached", target: "codex_cli", resets_at: null }, { connections: [{ id: "codex_cli", available: false }] }).text;
      console.log(JSON.stringify(said));
    """, CONNECTIONS=connections, OPTIONS=options)
    texts = {"en": ("Paused by a usage limit · until ", "Paused by a usage limit · no end time available"),
             "es": ("En pausa por un límite de uso · hasta el ", "En pausa por un límite de uso · sin hora de fin conocida")}
    for lang, (timed, open_ended) in texts.items():
        for found, starts in zip(out[lang], (timed, open_ended)):
            reason = found["chat"][0]
            assert reason.startswith(starts) and found["chat"] == found["office"] == [reason, False, True], lang
            assert found["row"] == [False, True, reason] and found["notice"] == reason, lang
            assert "Gemini" not in reason, lang
        assert "07:00" in out[lang][0]["chat"][0] and "5" in out[lang][0]["chat"][0], lang        # the day too: it may not be today
    assert out["other"] == "Límite alcanzado · sin hora conocida"


# --- USO-T20 (the chat): what the person sees and what is sent --------------------------------------------------------

CHAT = """
  const spentLine = (root) => byClass(root, "ns-model-spent")?.textContent ?? null;
  const row = (root, id) => allElements(root).find((node) => node.getAttribute?.("data-executor") === id);
  const models = (root) => allElements(root).filter((node) => node.localName === "input" && node.getAttribute("data-kind") === "model");
  const model = (root, value) => models(root).find((node) => node.getAttribute("data-value") === value);
  const openApps = async (root, id) => {
    click(byId(root, "ns-executor-trigger"));
    await waitUntil(() => Boolean(row(root, id)), 5000, "the menu of apps");
    if (row(root, id).getAttribute("aria-expanded") === "false") click(row(root, id));
  };
  const bodies = () => launches().map((call) => ({ model: call.body.model, accepted: call.body.accept_quota_warning === true }));
"""


def new_chat(steps: str, connections, options) -> dict:
    return run_folder_scene(EXECUTOR + CHAT + f"""
      api.connections = {json.dumps(connections["connections"])};
      api.executors = {json.dumps(options["executors"])};
    """ + steps)


@needs_node
def test_a_chat_that_starts_with_a_spent_model_sends_nothing_and_says_which_ones_have_quota():
    connections, options = measured([("weekly", GEMINI, 7), ("weekly", OTHERS, 100)], ["gpt-oss-120b", "gemini-3-flash"])
    out = new_chat(r"""
      const root = await mount("es");
      await waitUntil(() => Boolean(spentLine(root)), 5000, "the line of the model");
      type(root, "Escribe un resumen");
      await pause(60);
      enter(root);
      submit(root);
      await pause(120);
      const first = { said: spentLine(root), role: byClass(root, "ns-model-spent").getAttribute("role"), off: byClass(root, "ns-send").disabled,
        box: box(root).value, posts: launches().length, pill: byId(root, "ns-executor-trigger").textContent, limit: Boolean(byClass(root, "ns-limit-actions")) };
      await openApps(root, "antigravity_cli");
      await waitUntil(() => models(root).length > 0, 5000, "the models");
      const menu = models(root).map((node) => [node.getAttribute("data-value"), node.disabled === true, node.parentNode.textContent]);
      click(model(root, "gpt-oss-120b"));
      await pause(60);
      const kept = byId(root, "ns-executor-trigger").textContent;
      click(model(root, "gemini-3-flash"));
      await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow is ready");
      const then = { said: spentLine(root), pill: byId(root, "ns-executor-trigger").textContent };
      enter(root);
      await waitUntil(() => launches().length > 0, 5000, "the launch");
      console.log(JSON.stringify({ first, menu, kept, then, bodies: bodies() }));
      render(null, root);
    """, connections, options)
    first = out["first"]
    assert first["said"].startswith("gpt-oss-120b: sin cuota · ") and first["said"].endswith("Elige uno con cuota: gemini-3-flash.")
    assert first["role"] == "status" and first["off"] is True and first["box"] == "Escribe un resumen" and first["posts"] == 0
    assert "gpt-oss-120b" in first["pill"] and first["limit"] is False      # the app works: nothing says that it reached its limit
    assert [(name, off) for name, off, _ in out["menu"]] == [("gpt-oss-120b", True), ("gemini-3-flash", False)]
    assert "sin cuota" in out["menu"][0][2] and "sin cuota" not in out["menu"][1][2]
    assert "gpt-oss-120b" in out["kept"]                                    # nothing chooses another model by itself
    assert out["then"]["said"] is None and "gemini-3-flash" in out["then"]["pill"]
    assert out["bodies"] == [{"model": "gemini-3-flash", "accepted": False}]


@needs_node
@pytest.mark.parametrize("chosen, asks", [("gemini-3-flash", True), ("gpt-oss-120b", False)])
def test_the_low_quota_is_accepted_only_for_the_model_that_has_little(chosen, asks):
    connections, options = measured([("weekly", GEMINI, 88), ("weekly", OTHERS, 20)], ["gemini-3-flash", "gpt-oss-120b"])
    out = new_chat(r"""
      const root = await mount("en");
      await openApps(root, "antigravity_cli");
      await waitUntil(() => Boolean(model(root, __CHOSEN__)), 5000, "the models");
      click(model(root, __CHOSEN__));
      await ready(root, "Write a summary");
      const short = row(root, "antigravity_cli") ? byClass(row(root, "antigravity_cli"), "ns-app-quota")?.textContent : null;
      enter(root);
      await waitUntil(() => Boolean(card(root)) || launches().length > 0, 5000, "the card or the launch");
      const asked = card(root) ? { reasons: reasons(root), notice: allByClass(card(root), "ns-picker-notice").map((node) => node.textContent) } : null;
      if (card(root)) click(buttonNamed(root, "Approve and launch"));
      await waitUntil(() => launches().length > 0, 5000, "the launch");
      console.log(JSON.stringify({ short, asked, bodies: bodies() }));
      render(null, root);
    """.replace("__CHOSEN__", json.dumps(chosen)), connections, options)
    assert out["bodies"] == [{"model": chosen, "accepted": asks}]
    if asks:
        assert out["asked"]["reasons"] == ["Antigravity brings a quota warning."]
        assert out["asked"]["notice"][0].startswith("88 % used (12 % left)")
    else:
        assert out["asked"] is None


@needs_node
def test_the_menu_of_the_chat_calls_a_saved_pause_a_pause_and_says_until_when():
    connections, options = measured([("weekly", GEMINI, 7), ("weekly", OTHERS, 100)], AGY_MODELS)
    options["executors"][0].update(available=False, pause={"until": LATER})
    codex = {"id": "codex_cli", "kind": "executor", "enabled": True, "available": True}
    connections["connections"].insert(0, codex)
    options["executors"].insert(0, {"executor_id": "codex_cli", "available": True, "models": ["gpt-test"], "efforts": []})
    out = new_chat(r"""
      const root = await mount("es");
      await openApps(root, "antigravity_cli");
      await pause(60);
      const agy = row(root, "antigravity_cli");
      console.log(JSON.stringify({ off: agy.getAttribute("aria-disabled"), reason: byClass(agy, "ns-picker-reason").textContent, pill: byId(root, "ns-executor-trigger").textContent }));
      render(null, root);
    """, connections, options)
    assert out["off"] == "true" and "gpt-test" in out["pill"]
    assert out["reason"].startswith("En pausa por un límite de uso · hasta el 5 ene")


NOVA = [("weekly", "Gpt models", 100), ("weekly", "Nova models", 10)]


@needs_node
def test_a_finished_chat_whose_model_has_no_quota_keeps_the_message_and_still_takes_a_decision():
    connections, options = measured(NOVA, ["gpt-test", "nova-1"], app="codex_cli")
    out = review_chat(CHAT + r"""
      api.connections = __ROWS__;
      api.executors = __APPS__;
      const root = await open({ lang: "es", mode: "simple" });
      await waitGhost(root, "Sí, lo acepto");
      await waitUntil(() => Boolean(spentLine(root)), 5000, "the line of the model");
      await say(root, "arregla el pie");
      await pause(150);
      const kept = { said: spentLine(root), box: box(root).value, posts: launches().length, card: Boolean(card(root)) };
      await say(root, "sí");
      await waitUntil(() => byClass(root, "ns-accept-offer")?.textContent.includes("Dado por bueno"), 5000, "the accepted line");
      console.log(JSON.stringify({ kept, posts: launches().length }));
      render(null, root);
    """.replace("__ROWS__", json.dumps(connections["connections"])).replace("__APPS__", json.dumps(options["executors"])))
    kept = out["kept"]
    assert kept["said"].startswith("gpt-test: sin cuota · ") and kept["said"].endswith("Elige uno con cuota: nova-1.")
    assert kept["box"] == "arregla el pie" and kept["posts"] == 0 and kept["card"] is False
    assert out["posts"] == 0


@needs_node
def test_a_reviewer_without_quota_is_never_asked_and_the_person_chooses_another_model():
    connections, options = measured(NOVA, ["gpt-6-luna", "nova-1"], app="copilot_cli")
    out = review_chat(CHAT + r"""
      api.connections = [codexRow, ...__ROWS__];
      api.executors = [...options("codex_cli"), ...__APPS__];
      const root = await open({ lang: "es", mode: "advanced" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(confirmButton(root)), 5000, "the line to confirm");
      await pause(150);
      enter(root);
      click(confirmButton(root));
      await pause(150);
      const typed = { off: confirmButton(root).disabled, text: plan(root).textContent, posts: askPosts().length };
      click(buttonNamed(plan(root), "Cancelar"));
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(launchButton(root)) && Boolean(radio(root, "review-model", "nova-1")), 5000, "the panel");
      await pause(150);
      const shown = { off: launchButton(root).disabled, text: panel(root).textContent,
        models: ["gpt-6-luna", "nova-1"].map((name) => radio(root, "review-model", name).disabled === true) };
      click(radio(root, "review-model", "nova-1"));
      await waitUntil(() => !launchButton(root).disabled, 5000, "the panel, ready");
      click(launchButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      console.log(JSON.stringify({ typed, shown, posts: askPosts().map((call) => call.body.model) }));
      render(null, root);
    """.replace("__ROWS__", json.dumps(connections["connections"])).replace("__APPS__", json.dumps(options["executors"])))
    for seen in (out["typed"], out["shown"]):
        assert seen["off"] is True, seen
        assert "gpt-6-luna: sin cuota · " in seen["text"] and "Elige uno con cuota: nova-1." in seen["text"], seen
    assert out["typed"]["posts"] == 0 and out["shown"]["models"] == [True, False]
    assert out["posts"] == ["nova-1"]


# --- USO-T20 (the real page): the menu of apps, in Edge, with the server and Antigravity as a simulated program ---

def _two_groups(gemini, others):
    def read():
        now = datetime.now(timezone.utc)
        windows = [{"window": name, "group": group, "used_percent": used, "resets_at": (now + timedelta(days=1)).isoformat()}
                   for group, used in (("Gemini Models", gemini), ("Claude and GPT models", others)) for name in ("weekly", "five_hour")]
        return {"generated_at": now.isoformat(), "apps": [{"app": "antigravity", "status": "ok", "windows": windows,
                                                            "source": {"kind": "test", "observed_at": now.isoformat()}}]}
    return read


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required for this check")
@needs_edge
@pytest.mark.parametrize("width, height", [(390, 844), (1280, 800)])
def test_on_the_real_page_the_person_starts_with_gemini_when_claude_and_gpt_ran_out(agy, live, tmp_path, width, height):  # noqa: F811
    server = live()
    agy.services.usage.plans = _two_groups(7, 100)
    menu = r"""(() => {
      const rows = [...document.querySelectorAll(".ns-executor-panel label.ns-executor-choice")].map((label) => {
        const input = label.querySelector("input"), box = label.getBoundingClientRect();
        return { model: input.getAttribute("data-value"), off: input.disabled, why: label.querySelector(".ns-model-off")?.innerText || "",
          high: box.height, right: Math.max(...[label, ...label.children].map((node) => node.getBoundingClientRect().right)) - innerWidth }; });
      const app = document.querySelector('[data-executor="antigravity_cli"]');
      return { rows, app: app.innerText, disabled: app.getAttribute("aria-disabled"), overflow: document.documentElement.scrollWidth - innerWidth };
    })()"""
    chosen = r"""(() => {
      const send = document.querySelector(".ns-send"), box = send.getBoundingClientRect();
      return { pill: document.querySelector("#ns-executor-trigger").getAttribute("title"), send: !send.disabled, size: [box.width, box.height],
        spent: document.querySelector(".ns-model-spent")?.innerText || "", overflow: document.documentElement.scrollWidth - innerWidth };
    })()"""
    body = f"""
      const until = async (expression, label) => {{
        for (let tries = 0; tries < 400; tries += 1) {{
          if (await evaluate(`Boolean(${{expression}})`)) return;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }}
        throw new Error("Timed out waiting for " + label + ": " + await evaluate("document.body.innerText"));
      }};
      const app = `document.querySelector('[data-executor="antigravity_cli"]:not([aria-disabled])')`;
      const gemini = `[...document.querySelectorAll('.ns-executor-panel input[data-kind="model"]')].find((node) => node.getAttribute("data-value").startsWith("gemini-4-argon") && !node.disabled)`;
      await resize({width}, {height});
      await send("Page.addScriptToEvaluateOnNewDocument", {{ source: `try {{ localStorage.setItem("multiagent.gui.language", "es"); }} catch (_) {{}}` }});
      await send("Page.navigate", {{ url: {json.dumps(f"http://127.0.0.1:{server.port}/gui/#token={agy.token}&approval={server.code}")} }});
      await until(`document.querySelector("#ns-executor-trigger") && document.querySelector("#ns-composer-input")`, "the page");
      await evaluate(`document.querySelector("#ns-composer-input").focus()`);
      await send("Input.insertText", {{ text: "arregla el pie" }});
      await evaluate(`document.querySelector("#ns-executor-trigger").click()`);
      await until(app, "Antigravity, that can be chosen");
      await evaluate(app + ".click()");
      await until(`document.querySelector(".ns-executor-panel .ns-model-off")`, "the models without quota");
      cases.push(await evaluate({json.dumps(menu)}));
      await evaluate(gemini + ".click()");
      await until(`document.querySelector("#ns-executor-trigger").getAttribute("title").includes("Antigravity")`, "the choice");
      await evaluate(`document.querySelector("#ns-executor-trigger").getAttribute("aria-expanded") === "true" && document.querySelector("#ns-executor-trigger").click()`);
      await until(`!document.querySelector(".ns-send").disabled`, "the send button");
      cases.push(await evaluate({json.dumps(chosen)}));
    """
    done = subprocess.run([shutil.which("node"), "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
                           str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
                          capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    shown, after = json.loads(done.stdout)
    named = {row["model"]: row for row in shown["rows"] if row["model"]}
    assert {name for name, row in named.items() if row["off"]} == {name for name in named if not name.startswith("gemini")}
    assert any(name.startswith("claude") for name in named) and any(name.startswith("gemini") for name in named)
    for row in shown["rows"]:
        assert row["off"] is ("sin cuota" in row["why"] and "reinicia" in row["why"]), row
        assert row["high"] >= 44 and row["right"] <= 0.5, row
    assert shown["disabled"] is None and shown["overflow"] <= 0, shown
    assert "Antigravity" in after["pill"] and after["send"] is True and after["spent"] == "" and after["overflow"] <= 0, after
    assert min(after["size"]) >= 44, after
    assert agy.fake_agy.runs() == []                                         # nothing was launched


def test_composer_help_scopes_commands_in_english_and_spanish():
    import re

    en_source = (STATIC_DIR / "js" / "help-text-shell.js").read_text(encoding="utf-8")
    es_source = (STATIC_DIR / "i18n" / "es" / "shell.js").read_text(encoding="utf-8")
    en_help = json.loads(re.search(r'^  "chat\.composer": (\{.*?^  \}),$', en_source, re.S | re.M)[1])
    es_help = json.loads(re.search(r'^  "help\.chat\.composer": (\{.*?^  \}),$', es_source, re.S | re.M)[1])
    en_text = " ".join([en_help["title"], en_help["hint"], *en_help["more"]]).lower()
    es_text = " ".join([es_help["title"], es_help["hint"], *es_help["more"]]).lower()

    assert "only /clear" in en_text and "every chat" in en_text
    assert "/workflow" in en_text and "/continuar" in en_text and "/ayuda" in en_text
    assert "guided chat" in en_text and "chat with one app" in en_text and "one model" in en_text

    assert "solo /clear" in es_text and "todos los chats" in es_text
    assert "/workflow" in es_text and "/continuar" in es_text and "/ayuda" in es_text
    assert "chat guiado" in es_text and "chat con una app" in es_text and "un modelo" in es_text

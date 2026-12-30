# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T38: with an executor, «↑» (or Enter) is the approval and the box is left clean.

Before sending, «Where» shows what the send approves (app · model · effort · quota · folder and its permission). The send
posts the same body, token and ``confirmed: true`` that «Approve and launch» posts. The confirmation card shows only when the
task can edit the folder, a quota window is nearly used up (90 % or more, or at its limit) or the app brings a quota warning
(agy's floor); the card says why. The sent text moves to the person's bubble; a refused launch gives it back to the box."""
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
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
TASK = "Fix the page title"


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the pure rule ---------------------------------------------------------------------------------------------------

@needs_node
def test_the_card_shows_only_for_a_folder_it_can_edit_a_nearly_used_quota_or_an_app_warning_and_an_app_notice_alone_does_not():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const conn = (windows, extra = {}) => ({ id: "codex_cli", enabled: true, available: true, quota: { windows }, ...extra });
      const read = { id: "fld-1", name: "site-web", path: "D:\\site-web", permission: "read", available: true };
      const write = { ...read, permission: "write" };
      const reasons = (facts) => m.launchConfirmReasons(facts);
      const cases = {
        plain: reasons({ folder: read, connection: conn([{ window: "weekly", used_percent: 50 }]) }),
        empty: reasons({}),
        nothing: reasons(undefined),
        noFolder: reasons({ folder: null, connection: conn([{ window: "weekly", used_percent: 50 }]) }),
        write: reasons({ folder: write, connection: conn([{ window: "weekly", used_percent: 50 }]) }),
        unreachable: reasons({ folder: { ...write, available: false } }),
        at92: reasons({ folder: read, connection: conn([{ window: "weekly", used_percent: 92 }]) }),
        at89: reasons({ folder: read, connection: conn([{ window: "weekly", used_percent: 89 }]) }),
        at90: reasons({ connection: conn([{ window: "five_hour", used_percent: 90 }]) }),
        worstOfTwo: reasons({ connection: conn([{ window: "five_hour", used_percent: 10 }, { window: "weekly", used_percent: 95 }]) }),
        limitState: reasons({ connection: conn([{ window: "weekly", used_percent: 40, state: "limit_reached" }]) }),
        noPercent: reasons({ connection: conn([{ window: "weekly" }]) }),
        noQuota: reasons({ connection: { id: "codex_cli", quota: null } }),
        floor: reasons({ connection: { id: "antigravity_cli", warning: { reason: "quota_below_launch_floor", remaining_percent: 12 } } }),
        choiceWarning: reasons({ choice: { warning: "88 % used (12 % left); below the 15% floor" } }),
        notice: reasons({ choice: { agyNotice: "Each launch requires approval." } }),
        all: reasons({ folder: write, connection: conn([{ window: "weekly", used_percent: 99 }], { warning: { remaining_percent: 1 } }),
          choice: { warning: "w", agyNotice: "n" } }),
        noticeAlone: reasons({ folder: read, connection: conn([{ window: "weekly", used_percent: 50 }]), choice: { agyNotice: "n" } }),
      };
      const needs = {
        plain: m.needsLaunchConfirm({ folder: read, connection: conn([{ window: "weekly", used_percent: 50 }]) }),
        write: m.needsLaunchConfirm({ folder: write }),
        at92: m.needsLaunchConfirm({ connection: conn([{ window: "weekly", used_percent: 92 }]) }),
        at89: m.needsLaunchConfirm({ connection: conn([{ window: "weekly", used_percent: 89 }]) }),
        notice: m.needsLaunchConfirm({ choice: { agyNotice: "n" } }),
      };
      const all = ["folder_write", "quota_near", "app_warning", "app_notice"];   // the last one is unknown now
      const facts = { folder: write, connection: conn([{ window: "weekly", used_percent: 92 }]), app: "Codex" };
      setLanguage("en");
      const en = m.launchConfirmLines(all, facts);
      const enPlain = m.launchConfirmLines(["quota_near"], { connection: conn([{ window: "weekly", state: "limit_reached" }]), app: "Codex" });
      setLanguage("es");
      const es = m.launchConfirmLines(all, facts);
      console.log(JSON.stringify({ cases, needs, en, enPlain, es, unknown: m.launchConfirmLines(["other"], facts) }));
    """)
    cases = out["cases"]
    for key in ("plain", "empty", "nothing", "noFolder", "unreachable", "at89", "noPercent", "noQuota"):
        assert cases[key] == [], key
    assert cases["write"] == ["folder_write"]
    for key in ("at92", "at90", "worstOfTwo", "limitState"):
        assert cases[key] == ["quota_near"], key
    assert cases["floor"] == cases["choiceWarning"] == ["app_warning"]
    assert cases["notice"] == cases["noticeAlone"] == []                 # agy's fixed notice is information, not a reason
    assert cases["all"] == ["folder_write", "quota_near", "app_warning"]
    assert out["needs"] == {"plain": False, "write": True, "at92": True, "at89": False, "notice": False}
    assert out["en"] == ["The task can edit files in site-web.", "The quota is nearly used up: 92 % used (8 % left).",
                         "Codex brings a quota warning."]
    assert out["enPlain"] == ["The quota is nearly used up."]          # no percentage: no invented figure
    assert out["es"] == ["La tarea puede editar archivos en site-web.", "La cuota está casi agotada: 92 % usado (queda 8 %).",
                         "Codex trae un aviso de cuota."]
    assert out["unknown"] == []


# --- the screen in a fake DOM ----------------------------------------------------------------------------------------

EXECUTOR = r"""
  const { t } = await import(__I18N__);
  const running = { task: { state: "running", status: "running", sessions: [], attempts: [] } };
  api.routes["GET /gui/api/executors/launch/task-1"] = () => reply(running);
  const started = () => reply({ task_id: "task-1", launch: { outcome: "started" }, status: running });
  api.routes["POST /gui/api/executors/launch"] = started;
  const launches = () => calls.filter((call) => call.method === "POST" && call.path === "/gui/api/executors/launch");
  const box = (root) => byId(root, "ns-composer-input");
  const card = (root) => byClass(root, "ns-confirm");
  const bubble = (root) => byClass(root, "ns-user")?.textContent ?? null;
  const reasons = (root) => card(root) ? allElements(card(root)).filter((node) => node.localName === "li").map((node) => node.textContent) : [];
  const whereLine = (root) => byClass(root, "ns-where-line");
  const whereFacts = (root) => ({ text: whereLine(root)?.textContent ?? null, title: whereLine(root)?.getAttribute("title") ?? null,
    label: byClass(root, "ns-where").getAttribute("aria-label") });
  const submit = (root) => byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
  const enter = (root) => box(root).emit("keydown", { key: "Enter" });
  const openExecutor = async (root, id, model, effort = null) => {
    if (byId(root, "ns-mode-select")) {   // advanced keeps the mode select and «Use an executor»
      await chooseMode(root, "single");
      await waitUntil(() => Boolean(byClass(root, "ns-plus")), 5000, "single session box");
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(buttonNamed(root, t("new_session.use_executor"))), 5000, "executor entry");
      click(buttonNamed(root, t("new_session.use_executor")));
    }
    await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor session");   // UX-T07: simple opens on the app
    const row = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === id);
    const choice = (kind, value) => allElements(root).find((node) => node.localName === "input"
      && node.getAttribute("data-kind") === kind && node.getAttribute("data-value") === value);
    await waitUntil(() => row() && row().getAttribute("aria-disabled") !== "true", 5000, id + " can be chosen");
    click(row());
    await waitUntil(() => Boolean(choice("model", model)), 5000, id + "'s models");
    click(choice("model", model));
    if (effort !== null) {
      await waitUntil(() => Boolean(choice("effort", effort)), 5000, "the efforts");
      click(choice("effort", effort));
    }
    await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes(model)
      && byId(root, "ns-executor-popover").hidden, 5000, "model chosen");
  };
  const ready = async (root, text) => {
    type(root, text);
    await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow is ready");
  };
  const codex = (used) => ({ id: "codex_cli", enabled: true, available: true,
    ...(used === null ? {} : { quota: { windows: [{ window: "weekly", used_percent: used }] } }) });
  const codexOptions = (efforts = []) => [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts }];
"""


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + steps)


@needs_node
@pytest.mark.parametrize("how", ["enter", "arrow"])
def test_a_read_only_folder_and_a_quota_at_half_launch_on_send_with_one_post_and_no_card(how):
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      api.folders = [folder("fld-1", "site-web")];
      await chooseRow(root, 1, "site-web");
      await ready(root, "Fix the page title");
      const before = { where: whereFacts(root), send: byClass(root, "ns-send").getAttribute("aria-label"), card: Boolean(card(root)) };
      let cards = 0;
      if (__HOW__ === "enter") enter(root); else submit(root);
      await waitUntil(() => { if (card(root)) cards += 1; return Boolean(byClass(root, "ns-executor-tracking")); }, 5000, "tracking");
      await pause(60);
      const after = { posts: launches().length, cards, box: box(root).value, bubble: bubble(root),
        body: launches()[0].body, headers: Boolean(calls.find((call) => call.path === "/gui/api/executors/launch")) };
      console.log(JSON.stringify({ before, after, you: t("new_session.you_prefix") }));
      render(null, root);
    """.replace("__HOW__", json.dumps(how)))
    before, after = out["before"], out["after"]
    summary = "Codex · gpt-test · 50 % used (50 % left) · Folder: site-web (Read only)"
    assert before["where"] == {"text": "Where: " + summary, "title": summary, "label": "Where: " + summary}
    assert before["send"] == "Send and launch" and before["card"] is False
    assert after["posts"] == 1 and after["cards"] == 0
    body = dict(after["body"])
    assert re.fullmatch(r"[0-9a-f]{32}", body.pop("launch_ref"))         # GUI5-T39a: the launch's name, nothing else new
    assert body == {"task": TASK, "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                    "confirmed": True, "folder_id": "fld-1"}
    assert after["box"] == ""                                              # criterion 5: the box is clean
    assert after["bubble"] == out["you"] + TASK                            # and the bubble shows what was sent


@needs_node
def test_a_folder_it_can_edit_shows_the_card_with_its_reason_and_posts_nothing_until_its_button():
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      api.folders = [folder("fld-1", "site-web", { permission: "write" })];
      await chooseRow(root, 1, "site-web");
      await ready(root, "Fix the page title");
      const where = whereFacts(root).text;
      submit(root);
      await waitUntil(() => Boolean(card(root)), 5000, "the confirmation");
      await pause(60);
      const shown = { reasons: reasons(root), posts: launches().length, box: box(root).value, bubble: bubble(root),
        typing: box(root).disabled };
      click(buttonNamed(card(root), "Edit"));
      await waitUntil(() => !card(root), 5000, "back to the box");
      const edited = { box: box(root).value, bubble: bubble(root), posts: launches().length };
      await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow again");
      enter(root);
      await waitUntil(() => Boolean(card(root)), 5000, "the confirmation again");
      click(buttonNamed(card(root), "Approve and launch"));
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "tracking");
      const launched = { posts: launches().length, body: launches()[0].body, box: box(root).value, bubble: bubble(root),
        card: Boolean(card(root)) };
      console.log(JSON.stringify({ where, shown, edited, launched, you: t("new_session.you_prefix") }));
      render(null, root);
    """)
    assert out["where"] == "Where: Codex · gpt-test · 50 % used (50 % left) · Folder: site-web (Can edit)"
    shown = out["shown"]
    assert shown["reasons"] == ["The task can edit files in site-web."]
    assert shown["posts"] == 0 and shown["box"] == "" and shown["bubble"] == out["you"] + TASK and shown["typing"] is True
    assert out["edited"] == {"box": TASK, "bubble": None, "posts": 0}       # «Edit» gives the text back to the box
    launched = out["launched"]
    assert launched["posts"] == 1 and launched["card"] is False
    body = dict(launched["body"])
    assert re.fullmatch(r"[0-9a-f]{32}", body.pop("launch_ref"))         # GUI5-T39a: the launch's name, nothing else new
    assert body == {"task": TASK, "executor_id": "codex_cli", "model": "gpt-test", "effort": None,
                    "confirmed": True, "folder_id": "fld-1"}
    assert launched["box"] == "" and launched["bubble"] == out["you"] + TASK


@needs_node
@pytest.mark.parametrize("used,asks", [(92, True), (89, False)])
def test_a_window_at_92_percent_asks_and_one_at_89_does_not(used, asks):
    out = scene(r"""
      api.connections = [codex(__USED__)];
      api.executors = codexOptions();
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      const where = whereFacts(root).text;
      submit(root);
      await waitUntil(() => Boolean(card(root)) || launches().length > 0, 5000, "a card or a launch");
      await pause(60);
      console.log(JSON.stringify({ where, card: Boolean(card(root)), reasons: reasons(root), posts: launches().length }));
      render(null, root);
    """.replace("__USED__", str(used)))
    left = 100 - used
    assert out["where"] == f"Where: Codex · gpt-test · {used} % used ({left} % left) · Folder: none (a new one for this task)"
    if asks:
        assert out["card"] is True and out["posts"] == 0
        assert out["reasons"] == [f"The quota is nearly used up: {used} % used ({left} % left)."]
    else:
        assert out["card"] is False and out["posts"] == 1 and out["reasons"] == []


@needs_node
def test_antigravity_with_its_floor_warning_asks_and_accepts_it_only_with_the_cards_button():
    floor = True
    out = scene(r"""
      api.connections = [{ id: "antigravity_cli", enabled: true, available: true,
        ...(__FLOOR__ ? { warning: { reason: "quota_below_launch_floor", remaining_percent: 12 } } : {}) }];
      api.executors = [{ executor_id: "antigravity_cli", available: true, models: ["gemini-test"], efforts: [] }];
      const root = await mount("en");
      await openExecutor(root, "antigravity_cli", "gemini-test");
      await ready(root, "Summarize the report");
      submit(root);
      await waitUntil(() => Boolean(card(root)), 5000, "the confirmation");
      await pause(60);
      const shown = { reasons: reasons(root), posts: launches().length };
      click(buttonNamed(card(root), "Approve and launch"));
      await waitUntil(() => launches().length === 1, 5000, "launch");
      console.log(JSON.stringify({ shown, body: launches()[0].body }));
      render(null, root);
    """.replace("__FLOOR__", json.dumps(floor)))
    assert out["shown"] == {"reasons": ["Antigravity brings a quota warning."], "posts": 0}
    body = out["body"]
    assert body["confirmed"] is True and body["executor_id"] == "antigravity_cli" and body["model"] == "gemini-test"
    assert body.get("accept_quota_warning") is True


@needs_node
def test_antigravity_with_only_its_fixed_notice_launches_on_send_without_a_card():
    # The static notice is information, not a risk: a read-only folder and a quota at 50 % make one POST and show no card.
    out = scene(r"""
      api.connections = [{ id: "antigravity_cli", enabled: true, available: true, quota: { windows: [{ window: "weekly", used_percent: 50 }] } }];
      api.executors = [{ executor_id: "antigravity_cli", available: true, models: ["gemini-test"], efforts: [] }];
      const root = await mount("en");
      await openExecutor(root, "antigravity_cli", "gemini-test");
      api.folders = [folder("fld-1", "site-web")];
      await chooseRow(root, 1, "site-web");
      await ready(root, "Summarize the report");
      let cards = 0;
      submit(root);
      await waitUntil(() => { if (card(root)) cards += 1; return Boolean(byClass(root, "ns-executor-tracking")); }, 5000, "tracking");
      await pause(60);
      console.log(JSON.stringify({ cards, posts: launches().length, body: launches()[0].body }));
      render(null, root);
    """)
    assert out["cards"] == 0 and out["posts"] == 1
    body = out["body"]
    assert body["confirmed"] is True and body["executor_id"] == "antigravity_cli"
    assert body.get("accept_quota_warning") is None


@needs_node
@pytest.mark.parametrize("status,reason", [(409, "executor_busy"), (422, "model_required"), (429, "limit_reached")])
def test_a_refused_launch_gives_the_whole_text_back_to_the_box_with_todays_error(status, reason):
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["POST /gui/api/executors/launch"] = () => refuse(__STATUS__, __REASON__);
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      const text = "  Fix the page title\nand keep the logo  ";
      await ready(root, text);
      submit(root);
      await waitUntil(() => allElements(root).some((node) => node.getAttribute?.("role") === "alert"
        && hasClass(node, "message")), 5000, "the error");
      await pause(60);
      console.log(JSON.stringify({ text, box: box(root).value, typing: box(root).disabled, bubble: bubble(root),
        tracking: Boolean(byClass(root, "ns-executor-tracking")), card: Boolean(card(root)), posts: launches().length,
        sent: launches()[0].body.task, send: byClass(root, "ns-send").disabled }));
      render(null, root);
    """.replace("__STATUS__", str(status)).replace("__REASON__", json.dumps(reason)))
    assert out["box"] == out["text"]                                       # criterion 6: the full text, as typed
    assert out["sent"] == out["text"].strip()                              # the body is today's (trimmed) task
    assert out["typing"] is False and out["send"] is False and out["bubble"] is None
    assert out["tracking"] is False and out["card"] is False and out["posts"] == 1


@needs_node
def test_two_clicks_or_a_repeated_enter_make_one_post_while_the_first_one_runs():
    out = scene(r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      let release = null;
      api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { release = () => resolve(started()); });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      submit(root);                       // the second click lands before the screen is drawn again
      enter(root);
      await pause(60);
      submit(root);
      enter(root);
      await pause(60);
      const during = { posts: launches().length, send: byClass(root, "ns-send").disabled, typing: box(root).disabled,
        box: box(root).value, bubble: bubble(root), card: Boolean(card(root)),
        status: byClass(root, "ns-track-state")?.textContent === t("new_session.track_working") };   // GUI5-T39a
      release();
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "tracking");
      submit(root);
      await pause(60);
      console.log(JSON.stringify({ during, after: launches().length, you: t("new_session.you_prefix") }));
      render(null, root);
    """)
    assert out["during"] == {"posts": 1, "send": True, "typing": True, "box": "", "bubble": out["you"] + TASK,
                             "card": False, "status": True}
    assert out["after"] == 1


@needs_node
def test_where_names_the_app_model_effort_quota_and_folder_in_english_and_spanish_and_never_an_invented_figure():
    out = scene(r"""
      const result = {};
      for (const lang of ["en", "es"]) {
        api.connections = [{ id: "codex_cli", enabled: true, available: true,
          quota: { windows: [{ window: "five_hour", used_percent: 72 }, { window: "weekly", used_percent: 30 }] } }];
        api.executors = codexOptions(["low", "high"]);
        api.folders = [folder("fld-1", "site-web", { permission: "write" })];
        const root = await mount(lang);
        await openExecutor(root, "codex_cli", "gpt-test", "high");
        await chooseRow(root, 1, "site-web");
        result[lang] = whereFacts(root);
        render(null, root);
      }
      api.connections = [codex(null)];
      api.executors = codexOptions([]);                    // UX-T33: only a model with no levels has none
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      result.noData = whereFacts(root);
      render(null, root);
      console.log(JSON.stringify(result));
    """)
    en = "Codex · gpt-test · High · 72 % used (28 % left) · Folder: site-web (Can edit)"
    es = "Codex · gpt-test · Alto · 72 % usado (queda 28 %) · Carpeta: site-web (Puede editar)"
    assert out["en"] == {"text": "Where: " + en, "title": en, "label": "Where: " + en}
    assert out["es"] == {"text": "Dónde: " + es, "title": es, "label": "Dónde: " + es}
    no_data = "Codex · gpt-test · Folder: none (a new one for this task)"
    assert out["noData"] == {"text": "Where: " + no_data, "title": no_data, "label": "Where: " + no_data}
    assert "%" not in out["noData"]["text"]


# --- static rules ----------------------------------------------------------------------------------------------------

def _keys(lang: str) -> dict[str, str]:
    source = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', source, flags=re.M))


def test_the_new_texts_exist_in_english_and_spanish_and_the_markup_has_no_inner_html_or_style():
    en, es = _keys("en"), _keys("es")
    assert set(en) == set(es)
    assert en["new_session.send_and_launch"] == "Send and launch" and es["new_session.send_and_launch"] == "Enviar y lanzar"
    for key in ("new_session.where_folder_none", "new_session.confirm_reasons", "new_session.confirm_reason_write",
                "new_session.confirm_reason_quota", "new_session.confirm_reason_quota_plain",
                "new_session.confirm_reason_warning"):
        assert key in en and key in es, key
    assert "new_session.confirm_reason_notice" not in en and "new_session.confirm_reason_notice" not in es
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    executor = source[source.index("function SingleExecutorSession("):source.index("export function NewSession(")]
    where = source[source.index("function SingleWhere("):source.index("// SES-T03:")]
    for part in (executor, where):
        for bad in ("innerHTML", "dangerouslySetInnerHTML", "style="):
            assert bad not in part, bad
    assert 'label=${t("new_session.send_and_launch")} topic="chat.executor_launch"' in executor
    assert "review_and_launch" not in executor
    # The single session with a model keeps its review card and its label («Sesión única con modelo» stays as it is).
    single = source[source.index("export function SingleSession("):source.index("// SES-T04:")]
    assert 'label=${t("new_session.review_and_launch")} topic="chat.single_task"' in single
    assert 't("new_session.launch_ready")' in single


HELP_EN = JS / "help-text-shell.js"
HELP_ES = I18N / "es" / "shell.js"


def _help_more(path, key: str) -> list[str]:
    text = path.read_text(encoding="utf-8")
    block = re.search(r'"' + re.escape(key) + r'": \{\s*"title": "[^"]*",\s*"hint": "[^"]*",\s*"more": \[(.*?)\]', text, re.S)
    assert block, key
    return re.findall(r'"((?:[^"\\]|\\.)*)"', block[1])


def test_the_executor_help_says_that_sending_launches_and_when_it_asks_in_english_and_spanish():
    en = _help_more(HELP_EN, "chat.executor_launch")
    es = _help_more(HELP_ES, "help.chat.executor_launch")
    assert len(en) == len(es) == 4
    joined_en, joined_es = " ".join(en), " ".join(es)
    for false_now in ("do not start anything", "Only “Approve and launch”"):
        assert false_now not in joined_en, false_now
    for false_now in ("no inician nada", "Solo «Aprobar y lanzar»"):
        assert false_now not in joined_es, false_now
    assert en[0].startswith("Sending launches with what “Where” shows")
    assert es[0].startswith("Enviar lanza con lo que ves en «Dónde»")
    assert "You choose the effort once" in en[1] and "El esfuerzo se elige una vez" in es[1]      # UX-T33; USO-T19 says first what it is
    assert "edit the folder" in en[2] and "nearly used up" in en[2]
    assert "editar la carpeta" in es[2] and "casi agotada" in es[2]


# --- real geometry in Edge (MAF_EDGE=1) ------------------------------------------------------------------------------

SERIALIZE = r"""
  const VOID = new Set(["input", "br", "img", "meta", "hr"]);
  const escText = (value) => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const escAttr = (value) => escText(value).replace(/"/g, "&quot;");
  const toHtml = (node) => {
    if (node.nodeType === 3) return escText(node.data);
    if (node.nodeType !== 1) return "";
    const attrs = new Map(node._attributes);
    if (node.id) attrs.set("id", node.id);
    if (node.type) attrs.set("type", node.type);
    if (node.hidden) attrs.set("hidden", "");
    if (node.disabled) attrs.set("disabled", "");
    const open = "<" + node.localName + [...attrs].map(([name, value]) => " " + name + '="' + escAttr(value) + '"').join("") + ">";
    if (VOID.has(node.localName)) return open;
    const inner = node.localName === "textarea" ? escText(node.value || "") : node.childNodes.map(toHtml).join("");
    return open + inner + "</" + node.localName + ">";
  };
"""

WHERE_MEASURE = r"""(() => {
  const where = document.querySelector(".ns-where");
  const line = where.querySelector(".ns-where-line");
  const style = getComputedStyle(line);
  const box = line.getBoundingClientRect();
  return {
    inside: box.left >= -0.5 && box.right <= innerWidth + 0.5,
    oneLine: box.height <= parseFloat(style.lineHeight || "0") * 1.5 || box.height <= 24,
    cut: line.scrollWidth > line.clientWidth + 0.5,
    ellipsis: style.textOverflow === "ellipsis" && style.whiteSpace === "nowrap",
    pageScroll: document.documentElement.scrollWidth - innerWidth,
    label: where.getAttribute("aria-label"), title: line.getAttribute("title"),
  };
})()"""


@needs_node
@needs_edge
def test_where_stays_one_line_at_390_px_and_is_cut_with_an_ellipsis_keeping_the_whole_label_in_edge(tmp_path):
    markup = scene(SERIALIZE + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true,
        quota: { windows: [{ window: "five_hour", used_percent: 72 }, { window: "weekly", used_percent: 30 }] } }];
      api.executors = codexOptions(["low", "high"]);
      api.folders = [folder("fld-1", "quarterly-reports-and-shared-drafts", { permission: "write" })];
      const root = await mount("es");
      await openExecutor(root, "codex_cli", "gpt-test", "high");
      await chooseRow(root, 1, "quarterly-reports-and-shared-drafts");
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
      render(null, root);
    """)["html"]
    page = tmp_path / "page.json"
    page.write_text(json.dumps({"html": markup}), encoding="utf-8")
    styles = tmp_path / "app-and-panels.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n"
                      + (STATIC_DIR / "panels.css").read_text(encoding="utf-8"), encoding="utf-8")
    body = f"""
      const page = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8"));
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        await load(`<main class="content">${{page.html}}</main>`, ".ns-where-line");
        cases.push({{ width, ...(await evaluate({json.dumps(WHERE_MEASURE)})) }});
      }}
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(styles), str(STATIC_DIR / "new-session.css"),
         str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    phone, desktop = json.loads(result.stdout)
    summary = "Codex · gpt-test · Alto · 72 % usado (queda 28 %) · Carpeta: quarterly-reports-and-shared-drafts (Puede editar)"
    for case in (phone, desktop):
        assert case["inside"] and case["oneLine"] and case["ellipsis"], case
        assert case["pageScroll"] <= 0, case
        assert case["label"] == "Dónde: " + summary and case["title"] == summary, case
    assert phone["cut"] is True, phone                     # at 390 px the line is cut with «…»; the label keeps it all

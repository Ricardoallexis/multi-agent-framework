# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T73a: the route and the screens of the agy quota warning inside a confirmed review chain.

``POST /gui/api/executors/launch/{author}/chain/continue`` accepts, with the person's one-use click (SEC-T09), the warning
that stopped one step; a click asked for another stop continues nothing. «Settings» has the two options (ask in the chat,
the default; or accept agy's warnings when the chain is confirmed), the confirmation of a chain says what the second one
covers, and a chain stopped by the warning shows «Accept the warning and go on» and «Stop». The apps, the network and the
clock are fakes: no real CLI is started and no quota is spent."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from edge_gate import EDGE, needs_edge
from launch_click_helpers import CLICK_KIND, approve_click, click_request
from multiagent.gui import STATIC_DIR
from multiagent.services.review_chain import _STATE
from test_gui_executor_launch import GUI_LAUNCH
from test_orq_t71b import make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain, chain_to_warning  # noqa: F401
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import SCENE as REVIEW_CHAT, run_model, texts
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import FOLDER_SCENE
from tests.test_ux_t02 import ALL_VIEWS, CUSTOMIZE, _browser, run_node

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"


def continue_path(author: str) -> str:
    return f"{GUI_LAUNCH}/{author}/chain/continue"


def clicks(world) -> list[dict]:
    """Every launch click the server asked for, pending or decided (they are hidden from «Pending»)."""
    return [item for item in world.services.user_approvals._all().values() if item["kind"] == CLICK_KIND]


# --------------------------------------------------------------------------- the route

def test_continue_needs_the_token_the_confirmation_and_the_persons_click(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", LAUNCH_FLOOR)
    path, launched, asked = continue_path(author), len(script.calls), len(clicks(world))
    assert world.client.post(path, json={"confirmed": True}).status_code == 401
    for body in ({}, {"confirmed": False}):
        response = world.client.post(path, json=body, headers=world.auth)
        assert response.status_code == 409 and response.json()["detail"]["code"] == "confirmation_required", response.text
    for body in ({"confirmed": "yes"}, {"confirmed": True, "extra": 1}, {"confirmed": True, "approval_id": "short"}):
        assert world.client.post(path, json=body, headers=world.auth).status_code == 422, body
    assert len(clicks(world)) == asked                       # no refusal above asked for a click
    response = world.client.post(path, json={"confirmed": True}, headers=world.auth)
    details = click_request(response)
    assert details is not None and details["approval_id"] and details["sha256"], response.text
    assert len(clicks(world)) == asked + 1
    assert len(script.calls) == launched and chain.status(author)["stop"] == "quota_warning"


def test_a_chain_that_waits_for_no_warning_is_refused_before_any_click(agy, monkeypatch):
    world = agy
    author = make_author(world)
    Script(world, monkeypatch, quota={"review": [0, 0]})
    assert ask_chain(world, author).status_code == 409            # at 0 % the first review stops with «quota» (ORQ-T73b)
    alone = make_author(world)                                     # a launch with no chain
    asked = len(clicks(world))
    response = world.client.post(continue_path(author), json={"confirmed": True}, headers=world.auth)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "chain_not_waiting"
    assert response.json()["detail"]["details"]["stop"] == "quota"
    response = world.client.post(continue_path(alone), json={"confirmed": True}, headers=world.auth)
    assert response.status_code == 404 and response.json()["detail"]["code"] == "chain_not_found"
    assert world.client.post(continue_path("gui-executor-missing"), json={"confirmed": True},
                             headers=world.auth).status_code == 404
    assert len(clicks(world)) == asked                             # nothing was asked nor spent


@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_one_click_continues_that_step_once_and_the_same_click_continues_nothing_more(agy, monkeypatch, percent):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", percent)
    warning = chain.status(author)["quota_warning"]
    path, paused = continue_path(author), warning["task_id"]
    approval = approve_click(world.services, click_request(
        world.client.post(path, json={"confirmed": True}, headers=world.auth)))
    launched = len(script.of(paused))
    response = world.client.post(path, json={"confirmed": True, "approval_id": approval}, headers=world.auth)
    assert response.status_code == 202, response.text
    answer = response.json()
    assert answer["task_id"] == author and answer["chain"]["stop"] is None and answer["chain"]["quota_warning"] is None
    assert answer["status"]["task"]["task_id"] == author
    wait_chain()
    calls = script.of(paused)[launched:]
    assert len(calls) == 1 and calls[0]["accept_quota_warning"] is True
    assert calls[0].get("quota_pause_seq") == warning["pause_seq"]
    assert (warning["pause_seq"] is None) is (percent == LAUNCH_FLOOR)
    again = world.client.post(path, json={"confirmed": True, "approval_id": approval}, headers=world.auth)
    assert again.status_code == 409, again.text
    wait_chain()
    assert len(script.of(paused)) == launched + 1                  # no second launch


@pytest.mark.parametrize("change", ["attempt_seq", "pause_seq", "round"])
def test_a_click_asked_for_another_stop_continues_nothing(agy, monkeypatch, change):
    world, chain = agy, agy.services.review_chain
    author, script = chain_to_warning(world, monkeypatch, "reviewing", PAUSE_FLOOR)
    path, status = continue_path(author), chain.status(author)
    approval = approve_click(world.services, click_request(
        world.client.post(path, json={"confirmed": True}, headers=world.auth)))
    warning, round_ = dict(status["quota_warning"]), status["round"]
    if change == "round":
        round_ += 1
    else:
        warning[change] += 1
    # The chain is at another stop now, as after another refused attempt of a later round.
    chain._write(author, _STATE, {"step": "waiting_person", "stop": "quota_warning", "detail": None,
                                  "quota_warning": warning, "round": round_})
    launched = len(script.calls)
    # SEC-T14: a stop that is not the one of the step's last attempt is refused before the click (``test_sec_t14``). Without
    # that check, the click asked for the other stop is still worth nothing.
    monkeypatch.setattr(chain, "check_continue", lambda *_args, **_kwargs: None)
    response = world.client.post(path, json={"confirmed": True, "approval_id": approval}, headers=world.auth)
    assert response.status_code == 409, response.text
    details = response.json()["detail"]["details"]
    assert details["reason"] == "user_click_required" and details["cause"] == "approval_not_valid"
    wait_chain()
    assert len(script.calls) == launched
    assert chain.status(author)["quota_warning"] == warning


# --------------------------------------------------------------------------- the words of the chain

@needs_node
def test_the_stop_line_says_the_band_that_accepting_is_for_this_step_only_and_that_zero_stops():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const warning = (band) => ({ step: "reviewing", task_id: "t-review-1", attempt_seq: 2, band,
        pause_seq: band === "pause_floor" ? 4 : null, executor_id: "antigravity_cli" });
      const line = (band) => m.chainLine({ step: "waiting_person", stop: "quota_warning", detail: null, sensitive: [], round: 1,
        rounds: 2, quota_warning: band ? warning(band) : null }, { author: "Codex", reviewer: "Antigravity (agy)" });
      const result = { reasons: m.CHAIN_STOP_REASONS };
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = { launch: line("launch_floor"), pause: line("pause_floor"), none: line(null),
          quota: m.chainLine({ step: "waiting_person", stop: "quota", round: 0, rounds: 0 }, {}).text };
      }
      console.log(JSON.stringify(result));
    """)
    assert "quota_warning" in out["reasons"]
    en, es = out["en"], out["es"]
    assert en["launch"]["phase"] == "stopped" and en["launch"]["clock"] is False
    assert "less than 15 %" in en["launch"]["text"] and "less than 10 %" in en["pause"]["text"]
    assert "menos del 15 %" in es["launch"]["text"] and "menos del 10 %" in es["pause"]["text"]
    assert "keep waiting" in en["pause"]["text"] and "siguen esperando" in es["pause"]["text"]
    assert "keep waiting" not in en["launch"]["text"]
    for lang, once, zero in ((en, "this step only", "0 %"), (es, "solo para este paso", "0 %")):
        for case in ("launch", "pause", "none"):
            text = lang[case]["text"]
            assert "Antigravity (agy)" in text and once in text and zero in text, text
            assert "_" not in text and "{" not in text, text
    assert "15 %" not in en["none"]["text"] and "10 %" not in en["none"]["text"]
    assert "Límite alcanzado" in es["quota"]                       # the stop at the limit keeps its words


def test_the_new_texts_are_in_both_languages_next_to_their_neighbours():
    en, es = texts("en"), texts("es")
    chat = ["new_session.chain_stop.quota_warning", "new_session.chain_quota_launch_floor",
            "new_session.chain_quota_pause_floor", "new_session.chain_quota_once", "new_session.chain_quota_label",
            "new_session.chain_quota_continue", "new_session.chain_quota_changed", "new_session.chain_quota_accept_on_confirm"]
    for lang, found in (("en", en), ("es", es)):
        keys = list(found)
        at = keys.index("new_session.chain_stop.quota")
        assert keys[at + 1:at + 1 + len(chat)] == chat, lang        # right after the stop at the limit, as one block
        assert keys.index("new_session.exec_new_session") > at + len(chat), lang
    for key in chat:
        assert en[key] and es[key] and en[key] != es[key], key
    assert es["new_session.chain_quota_continue"] == "Aceptar el aviso y seguir"
    assert en["new_session.chain_quota_continue"] == "Accept the warning and go on"
    for lang in ("en", "es"):
        source = (I18N / lang / "customize.js").read_text(encoding="utf-8")
        found = re.findall(r'^  "(customize\.[^"]+)":', source, re.M)
        at = found.index("customize.mode_error")
        assert found[at + 1:at + 8] == ["customize.chain_quota_warning", "customize.chain_quota_warning_legend",
                                        "customize.chain_quota_warning_ask",
                                        "customize.chain_quota_warning_accept_on_confirm",
                                        "customize.chain_quota_warning_info",
                                        "customize.chain_quota_warning_read_error",
                                        "customize.chain_quota_warning_save_error"], lang
        assert source.rstrip().endswith("};") and found[-1] != "customize.chain_quota_warning_save_error"
    order = (JS / "help-text.js").read_text(encoding="utf-8")
    assert '"customize.advanced_mode", "customize.chain_quota_warning",' in order
    shell_en = (JS / "help-text-shell.js").read_text(encoding="utf-8")
    shell_es = (I18N / "es" / "shell.js").read_text(encoding="utf-8")
    assert shell_en.index('"customize.chain_quota_warning": {') > shell_en.index('"customize.advanced_mode": {')
    assert shell_es.index('"help.customize.chain_quota_warning": {') > shell_es.index('"help.customize.advanced_mode": {')
    assert shell_es.index('"help.customize.chain_quota_warning": {') < shell_es.index('"help.shell.advanced_only": {')
    for name in ("customize.js", "new-session.js", "new-session-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name
    chat_source = (JS / "new-session.js").read_text(encoding="utf-8")
    for scope in ("chain-continue", "chain-stop"):
        assert f'helpFor("chat.executor_launch", {{ scope: "{scope}" }})' in chat_source
        assert f'<${{Help}} topic="chat.executor_launch" compact=${{true}} scope="{scope}" />' in chat_source
    customize = (JS / "customize.js").read_text(encoding="utf-8")
    assert 'helpFor("customize.chain_quota_warning")' in customize
    assert '<${Help} topic="customize.chain_quota_warning" compact=${true} />' in customize


# --------------------------------------------------------------------------- «Settings»

SETTING = r"""
  const settingCalls = [];
  let setting = __SETTING__;
  let saveFails = false;
  const answer = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    // ORQ-T73b: the second setting of the same block, read as by default and left out of the calls of this one.
    if (path === "/gui/api/settings/chain-quota-accept-scope") return answer({ mode: "one_step", source: "default" });
    settingCalls.push({ method, path, body: options.body ? JSON.parse(options.body) : null,
      token: (options.headers || {}).Authorization || (options.headers || {}).authorization || null });
    if (path !== "/gui/api/settings/chain-quota-warning") throw new Error("Unexpected fake API request: " + method + " " + path);
    if (method === "GET") return setting ? answer({ ...setting }) : answer({ detail: { code: "internal", message: "Broken" } }, 500);
    if (saveFails) return answer({ detail: { code: "invalid_input", message: "Refused", details: {} } }, 422);
    setting = { mode: JSON.parse(options.body).mode, source: "gui" };
    return answer({ ...setting });
  };
"""

SETTING_FACTS = r"""
  const block = () => all().find((node) => node.localName === "section"
    && /agy/.test(node.getAttribute("aria-label") || "")) || null;
  const radio = (value) => all().find((node) => node.localName === "input" && node.getAttribute("name") === "chain-quota-warning"
    && node.value === value);
  const setFacts = () => ({ titles: byClass("customize-title").map(text), section: text(block()),
    checked: ["ask", "accept_on_confirm"].filter((value) => radio(value)?.checked),
    labels: ["ask", "accept_on_confirm"].map((value) => text(radio(value)?.parentNode)),
    alert: text(all(block()).find((node) => node.getAttribute?.("role") === "alert") || null),
    status: text(all(block()).find((node) => node.getAttribute?.("role") === "status") || null),
    calls: settingCalls.map((call) => [call.method, call.body]) });
  const choose = (value) => radio(value).emit("change", { target: radio(value), currentTarget: radio(value) });
  await waitUntil(() => settingCalls.length > 0, 5000, "the read of the setting");
  await pause(60);
"""


def run_setting(steps: str, *, setting=None, lang: str = "en", mode: str = "simple") -> dict:
    body = (SETTING.replace("__SETTING__", json.dumps(setting))
            + CUSTOMIZE.replace("__VIEWS__", json.dumps(ALL_VIEWS)).replace("__START_MODE__", json.dumps(mode))
            + SETTING_FACTS + steps + "\n  render(null, root);\n")
    return run_node(_browser(body, mode=mode, lang=lang, permission="default", saved=None, blocked=False))


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_settings_show_the_two_options_ask_is_the_default_and_the_note_says_only_agy(mode):
    out = run_setting("console.log(JSON.stringify(setFacts()));", setting={"mode": "ask", "source": "default"}, mode=mode)
    assert "When Antigravity (agy) has little usage left" in out["titles"]     # UX-T24: in plain words, beside the notifications
    assert out["checked"] == ["ask"] and out["calls"] == [["GET", None]]
    assert out["labels"] == ["Ask me in the chat before going on (recommended)",
                             "Go on without asking: confirming the review accepts Antigravity's warnings"]
    for words in ("only for the warning of Antigravity (agy)", "15 %", "10 %", "other apps do not change",
                  "0 % always stops", "folder permissions and secrets do not change"):
        assert words in out["section"], words
    assert out["alert"] is None and out["status"] is None
    spanish = run_setting("console.log(JSON.stringify(setFacts()));", setting={"mode": "accept_on_confirm"}, lang="es",
                          mode=mode)
    assert "Cuando a Antigravity (agy) le queda poco uso" in spanish["titles"]
    assert spanish["checked"] == ["accept_on_confirm"]
    assert spanish["labels"] == ["Preguntar en el chat antes de seguir (recomendada)",
                                 "Seguir sin preguntar: al confirmar la revisión se aceptan los avisos de Antigravity"]
    assert "solo cubre el aviso de Antigravity (agy)" in spanish["section"] and "al 0 % siempre se detiene" in spanish["section"]


@needs_node
def test_choosing_an_option_saves_it_once_on_the_server_and_a_refusal_keeps_the_previous_one():
    out = run_setting(r"""
      choose("accept_on_confirm");
      await waitUntil(() => setFacts().checked[0] === "accept_on_confirm" && settingCalls.length === 2, 5000, "the save");
      const first = setFacts();
      saveFails = true;
      choose("ask");
      await waitUntil(() => Boolean(setFacts().alert), 5000, "the refusal");
      console.log(JSON.stringify({ saved: first, refused: setFacts(), token: settingCalls[1].token }));
    """, setting={"mode": "ask", "source": "default"})
    assert out["saved"]["calls"] == [["GET", None], ["PUT", {"mode": "accept_on_confirm"}]]
    assert out["token"] == "Bearer fake"
    assert out["refused"]["calls"][-1] == ["PUT", {"mode": "ask"}]
    assert out["refused"]["checked"] == ["accept_on_confirm"]       # the server still has it
    assert out["refused"]["alert"] == "The setting was not saved. Try again."


@needs_node
def test_a_setting_that_cannot_be_read_shows_the_safe_default():
    out = run_setting("console.log(JSON.stringify(setFacts()));", setting=None, lang="es")
    assert out["checked"] == [] and out["alert"] is None              # GUI5-T59: what the server keeps still applies
    assert out["status"] == "No se pudo leer este ajuste. Sigue valiendo el que ya tenías."


# --------------------------------------------------------------------------- the chat

CHAT = REVIEW_CHAT + r"""
  // ORQ-T73a: the setting of the server, agy as an app, and the route that continues a chain stopped by its warning.
  let policy = "ask";
  const agyRow = { id: "antigravity_cli", enabled: true, available: true };
  const threeApps = () => { api.connections = [codexRow, copilotRow, agyRow];
    api.executors = options("codex_cli", "copilot_cli", "antigravity_cli"); };
  const warningOf = (band, step = "reviewing") => ({ step, task_id: REVIEWER, attempt_seq: 2, band,
    pause_seq: band === "pause_floor" ? 4 : null, executor_id: "antigravity_cli" });
  const pausedReviewer = () => {
    reviewerState = "paused";
    review = { task_id: REVIEWER, state: "paused", executor_id: "antigravity_cli", verdict: null };
  };
  api.routes["GET /gui/api/settings/chain-quota-warning"] = () => policy === "broken"
    ? reply({ detail: { code: "internal", message: "Broken", details: {} } }, 500) : reply({ mode: policy, source: "gui" });
  api.routes["POST " + STATUS_PATH + "/chain/continue"] = async (body) => {
    if (!body.approval_id) return reply({ detail: { code: "invalid_state", message: "Confirm this launch in the chat",
      details: { reason: "user_click_required", cause: "executor_launch_click", approval_id: "apr-continue-0001", sha256: "same" } } }, 409);
    chain = chainOf({ step: chain.quota_warning.step, stop: null, quota_warning: null, round: chain.round, rounds: chain.rounds });
    reviewerState = "running";
    review = { task_id: REVIEWER, state: "running", executor_id: "antigravity_cli", verdict: null };
    return reply({ task_id: TASK_ID, chain, status: statusNow() }, 202);
  };
  const continuePosts = () => calls.filter((call) => call.method === "POST" && call.path === STATUS_PATH + "/chain/continue");
  const settingReads = () => calls.filter((call) => call.path === "/gui/api/settings/chain-quota-warning");
  const authorReads = () => calls.filter((call) => call.method === "GET" && call.path === STATUS_PATH).length;
  const quotaNote = (root) => byClass(root, "ns-chain-quota-note")?.textContent ?? null;
  // The 5B note comes before the button that confirms, in document order: it is read before the person acts.
  const noteBefore = (root, label) => {
    const all = allElements(root);
    const note = all.findIndex((node) => hasClass(node, "ns-chain-quota-note"));
    const button = all.findIndex((node) => node.localName === "button" && node.textContent.trim() === label);
    return note >= 0 && button >= 0 ? note < button : null;
  };
"""

WORDS = {"es": {"accept": "Aceptar el aviso y seguir", "stop": "Detener", "after": "Vuelta 1 de 2:", "stopped": "Se detuvo."},
         "en": {"accept": "Accept the warning and go on", "stop": "Stop", "after": "Round 1 of 2:", "stopped": "Stopped."}}


def chat(steps: str, lang: str = "es") -> dict:
    """As ``tests/test_gui5_t49.py::scene``, with this card's fakes; the script goes on the standard input."""
    words = WORDS[lang]
    script = (FOLDER_SCENE + EXECUTOR + CLOCK + CHAT + steps) \
        .replace("__ACCEPT__", json.dumps(words["accept"])).replace("__STOP__", json.dumps(words["stop"])) \
        .replace("__AFTER__", json.dumps(words["after"])).replace("__STOPPED__", json.dumps(words["stopped"])) \
        .replace("__LANG__", json.dumps(lang)) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True,
                            encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
@pytest.mark.parametrize("lang, band", [("es", "launch_floor"), ("en", "pause_floor")])
def test_a_chain_stopped_by_the_warning_asks_in_the_chat_and_one_click_continues_it_once(lang, band):
    out = chat(r"""
      threeApps();
      pausedReviewer();
      chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 1, rounds: 2, quota_warning: warningOf(__BAND__) });
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(chainRow(root)) && Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning and its buttons");
      await pause(200);
      const before = { text: chainRow(root).textContent, stopped: hasClass(chainRow(root), "ns-chain-stopped"),
        stop: Boolean(buttonNamed(root, __STOP__)), prompt: Boolean(byClass(root, "ns-decision-prompt")),
        decide: Boolean(byClass(root, "ns-review-decision")), hint: hint(root), line: Boolean(line(root)),
        error: Boolean(byClass(root, "ns-review-error")), writes: writesOf().length };
      const accept = buttonNamed(root, __ACCEPT__);
      click(accept);
      click(accept);
      await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
      await waitUntil(() => !buttonNamed(root, __ACCEPT__) && chainRow(root)?.textContent.startsWith(__AFTER__), 5000, "the step again");
      await pause(250);
      console.log(JSON.stringify({ before, posts: continuePosts().map((call) => call.body),
        clicks: calls.filter((call) => /^\/gui\/api\/approvals\//.test(call.path)).map((call) => call.path.split("/").pop()),
        after: chainRow(root).textContent, stop: Boolean(buttonNamed(root, __STOP__)), writes: writesOf().length }));
      render(null, root);
    """.replace("__BAND__", json.dumps(band)), lang)
    before = out["before"]
    assert before["stopped"] is True and before["stop"] is True and before["writes"] == 0
    assert before["prompt"] is False and before["decide"] is False and before["hint"] is None    # no final decision meanwhile
    assert before["line"] is False and before["error"] is False
    if lang == "es":
        assert "Antigravity (agy)" in before["text"] and "menos del 15 %" in before["text"]
        assert "solo para este paso" in before["text"]
    else:
        assert "less than 10 %" in before["text"] and "keep waiting" in before["text"]
    seen = {"task_id": "gui-executor-0123456789abcdef0123456789abcdef-review-1", "attempt_seq": 2,
            "pause_seq": 4 if band == "pause_floor" else None, "round": 1, "remaining_percent": None}      # GUI5-T71: the warning on the screen
    assert out["posts"] == [{"confirmed": True, "seen": seen}, {"confirmed": True, "approval_id": "apr-continue-0001", "seen": seen}]
    assert out["clicks"] == ["challenge", "decision"]
    assert out["writes"] == 4                                      # the two posts and the one click: nothing more
    assert out["after"].startswith(WORDS[lang]["after"])


@needs_node
def test_stop_on_a_waiting_warning_posts_the_chains_stop_once_and_continues_nothing():
    out = chat(r"""
      threeApps();
      pausedReviewer();
      chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 1, rounds: 2, quota_warning: warningOf("launch_floor") });
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(buttonNamed(root, __STOP__)), 5000, "Stop");
      const stop = buttonNamed(root, __STOP__);
      click(stop);
      click(stop);
      await waitUntil(() => stopPosts().length > 0, 5000, "the stop");
      await waitUntil(() => chainRow(root)?.textContent.startsWith(__STOPPED__), 5000, "the stopped line");
      await pause(150);
      console.log(JSON.stringify({ stops: stopPosts().map((call) => call.path.split("/").slice(-2).join("/")),
        continues: continuePosts().length, accept: Boolean(buttonNamed(root, __ACCEPT__)), text: chainRow(root).textContent }));
      render(null, root);
    """, "es")
    assert out["stops"] == ["chain/stop"] and out["continues"] == 0 and out["accept"] is False


@needs_node
@pytest.mark.parametrize("policy", ["accept_on_confirm", "ask"])   # ORQ-T73b: a read that fails blocks it (test_orq_t73b)
def test_the_confirmation_says_what_the_setting_accepts_only_when_it_is_on(policy):
    out = chat(r"""
      threeApps();
      policy = __POLICY__;
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await waitUntil(() => Boolean(plan(root)) && settingReads().length > 0, 5000, "the line to confirm");
      await pause(200);
      const typed = { note: quotaNote(root), reads: settingReads().length, before: noteBefore(root, "Confirmar") };
      click(buttonNamed(root, "Confirmar"));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(100);
      const posted = askPosts()[0].body;
      render(null, root);
      MODE = "advanced";
      chain = null;
      review = null;
      const panelRoot = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(panelRoot)), 5000, "the ask button");
      click(ask(panelRoot));
      await waitUntil(() => Boolean(byClass(panelRoot, "ns-chain-plan")) && settingReads().length > 1, 5000, "the panel");
      await pause(200);
      console.log(JSON.stringify({ typed, posted, panel: quotaNote(panelRoot),
        panelBefore: noteBefore(panelRoot, "Lanzar revisión") }));
      render(null, panelRoot);
    """.replace("__POLICY__", json.dumps(policy)))
    if policy == "accept_on_confirm":
        for note in (out["typed"]["note"], out["panel"]):
            assert note and "Antigravity (agy)" in note and "0 %" in note and "demás apps" in note, note
        assert out["typed"]["before"] is True and out["panelBefore"] is True   # read before confirming
        assert out["posted"]["accept_quota_warning"] is True
    else:                                                          # off: the safe default
        assert out["typed"]["note"] is None and out["panel"] is None
        assert "accept_quota_warning" not in out["posted"]
    assert out["posted"]["executor_id"] == "antigravity_cli" and out["posted"]["analyze"] is True


@needs_node
def test_a_first_review_refused_by_the_warning_shows_the_chain_line_and_its_buttons_not_an_error():
    out = chat(r"""
      threeApps();
      api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
        pausedReviewer();
        chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 0, rounds: body.rounds || 0,
          quota_warning: warningOf("launch_floor") });
        return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "launch_refused" },
          status: reviewerStatus(), limit: null }, 202);
      };
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      const reads = authorReads();
      click(buttonNamed(root, "Confirmar"));
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning");
      await pause(250);
      console.log(JSON.stringify({ text: chainRow(root).textContent, error: byClass(root, "ns-review-error")?.textContent ?? null,
        refreshed: authorReads() > reads, stop: Boolean(buttonNamed(root, __STOP__)) }));
      render(null, root);
    """)
    assert out["error"] is None and out["refreshed"] is True and out["stop"] is True
    assert "menos del 15 %" in out["text"]


@needs_node
def test_a_first_review_at_the_limit_keeps_todays_limit_notice_and_has_nothing_to_accept():   # ORQ-T73b: 0 %
    out = chat(r"""
      threeApps();
      api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
        reviewerState = "cancelled";
        review = { task_id: REVIEWER, state: "cancelled", executor_id: "antigravity_cli", verdict: null };
        chain = chainOf({ step: "waiting_person", stop: "quota", round: 0, rounds: body.rounds || 0 });
        return reply({ detail: { code: "limit_reached", message: "Executor limit reached.",
          details: { limit: { code: "limit_reached", target: "antigravity_cli", suggestions: [] } } } }, 409);
      };
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      const reads = authorReads();
      click(buttonNamed(root, "Confirmar"));
      await waitUntil(() => Boolean(chainRow(root)) && Boolean(byClass(root, "ns-review-error")), 5000, "the stop");
      await pause(250);
      console.log(JSON.stringify({ text: chainRow(root).textContent, error: byClass(root, "ns-review-error").textContent,
        refreshed: authorReads() > reads, accept: Boolean(buttonNamed(root, __ACCEPT__)) }));
      render(null, root);
    """)
    assert out["refreshed"] is True and out["accept"] is False and out["error"]
    assert "Límite alcanzado" in out["text"]


# --------------------------------------------------------------------------- geometry

@needs_node
@needs_edge
def test_the_warning_its_buttons_the_note_and_the_setting_fit_at_390_pixels(tmp_path):
    chat_markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-review">
      <p class="ns-chain-line ns-chain-stopped">Se detuvo antes de un paso: Antigravity (agy) avisó que le queda poco cupo. El plan se
      conserva. Le queda menos del 10 % de cupo. Sus otras tareas en espera siguen esperando. Aceptar vale solo para este paso;
      el siguiente aviso vuelve a preguntar. Al 0 % siempre se detiene.</p>
      <div class="ns-chain-quota" role="group"><div class="ns-review-actions">
      <button type="button" class="btn">Aceptar el aviso y seguir</button><button type="button" class="btn secondary">Detener</button>
      </div><p class="ns-review-error message error">Este aviso ya no está vigente. No se lanzó nada; la línea muestra dónde está la
      cadena ahora.</p></div>
      <p class="ns-chain-quota-note">Tu ajuste acepta los avisos de cupo de Antigravity (agy) en los pasos de esta cadena: con menos
      del 15 % o del 10 % de cupo sigue sin preguntar. No cambia los límites de las demás apps; al 0 % igual se detiene, y la carpeta
      y los secretos no cambian.</p>
      </div></div></div></div></main>"""
    settings_markup = """<main class="content"><div class="customize"><section class="customize-block">
      <h3 class="customize-title">Revisión por otra app: aviso de cuota de Antigravity (agy)</h3>
      <fieldset class="customize-card"><legend>Qué hace una cadena confirmada</legend><div class="customize-modes">
      <label class="check-inline"><input type="radio" name="chain-quota-warning" value="ask" checked>
      Preguntar en el chat antes de seguir (recomendada)</label>
      <label class="check-inline"><input type="radio" name="chain-quota-warning" value="accept_on_confirm">
      Seguir sin preguntar: al confirmar la revisión se aceptan los avisos de Antigravity</label></div></fieldset>
      <p class="muted small">Solo cubre el aviso de Antigravity (agy) cuando le queda menos del 15 % o del 10 % de cupo. Los límites
      de las demás apps no cambian, al 0 % siempre se detiene y no cambian los permisos de carpeta ni los secretos.</p>
      <p class="message error small">No se guardó el ajuste. Inténtalo de nuevo.</p>
      </section></div></main>"""
    measure = """(() => {{
        const box = document.querySelector('{box}');
        const targets = [...box.querySelectorAll('{targets}')];
        const parts = [...box.querySelectorAll('p, div, label, fieldset')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth, boxOverflow: box.scrollWidth - box.clientWidth,
          partOverflow: Math.max(...parts.map(p => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map(p => p.getBoundingClientRect().right - box.getBoundingClientRect().right)),
          minTarget: Math.min(...targets.map(b => b.getBoundingClientRect().height)),
          minWidth: Math.min(...targets.map(b => b.getBoundingClientRect().width)), targets: targets.length }};
      }})()"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(chat_markup)}, ".ns-review");
      cases.push(await evaluate({json.dumps(measure.format(box=".ns-review", targets="button"))}));
      await load({json.dumps(settings_markup)}, ".customize");
      cases.push(await evaluate({json.dumps(measure.format(box=".customize", targets="label.check-inline"))}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    for measured, count in zip(json.loads(result.stdout), (2, 2)):
        assert measured["pageOverflow"] <= 0 and measured["boxOverflow"] <= 0, measured
        assert measured["partOverflow"] <= 0 and measured["outside"] <= 0.5, measured
        assert measured["targets"] == count and measured["minTarget"] >= 44 and measured["minWidth"] >= 44, measured

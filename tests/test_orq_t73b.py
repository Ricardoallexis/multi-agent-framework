# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ORQ-T73b: the route and the screens of an acceptance under agy's pause floor inside a confirmed review chain.

The first review of a chain (``POST .../review`` with ``analyze``) that agy refuses under its pause floor keeps its paused
reviewer instead of cancelling it: the answer is today's ``409 limit_reached`` and the chain waits for the person's click,
which relaunches that same reviewer. Anything else keeps today's cancel. «Settings» gets a second control (one step, the
default, or the next agy steps of the chain), the chat says which one the chain was confirmed with, and a setting the page
could not read blocks the confirmation until it is read. The apps, the network and the clock are fakes: no real CLI is
started and no quota is spent."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time

import pytest

from edge_gate import EDGE, needs_edge
from launch_click_helpers import post_with_click
from multiagent.gui import STATIC_DIR
from multiagent.services import ServiceError, availability
from multiagent.services.availability import AvailabilityPolicy
from multiagent.services.limits import LIMIT_REASONS
from test_gui_executor_launch import GUI_LAUNCH, post_launch
from test_orq_t71b import make_author, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a import CHAT as T73A_CHAT, continue_path
from test_orq_t73a_backend import AGY, PAUSE_FLOOR, Script, agy, ask_chain, pause_of, set_agy, usage  # noqa: F401
from test_executor_antigravity import MODEL
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t56 import CONFIRM, WORDS as T56_WORDS
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import FOLDER_SCENE
from tests.test_ux_t02 import ALL_VIEWS, CUSTOMIZE, _browser, run_node

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"


def review_path(author: str) -> str:
    return f"{GUI_LAUNCH}/{author}/review"


def chain_body(**values) -> dict:
    return {"executor_id": AGY, "model": MODEL, "confirmed": True, "analyze": True, "rounds": 0, **values}


def wait_stop(world, author: str, seconds: float = 20.0) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status = world.services.review_chain.status(author)
        if status and status["stop"]:
            return status
        time.sleep(0.05)
    raise AssertionError("the chain did not stop")


# --------------------------------------------------------------------------- the route: the first review under 10 %

def test_the_first_review_under_the_pause_floor_keeps_its_reviewer_and_one_click_relaunches_it(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR, PAUSE_FLOOR]})
    response = ask_chain(world, author)
    reviewer = f"{author}-review-1"
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "limit_reached" and set(detail["details"]) == {"task_id", "limit"}   # today's answer
    assert detail["details"]["task_id"] == reviewer and detail["details"]["limit"]["code"] == "limit_reached"
    task = world.services.tasks.get_task(reviewer)
    assert task["state"] == "paused"
    hold = task["continuity"]["hold"]
    assert hold["pause_seq"] == pause_of(world)["seq"] and hold["executor_id"] == AGY
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", "quota_warning"), status
    assert status["quota_warning"] == {"step": "reviewing", "task_id": reviewer, "band": "pause_floor",
                                       "attempt_seq": world.services.executors.status(reviewer)["task"]["attempts"][-1]["seq"],
                                       "pause_seq": hold["pause_seq"], "executor_id": AGY}
    assert [event["payload"].get("stop") for event in chain._events(author)].count("start_refused") == 0
    wait_chain()
    assert len(script.calls) == 1                                       # nothing starts until the click
    again = post_launch(world, chain_body(), review_path(author))
    assert again.status_code == 200, again.text
    assert again.json()["task_id"] == reviewer and again.json()["launch"] is None and again.json()["created"] is False
    assert len(script.calls) == 1
    answer = post_with_click(world.client, world.services, continue_path(author), json={"confirmed": True},
                             headers=world.auth)
    assert answer.status_code == 202, answer.text
    wait_chain()
    assert [task_id for task_id, _kwargs in script.calls] == [reviewer, reviewer, f"{author}-analysis-1"]
    relaunch = script.of(reviewer)[-1]
    assert relaunch["accept_quota_warning"] is True and relaunch["quota_pause_seq"] == hold["pause_seq"]
    assert relaunch["actor"] == "user:operator"
    status = chain.status(author)
    assert (status["step"], status["stop"]) == ("waiting_person", None), status
    assert status["reviewer_task_id"] == reviewer and world.services.tasks.get_task(reviewer)["state"] == "submitted"


def test_a_stop_before_the_click_cancels_the_kept_reviewer(agy, monkeypatch):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR]})
    assert ask_chain(world, author).status_code == 409
    reviewer = f"{author}-review-1"
    stopped = world.client.post(f"{GUI_LAUNCH}/{author}/chain/stop", json={}, headers=world.auth)
    assert stopped.status_code == 200, stopped.text
    assert world.services.tasks.get_task(reviewer)["state"] == "cancelled"
    assert chain.status(author)["step"] == "stopped"
    late = world.client.post(continue_path(author), json={"confirmed": True}, headers=world.auth)
    assert late.status_code == 409 and late.json()["detail"]["code"] == "chain_not_waiting", late.text
    wait_chain()
    assert len(script.calls) == 1 and len(world.fake_agy.runs()) == 0


def canned(world, monkeypatch, answer):
    """The reviewer's launch answers ``answer`` (a result, or a ServiceError to raise); the rest runs as usual."""
    real = world.services.executors.run_task

    def run(task_id, *args, **kwargs):
        if "-review-" in task_id:
            if isinstance(answer, ServiceError):
                raise answer
            return answer
        return real(task_id, *args, **kwargs)

    monkeypatch.setattr(world.services.executors, "run_task", run)


@pytest.mark.parametrize("case", ["zero", "no_analyze", "waiting_turn", "service_error"])
def test_anything_else_still_cancels_the_reviewer_as_today(agy, monkeypatch, case):
    world, chain = agy, agy.services.review_chain
    author = make_author(world)
    if case in ("zero", "no_analyze"):
        Script(world, monkeypatch, quota={"review": [0 if case == "zero" else PAUSE_FLOOR]})
    elif case == "waiting_turn":
        canned(world, monkeypatch, {"outcome": "waiting_turn", "waiting": {"reason": "busy"}})
    else:
        canned(world, monkeypatch, ServiceError("invalid_state", "Refused", status=409, details={"reason": "other"}))
    body = chain_body() if case != "no_analyze" else {k: v for k, v in chain_body().items() if k not in ("analyze", "rounds")}
    response = post_launch(world, body, review_path(author))
    wait_chain()
    assert response.status_code == 409, response.text
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "cancelled"
    status = chain.status(author)
    if case == "no_analyze":
        assert status is None
    elif case == "zero":
        assert status["stop"] == "quota" and status["quota_warning"] is None
    else:
        assert status["stop"] == "start_refused"


@pytest.mark.parametrize("reason", sorted(LIMIT_REASONS))
def test_a_limit_reason_answers_and_leaves_the_reviewer_as_today(agy, monkeypatch, reason):
    """The ``LIMIT_REASONS`` branch answered without cancelling in 273d888, and still does, with or without a chain."""
    world = agy
    author = make_author(world)
    canned(world, monkeypatch, {"outcome": "failed", "reason": reason})
    response = post_launch(world, chain_body(), review_path(author))
    wait_chain()
    assert response.status_code == 409 and response.json()["detail"]["code"] == "limit_reached", response.text
    assert set(response.json()["detail"]["details"]) == {"limit"}
    assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "open"
    assert world.services.review_chain.status(author)["stop"] == "start_refused"


@pytest.mark.parametrize("mode", ["foreground", "background", "early"])
def test_the_stop_is_written_before_the_route_calls_start_refused_and_the_reviewer_is_never_cancelled(agy, monkeypatch,
                                                                                                      mode):
    """20 times. ``foreground``: the refusal reaches ``_start``. ``background``: the same through the availability policy.
    ``early``: the policy returns before the attempt ends (agy's /usage is slow), so the route never sees the refusal and the
    stop is written by ``after_attempt`` when the attempt ends (with a concurrency mode saved, as the background hands its
    place over and calls it then). Either way the stop is ``quota_warning`` when ``start_refused`` is asked for (that
    write changes nothing) and the reviewer stays paused."""
    world, chain, executors = agy, agy.services.review_chain, agy.services.executors
    policy = off = executors.availability
    if mode == "early":
        world.services.gui_settings.set_concurrency({"mode": "normal"})
    if mode != "foreground":
        monkeypatch.setattr(availability, "MIN_MAX_WAIT_SECONDS", 0.05)
        monkeypatch.setattr(availability, "MIN_HEARTBEAT_SECONDS", 0.05)
        policy = AvailabilityPolicy(enabled=True, max_wait_seconds=30 if mode == "background" else 0.1,
                                    heartbeat_seconds=0.2)
    asked: list = []
    real_stop = chain.stop_reason

    def stop_reason(author_id, reason, *args, **kwargs):
        if reason == "start_refused":
            asked.append(chain.status(author_id)["stop"])
        return real_stop(author_id, reason, *args, **kwargs)

    monkeypatch.setattr(chain, "stop_reason", stop_reason)
    codes = set()
    for _repetition in range(20):
        if pause_of(world) is not None:
            world.services.executors.lift_pause(AGY, actor="user:operator", reason="next repetition")
        set_agy(world, 100)
        executors.availability = off                  # the author's own launch ends before its review is asked
        author = make_author(world)
        executors.availability = policy
        if mode == "early":
            world.fake_agy.set(usage={"stdout": usage(PAUSE_FLOOR), "sleep": 0.4}, run={"stdout": ""})
        else:
            set_agy(world, PAUSE_FLOOR)
        asked.clear()
        response = ask_chain(world, author)
        codes.add(response.status_code)
        status = wait_stop(world, author)
        assert (status["step"], status["stop"]) == ("waiting_person", "quota_warning"), (
            _repetition, status, executors.status(f"{author}-review-1")["task"])
        assert status["quota_warning"]["band"] == "pause_floor"
        assert all(stop == "quota_warning" for stop in asked), asked
        if response.status_code == 409:
            detail = response.json()["detail"]
            assert detail["code"] == "limit_reached", response.text
            assert detail["details"]["task_id"] == f"{author}-review-1"
            assert detail["details"]["limit"]["code"] == "limit_reached"
            assert asked == ["quota_warning"]
        else:
            assert response.status_code == 202 and asked == [], response.text
            assert response.json()["task_id"] == f"{author}-review-1"
        assert world.services.tasks.get_task(f"{author}-review-1")["state"] == "paused"
    if mode == "background":
        assert codes and codes <= {202, 409}, codes
    else:
        assert codes == ({409} if mode == "foreground" else {202}), codes


# --------------------------------------------------------------------------- the words of the chain

@needs_node
def test_the_stop_line_says_how_far_the_click_reaches_from_the_frozen_plan():
    """The chat's line of a chain (``chainReachLine`` of ``new-session.js``, over GUI5-T49's ``chainLine``)."""
    out = run_model(r"""
      const m = await import(__NEW_SESSION__);
      const { setLanguage } = await import(__I18N__);
      const warning = (band) => ({ step: "reviewing", task_id: "t-review-1", attempt_seq: 2, band,
        pause_seq: band === "pause_floor" ? 4 : null, executor_id: "antigravity_cli" });
      const stopped = (band, scope) => m.chainReachLine({ step: "waiting_person", stop: "quota_warning", round: 0, rounds: 0,
        quota_warning: warning(band), plan: scope ? { quota_accept_scope: scope } : {} }, { reviewer: "Antigravity (agy)" }).text;
      const running = (step, acceptance) => m.chainReachLine({ step, stop: null, round: step === "reviewing" ? 0 : 1, rounds: 1,
        quota_acceptance: acceptance ? { pause_seq: 4, executor_id: "antigravity_cli", attempt_seq: 2, accepted_by: "user:gui" } : null,
        plan: { quota_accept_scope: "whole_chain" } }, { author: "Codex", reviewer: "Antigravity (agy)" });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = { one: stopped("pause_floor", "one_step"), whole: stopped("pause_floor", "whole_chain"),
          old: stopped("pause_floor", null), launch: stopped("launch_floor", "whole_chain"),
          applying: running("applying", true).text, plainApplying: running("applying", false).text,
          first: running("reviewing", true), plainFirst: running("reviewing", false) };
      }
      console.log(JSON.stringify(result));
    """.replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri())))
    for lang, once, whole in (("en", "this step only", "what Antigravity does later in this same review"),
                              ("es", "solo para este paso", "también para lo que Antigravity haga después en esta misma revisión")):
        found = out[lang]
        assert once in found["one"] and whole not in found["one"]
        assert whole in found["whole"] and once not in found["whole"]
        assert once in found["old"]                                     # a plan from before this card: one step
        assert once in found["launch"] and whole not in found["launch"]  # 10–15 % is always one attempt
        for text in (found["one"], found["whole"]):
            assert "0 %" in text and "_" not in text and "{" not in text, text
        assert found["applying"].startswith(found["plainApplying"]) and found["applying"] != found["plainApplying"]
        assert found["plainFirst"] is None and found["first"]["phase"] == "running"
        assert found["first"]["text"] == found["applying"][len(found["plainApplying"]):].strip()


@needs_node
def test_the_confirmation_summary_waits_for_both_settings_and_a_failed_read_is_not_available():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const base = { author: { executorId: "codex_cli", model: "gpt-test", name: "Codex" },
        reviewer: { executorId: "antigravity_cli", model: "gemini-4-argon-high", name: "Antigravity (agy)" },
        rounds: 0, folder: null, connections: { connections: [] } };
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const of = (settings) => { const s = m.chainConfirmSummary({ ...base, ...(settings === undefined ? {} : { settings }) });
          return { ready: s.ready, pending: s.pending, settings: s.settings }; };
        result[lang] = { none: of(undefined), reading: of({ state: "reading" }), unknown: of({ state: "unknown" }),
          read: of({ state: "read" }) };
      }
      console.log(JSON.stringify(result));
    """)
    for lang, missing in (("en", "Not available"), ("es", "No disponible")):
        found = out[lang]
        assert found["none"]["ready"] is True and found["none"]["pending"] == []     # GUI5-T56's callers, unchanged
        assert found["reading"] == {"ready": False, "pending": ["settings"], "settings": {"state": "reading", "text": ""}}
        assert found["unknown"]["ready"] is False and found["unknown"]["pending"] == ["settings_unknown"]
        assert found["unknown"]["settings"]["text"] == missing
        assert found["read"]["ready"] is True and found["read"]["pending"] == []


def test_the_new_texts_are_in_both_languages_next_to_their_neighbours():
    en, es = texts("en"), texts("es")
    chat = ["new_session.chain_quota_whole_chain", "new_session.chain_quota_accepted", "new_session.chain_quota_scope_note"]
    confirm = ["new_session.chain_confirm_settings", "new_session.chain_confirm_settings_none",
               "new_session.chain_confirm_settings_failed"]
    for lang, found in (("en", en), ("es", es)):
        keys = list(found)
        at = keys.index("new_session.chain_quota_accept_on_confirm")
        assert keys[at + 1:at + 1 + len(chat)] == chat, lang          # right after ORQ-T73a's block
        at = keys.index("new_session.chain_confirm_reread")
        assert keys[at + 1:at + 1 + len(confirm)] == confirm, lang    # inside GUI5-T56's block
    for key in chat + confirm:
        assert en[key] and es[key] and en[key] != es[key], key
        assert "executor" not in en[key].lower() and "ejecutor" not in es[key].lower(), key
    assert es["new_session.chain_confirm_settings_none"] == "No disponible"
    assert en["new_session.chain_confirm_settings_none"] == "Not available"
    custom = ["customize.chain_quota_accept_scope", "customize.chain_quota_accept_scope_one_step",
              "customize.chain_quota_accept_scope_whole_chain", "customize.chain_quota_accept_scope_info",
              "customize.chain_quota_accept_scope_read_error"]
    for lang in ("en", "es"):
        source = (I18N / lang / "customize.js").read_text(encoding="utf-8")
        found = re.findall(r'^  "(customize\.[^"]+)":', source, re.M)
        at = found.index("customize.chain_quota_warning_save_error")
        assert found[at + 1:at + 1 + len(custom)] == custom, lang
        assert found[-1] not in custom
    es_custom = (I18N / "es" / "customize.js").read_text(encoding="utf-8")
    assert '"customize.chain_quota_accept_scope": "Cuando aceptas un aviso de Antigravity con menos del 10 % de uso"' in es_custom
    assert '"customize.chain_quota_accept_scope_one_step": "Vale solo para ese paso (recomendada)"' in es_custom
    assert ('"customize.chain_quota_accept_scope_whole_chain": "Vale también para lo que Antigravity haga después en esa misma '
            'revisión"' in es_custom)
    order = (JS / "help-text.js").read_text(encoding="utf-8")
    assert '"customize.chain_quota_warning", "customize.chain_quota_accept_scope",' in order
    shell_en = (JS / "help-text-shell.js").read_text(encoding="utf-8")
    shell_es = (I18N / "es" / "shell.js").read_text(encoding="utf-8")
    assert (shell_en.index('"customize.chain_quota_warning": {') < shell_en.index('"customize.chain_quota_accept_scope": {')
            < shell_en.index('"shell.advanced_only": {'))
    assert (shell_es.index('"help.customize.chain_quota_warning": {')
            < shell_es.index('"help.customize.chain_quota_accept_scope": {') < shell_es.index('"help.shell.advanced_only": {'))
    for name in ("customize.js", "new-session.js", "new-session-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name
    customize = (JS / "customize.js").read_text(encoding="utf-8")
    assert 'helpFor("customize.chain_quota_accept_scope")' in customize
    assert '<${Help} topic="customize.chain_quota_accept_scope" compact=${true} />' in customize
    review_chain = (STATIC_DIR.parent.parent / "services" / "review_chain.py").read_text(encoding="utf-8")
    assert not any(name in review_chain.casefold() for name in ("codex", "copilot", "claude", "agy", "gemini", "ollama"))


# --------------------------------------------------------------------------- «Settings»

SETTINGS = r"""
  const settingCalls = [];
  let setting = __SETTING__;
  let scopeSetting = __SCOPE__;
  let saveFails = false;
  const answer = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const broken = () => answer({ detail: { code: "internal", message: "Broken" } }, 500);
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : null;
    settingCalls.push({ method, path, body,
      token: (options.headers || {}).Authorization || (options.headers || {}).authorization || null });
    if (path === "/gui/api/settings/chain-quota-warning") {
      if (method === "GET") return setting ? answer({ ...setting }) : broken();
      setting = { mode: body.mode, source: "gui" };
      return answer({ ...setting });
    }
    if (path === "/gui/api/settings/chain-quota-accept-scope") {
      if (method === "GET") return scopeSetting ? answer({ ...scopeSetting }) : broken();
      if (saveFails) return answer({ detail: { code: "invalid_input", message: "Refused", details: {} } }, 422);
      scopeSetting = { mode: body.mode, source: "gui" };
      return answer({ ...scopeSetting });
    }
    throw new Error("Unexpected fake API request: " + method + " " + path);
  };
"""

SETTINGS_FACTS = r"""
  const block = () => all().find((node) => node.localName === "section"
    && /Antigravity/.test(node.getAttribute("aria-label") || "")) || null;
  const radio = (name, value) => all().find((node) => node.localName === "input" && node.getAttribute("name") === name
    && node.value === value);
  const scopes = ["one_step", "whole_chain"];
  const roles = (role) => all(block()).filter((node) => node.getAttribute?.("role") === role).map(text);
  const setFacts = () => ({ titles: byClass("customize-title").map(text), section: text(block()),
    sections: all().filter((node) => node.localName === "section" && /Antigravity/.test(node.getAttribute("aria-label") || "")).length,
    checked: scopes.filter((value) => radio("chain-quota-accept-scope", value)?.checked),
    warning: ["ask", "accept_on_confirm"].filter((value) => radio("chain-quota-warning", value)?.checked),
    labels: scopes.map((value) => text(radio("chain-quota-accept-scope", value)?.parentNode)),
    legends: all(block()).filter((node) => node.localName === "legend").map(text),
    help: all(block()).filter((node) => node.localName === "input" && node.getAttribute("name") === "chain-quota-accept-scope")
      .map((node) => node.getAttribute("aria-describedby") || node.getAttribute("title") || node.getAttribute("data-help") || ""),
    alerts: roles("alert"), statuses: roles("status"),
    calls: settingCalls.filter((call) => call.path.endsWith("accept-scope")).map((call) => [call.method, call.body]) });
  const choose = (value) => { const node = radio("chain-quota-accept-scope", value);
    node.emit("change", { target: node, currentTarget: node }); };
  await waitUntil(() => settingCalls.length > 1, 5000, "the reads of the settings");
  await pause(60);
"""


def run_settings(steps: str, *, setting=None, scope=None, lang: str = "en", mode: str = "simple") -> dict:
    body = (SETTINGS.replace("__SETTING__", json.dumps(setting)).replace("__SCOPE__", json.dumps(scope))
            + CUSTOMIZE.replace("__VIEWS__", json.dumps(ALL_VIEWS)).replace("__START_MODE__", json.dumps(mode))
            + SETTINGS_FACTS + steps + "\n  render(null, root);\n")
    return run_node(_browser(body, mode=mode, lang=lang, permission="default", saved=None, blocked=False))


ASK = {"mode": "ask", "source": "default"}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_settings_show_the_second_control_in_the_same_block_and_one_step_is_the_default(mode):
    out = run_settings("console.log(JSON.stringify(setFacts()));", setting=ASK,
                       scope={"mode": "one_step", "source": "default"}, mode=mode)
    assert "When Antigravity has little usage left" in out["titles"] and out["sections"] == 1     # UX-T24: its new title
    assert out["checked"] == ["one_step"] and out["warning"] == ["ask"]
    assert out["legends"] == ["When another app reviews your work and has little usage left, should it ask you first?",
                              "When you accept an Antigravity warning with less than 10 % of its usage left"]
    assert out["labels"] == ["It covers only that step (recommended)",
                             "It also covers what Antigravity does later in that same review"]
    for words in ("only inside that review and while it runs", "other Antigravity tasks that wait keep waiting", "0 % always stops",
                  "does not change “Continuity” (in “Usage”)"):
        assert words in out["section"], words
    assert out["calls"] == [["GET", None]] and out["alerts"] == [] and out["statuses"] == []
    assert all(out["help"]), out["help"]
    spanish = run_settings("console.log(JSON.stringify(setFacts()));", setting=ASK,
                           scope={"mode": "whole_chain", "source": "gui"}, lang="es", mode=mode)
    assert spanish["checked"] == ["whole_chain"]
    assert spanish["legends"][-1] == "Cuando aceptas un aviso de Antigravity con menos del 10 % de uso"
    assert spanish["labels"] == ["Vale solo para ese paso (recomendada)",
                                 "Vale también para lo que Antigravity haga después en esa misma revisión"]
    for words in ("solo dentro de esa revisión y mientras siga en marcha", "siguen esperando", "al 0 % siempre se detiene",
                  "No cambia «Continuidad» (en «Uso»)"):
        assert words in spanish["section"], words


@needs_node
def test_choosing_saves_it_once_on_the_server_and_a_refusal_keeps_the_previous_one():
    out = run_settings(r"""
      choose("whole_chain");
      await waitUntil(() => setFacts().checked[0] === "whole_chain" && setFacts().calls.length === 2, 5000, "the save");
      const first = setFacts();
      saveFails = true;
      choose("one_step");
      await waitUntil(() => setFacts().alerts.length > 0, 5000, "the refusal");
      console.log(JSON.stringify({ saved: first, refused: setFacts(),
        token: settingCalls.filter((call) => call.method === "PUT")[0].token }));
    """, setting=ASK, scope={"mode": "one_step", "source": "default"})
    assert out["saved"]["calls"] == [["GET", None], ["PUT", {"mode": "whole_chain"}]]
    assert out["saved"]["warning"] == ["ask"]                          # the other control did not move
    assert out["token"] == "Bearer fake"
    assert out["refused"]["calls"][-1] == ["PUT", {"mode": "one_step"}]
    assert out["refused"]["checked"] == ["whole_chain"]                # the server still has it
    assert out["refused"]["alerts"] == ["The setting was not saved. Try again."]


@needs_node
def test_a_scope_that_cannot_be_read_shows_the_safe_default():
    out = run_settings("console.log(JSON.stringify(setFacts()));", setting=ASK, scope=None, lang="es")
    assert out["checked"] == [] and out["alerts"] == [] and out["warning"] == ["ask"]     # GUI5-T59: the one in place still applies
    assert out["statuses"] == ["No se pudo leer este ajuste. Sigue valiendo el que ya tenías."]


# --------------------------------------------------------------------------- the chat

CHAT = T73A_CHAT + CONFIRM + r"""
  // ORQ-T73b: the second setting of the server, which the confirmation of a chain reads with the first one.
  let scope = "one_step";
  api.routes["GET /gui/api/settings/chain-quota-accept-scope"] = () => scope === "broken"
    ? reply({ detail: { code: "internal", message: "Broken", details: {} } }, 500) : reply({ mode: scope, source: "gui" });
  const scopeReads = () => calls.filter((call) => call.path === "/gui/api/settings/chain-quota-accept-scope");
  const scopeNote = (root) => byClass(root, "ns-chain-scope-note")?.textContent ?? null;
"""


def chat(steps: str, lang: str = "es") -> dict:
    """As ``tests/test_orq_t73a.py::chat``, with this card's fakes; the script goes on the standard input."""
    words = {"es": {"accept": "Aceptar el aviso y seguir", "stop": "Detener"},
             "en": {"accept": "Accept the warning and go on", "stop": "Stop"}}[lang]
    script = (FOLDER_SCENE + EXECUTOR + CLOCK + CHAT + steps) \
        .replace("__ACCEPT__", json.dumps(words["accept"])).replace("__STOP__", json.dumps(words["stop"])) \
        .replace("__LANG__", json.dumps(lang)).replace("__ES__", json.dumps(lang == "es")) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True,
                            encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
@pytest.mark.parametrize("failing, lang", [("warning", "es"), ("scope", "en")])
def test_a_setting_that_cannot_be_read_blocks_the_typed_confirmation_until_it_is_read(failing, lang):
    words = T56_WORDS[lang]
    out = chat(r"""
      chainApps();
      policy = __FAILING__ === "warning" ? "broken" : "ask";
      scope = __FAILING__ === "scope" ? "broken" : "one_step";
      const W = __WORDS__;
      const root = await open({ lang: __LANG__, mode: "simple" });
      await waitGhost(root, W.yes);
      await say(root, W.ask);
      await waitUntil(() => Boolean(confirmButton(root)) && Boolean(rereadButton(root)), 5000, "the line, held");
      await waitGhost(root, W.button);
      const held = { facts: facts(root), disabled: confirmButton(root).disabled, statuses: statusesIn(block(root)),
        scopeNote: scopeNote(root) };
      click(confirmButton(root));
      await say(root, W.confirm);
      enter(root);
      await pause(120);
      held.posts = askPosts().length;
      held.still = Boolean(plan(root));
      policy = "ask";
      scope = "whole_chain";
      const before = [settingReads().length, scopeReads().length];
      click(rereadButton(root));
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the settings, read again");
      await waitUntil(() => box(root).value === W.confirm, 5000, "the typed answer, still in the box");   // GUI5-T58
      const read = { facts: facts(root), reread: Boolean(rereadButton(root)), statuses: statusesIn(block(root)),
        reads: [settingReads().length - before[0], scopeReads().length - before[1]], writes: writesOf().length,
        scopeNote: scopeNote(root) };
      click(confirmButton(root));
      click(confirmButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ held, read, posts: askPosts().map((call) => call.body) }));
      render(null, root);
    """.replace("__FAILING__", json.dumps(failing)).replace("__WORDS__", json.dumps(words, ensure_ascii=False)), lang)
    held, read = out["held"], out["read"]
    term = {"es": "Ajustes del aviso de cuota", "en": "Quota warning settings"}[lang]
    missing = {"es": "No disponible", "en": "Not available"}[lang]
    assert [row for row in held["facts"] if row[0] == term] == [[term, missing]]
    assert held["disabled"] is True and held["posts"] == 0 and held["still"] is True
    assert len(held["statuses"]) == 1 and held["statuses"][0] and held["scopeNote"] is None
    assert [row for row in read["facts"] if row[0] == term] == []
    assert read["reread"] is False and read["statuses"] == [] and read["reads"] == [1, 1] and read["writes"] == 0
    assert read["scopeNote"] and "10 %" in read["scopeNote"]            # the whole-chain setting is said before confirming
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True,
                             "rounds": 0}]


@needs_node
def test_a_setting_that_cannot_be_read_blocks_start_review_in_the_panel_until_it_is_read():
    out = chat(r"""
      chainApps();
      scope = "broken";
      const root = await open({ lang: "es", mode: "advanced" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => Boolean(launchButton(root)) && Boolean(rereadButton(root)), 5000, "the panel, held");
      await pause(60);
      const held = { disabled: launchButton(root).disabled, statuses: statusesIn(block(root)) };
      click(launchButton(root));
      await pause(80);
      held.posts = askPosts().length;
      scope = "one_step";
      click(rereadButton(root));
      await waitUntil(() => !launchButton(root).disabled, 5000, "read again");
      const read = { statuses: statusesIn(block(root)), reread: Boolean(rereadButton(root)), note: scopeNote(root) };
      click(launchButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      console.log(JSON.stringify({ held, read, posts: askPosts().length }));
      render(null, root);
    """)
    assert out["held"]["disabled"] is True and out["held"]["posts"] == 0 and len(out["held"]["statuses"]) == 1
    assert out["read"]["statuses"] == [] and out["read"]["reread"] is False and out["read"]["note"] is None
    assert out["posts"] == 1


@needs_node
@pytest.mark.parametrize("scope_value, lang", [("one_step", "es"), ("whole_chain", "es"), ("whole_chain", "en")])
def test_a_first_review_refused_under_ten_percent_shows_its_button_and_the_reach_of_the_click(scope_value, lang):
    out = chat(r"""
      threeApps();
      api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
        pausedReviewer();
        chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 0, rounds: body.rounds || 0,
          quota_warning: warningOf("pause_floor") });
        chain.plan = { ...chain.plan, quota_accept_scope: __SCOPE__ };
        return reply({ detail: { code: "limit_reached", message: "Executor limit reached.",
          details: { task_id: REVIEWER, limit: { code: "limit_reached", target: "antigravity_cli", suggestions: [] } } } }, 409);
      };
      scope = __SCOPE__;
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, __LANG__ === "es" ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, __LANG__ === "es" ? "que lo revise agy" : "have agy review it");
      await waitUntil(() => Boolean(plan(root)) && !buttonNamed(root, __LANG__ === "es" ? "Confirmar" : "Confirm").disabled, 5000,
        "the line to confirm");
      const reachNoteAtConfirm = scopeNote(root);
      click(buttonNamed(root, __LANG__ === "es" ? "Confirmar" : "Confirm"));
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning and its button");
      await pause(250);
      const shown = { text: chainRow(root).textContent, error: byClass(root, "ns-review-error")?.textContent ?? null,
        stop: Boolean(buttonNamed(root, __STOP__)), note: reachNoteAtConfirm };
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => continuePosts().length === 2, 5000, "the click and the continue");
      await pause(150);
      console.log(JSON.stringify({ ...shown, posts: continuePosts().map((call) => call.body) }));
      render(null, root);
    """.replace("__SCOPE__", json.dumps(scope_value)), lang)
    once = {"es": "solo para este paso", "en": "this step only"}[lang]
    whole = {"es": "también para lo que Antigravity haga después en esta misma revisión",
             "en": "what Antigravity does later in this same review"}[lang]
    assert out["error"] is None and out["stop"] is True
    assert ("menos del 10 %" if lang == "es" else "less than 10 %") in out["text"]
    if scope_value == "one_step":
        assert once in out["text"] and whole not in out["text"] and out["note"] is None
    else:
        assert whole in out["text"] and once not in out["text"] and out["note"]
    seen = {"task_id": "gui-executor-0123456789abcdef0123456789abcdef-review-1", "attempt_seq": 2,
            "pause_seq": 4, "round": 0, "remaining_percent": None}      # GUI5-T71: the warning on the screen
    assert out["posts"] == [{"confirmed": True, "seen": seen}, {"confirmed": True, "approval_id": "apr-continue-0001", "seen": seen}]


@needs_node
def test_a_running_chain_with_an_acceptance_reminds_it_on_its_line():
    out = chat(r"""
      threeApps();
      reviewerState = "submitted";
      review = { task_id: REVIEWER, state: "submitted", executor_id: "antigravity_cli", verdict: "needs_changes" };
      chain = chainOf({ step: "applying", round: 1, rounds: 2, quota_acceptance: { pause_seq: 4, executor_id: "antigravity_cli",
        attempt_seq: 2, accepted_by: "user:gui" } });
      chain.plan = { ...chain.plan, quota_accept_scope: "whole_chain" };
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(chainRow(root)), 5000, "the chain line");
      await pause(120);
      console.log(JSON.stringify({ text: chainRow(root).textContent, accept: Boolean(buttonNamed(root, __ACCEPT__)) }));
      render(null, root);
    """)
    assert out["text"].startswith("Vuelta 1 de 2:") and "vale también para lo que Antigravity haga después" in out["text"]
    assert out["accept"] is False


# --------------------------------------------------------------------------- geometry

@needs_node
@needs_edge
def test_the_second_control_and_the_held_confirmation_fit_at_390_pixels(tmp_path):
    settings_markup = """<main class="content"><div class="customize"><section class="customize-block">
      <h3 class="customize-title">Revisión por otra app: aviso de cuota de Antigravity (agy)</h3>
      <fieldset class="customize-card"><legend>Cuando aceptas un aviso de Antigravity con menos del 10 % de uso</legend>
      <div class="customize-modes">
      <label class="check-inline"><input type="radio" name="chain-quota-accept-scope" value="one_step" checked>
      Vale solo para ese paso (recomendada)</label>
      <label class="check-inline"><input type="radio" name="chain-quota-accept-scope" value="whole_chain">
      Vale también para lo que Antigravity haga después en esa misma revisión</label></div></fieldset>
      <p class="muted small">Vale solo dentro de esa cadena y mientras siga en marcha. Las demás tareas de Antigravity en espera siguen
      esperando, al 0 % siempre se detiene y la Continuidad no cambia.</p>
      <p class="message small" role="status">No se pudo leer este ajuste. Mientras tanto, aceptar vale solo para ese paso.</p>
      </section></div></main>"""
    chat_markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-review"><p class="ns-chain-scope-note muted" role="note">Si aceptas un aviso de agy con menos del
      10 %, tu ajuste lo aplica también a los pasos de agy siguientes de esta revisión mientras siga. Las demás tareas de agy en
      espera siguen esperando y al 0 % igual se detiene.</p>
      <div class="ns-chain-plan" role="group"><p>Antigravity (agy) revisa en solo lectura.</p>
      <div class="ns-chain-confirm" role="group"><dl class="ns-answers">
      <div class="ns-answer"><dt>Ajustes del aviso de cupo</dt><dd>No disponible</dd></div>
      <div class="ns-answer"><dt>Vueltas de cambios</dt><dd>0 · hasta 2 turnos</dd></div></dl>
      <p class="ns-chain-confirm-status" role="status">No se pudieron leer los ajustes del aviso de cupo. Podrás confirmar cuando se
      lean.</p>
      <div class="ns-review-actions"><button type="button" class="btn secondary">Volver a leer</button></div></div>
      <div class="ns-review-actions"><button type="button" class="btn" disabled>Confirmar</button>
      <button type="button" class="btn secondary">Cancelar</button></div></div>
      </div></div></div></div></main>"""
    measure = """(() => {{
        const box = document.querySelector('{box}');
        const targets = [...box.querySelectorAll('{targets}')];
        const parts = [...box.querySelectorAll('p, div, label, fieldset, dl, dd, dt')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth, boxOverflow: box.scrollWidth - box.clientWidth,
          partOverflow: Math.max(...parts.map(p => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map(p => p.getBoundingClientRect().right - box.getBoundingClientRect().right)),
          minTarget: Math.min(...targets.map(b => b.getBoundingClientRect().height)),
          minWidth: Math.min(...targets.map(b => b.getBoundingClientRect().width)), targets: targets.length }};
      }})()"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(settings_markup)}, ".customize");
      cases.push(await evaluate({json.dumps(measure.format(box=".customize", targets="label.check-inline"))}));
      await load({json.dumps(chat_markup)}, ".ns-review");
      cases.push(await evaluate({json.dumps(measure.format(box=".ns-review", targets="button"))}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    for measured, count in zip(json.loads(result.stdout), (2, 3)):
        assert measured["pageOverflow"] <= 0 and measured["boxOverflow"] <= 0, measured
        assert measured["partOverflow"] <= 0 and measured["outside"] <= 0.5, measured
        assert measured["targets"] == count and measured["minTarget"] >= 44 and measured["minWidth"] >= 44, measured

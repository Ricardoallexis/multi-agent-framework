# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T60: the chat says what is really going on when the folder is gone or the review chain waits.

A folder that is no longer in the list is told as that, with no «Read again» that could never help; a list that could not
be read keeps its words and its button. While the chain waits for the answer to agy's quota warning before the changes, the
author's turn says it waits for the person, not that it failed, and the card «Context in this chat» says «waiting», not
«stopped». The states of the warning come from the real server with fake apps; no real app runs and no quota is spent."""
from __future__ import annotations

import json
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

import test_orq_t73a_backend as backend
from multiagent.gui import STATIC_DIR
from multiagent.services import review_chain
from test_executor_antigravity import good_run
from test_gui_executor_launch import GUI_LAUNCH
from test_orq_t71b import world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import LAUNCH_FLOOR, PAUSE_FLOOR, agy, chain_to_warning, expected_of  # noqa: F401
from test_orq_t75 import hold_place
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t55 import CARD
from tests.test_orq_t73b import chat

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
REMOVED = {"en": "This folder is no longer in your list, so its work cannot be reviewed from here.",
           "es": "Esta carpeta ya no está en tu lista, así que su trabajo no se puede revisar desde aquí."}
FAILED = {"en": "The folder could not be read, so its permission is unknown. You can confirm once it is read.",
          "es": "No se pudo leer la carpeta, así que no se sabe su permiso. Podrás confirmar cuando se lea."}
ANSWER = {"en": "Waiting for your answer", "es": "En espera de tu respuesta"}
WORKING = {"en": "Working", "es": "Trabajando"}
RUN_FAILED = {"en": "The run failed.", "es": "La ejecución falló."}
LIMIT = {"en": "Usage limit reached", "es": "Límite de uso alcanzado"}


# --- D3: the folder is no longer in the list -------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("settings", ["read", "broken"])
def test_a_folder_that_left_the_list_is_told_as_that_and_offers_no_read_again(lang, settings):
    out = chat(r"""
      threeApps();
      workFolder = "f1";
      api.folders = [folder("f2", "other", { permission: "write" })];
      if (__SETTINGS__ === "broken") scope = "broken";
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, ES ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, ES ? "que lo revise Copilot" : "have Copilot review it");
      await waitUntil(() => Boolean(confirmButton(root)) && statusesIn(block(root)).length > 0, 5000, "the line, held");
      await waitGhost(root, ES ? "Confirmar" : "Confirm");
      await pause(150);
      const held = { statuses: statusesIn(block(root)), reread: Boolean(rereadButton(root)), disabled: confirmButton(root).disabled,
        text: blockText(root), facts: facts(root) };
      click(confirmButton(root));
      await say(root, ES ? "sí" : "yes");
      enter(root);
      await pause(150);
      console.log(JSON.stringify({ held, posts: askPosts().length, still: Boolean(confirmButton(root)),
        box: box(root).value, review: reviewText(root) }));
      render(null, root);
    """.replace("__SETTINGS__", json.dumps(settings)), lang)
    held = out["held"]
    assert held["statuses"] == [REMOVED[lang]]                  # one line, and nothing that promises a later confirmation
    assert held["reread"] is False and held["disabled"] is True  # still blocked
    words = texts(lang)
    assert [words["new_session.chain_confirm_folder"], words["new_session.folder_unavailable"]] in held["facts"]
    assert out["still"] is True and out["posts"] == 0 and out["box"] == ("sí" if lang == "es" else "yes")
    assert out["review"].count(REMOVED[lang]) == 2               # the line under the typed «yes» says the same reason
    assert FAILED[lang] not in out["review"]
    assert not any(word in held["text"] for word in ("Puede editar", "Solo lectura", "Can edit", "Read only"))


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("answer", ['reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500)', "reply({})"],
                         ids=["error", "no-list"])
def test_a_list_that_could_not_be_read_keeps_its_words_and_its_button_until_it_is_read(answer, lang):
    out = chat(r"""
      threeApps();
      workFolder = "f1";
      api.routes["GET /gui/api/project-folders"] = () => __ANSWER__;
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, ES ? "Sí, lo acepto" : "Yes, I accept it");
      await say(root, ES ? "que lo revise Copilot" : "have Copilot review it");
      await waitUntil(() => Boolean(rereadButton(root)), 5000, "the line, held");
      const failed = { statuses: statusesIn(block(root)), disabled: confirmButton(root).disabled };
      delete api.routes["GET /gui/api/project-folders"];
      api.folders = [];
      click(rereadButton(root));
      await waitUntil(() => !rereadButton(root) && statusesIn(block(root)).length === 1, 5000, "the list, read without the folder");
      await pause(100);
      const removed = { statuses: statusesIn(block(root)), reread: Boolean(rereadButton(root)), disabled: confirmButton(root).disabled };
      console.log(JSON.stringify({ failed, removed, posts: askPosts().length }));
      render(null, root);
    """.replace("__ANSWER__", answer), lang)
    assert out["failed"] == {"statuses": [FAILED[lang]], "disabled": True}
    assert out["removed"] == {"statuses": [REMOVED[lang]], "reread": False, "disabled": True}
    assert out["posts"] == 0


# --- D8: the author's turn while the chain waits before the changes ---------------------------------------------------

def snapshot(world, author: str) -> list:  # noqa: F811
    """What the server answers now for the author's chat: its status, its reviewer's and its task."""
    def read(path):
        response = world.client.get(path, headers=world.auth)
        assert response.status_code == 200, response.text
        return response.json()

    status = read(f"{GUI_LAUNCH}/{author}")
    reviewer = read(f"{GUI_LAUNCH}/{status['chain']['reviewer_task_id']}")
    return json.loads(json.dumps([status, reviewer, read(f"/gui/api/tasks/{author}")]).replace(author, "@@A"))


def real_states(world, monkeypatch, percent: int) -> dict:  # noqa: F811
    """What the server answers for the author's chat: at the warning, right after the click, while the changes run and,
    for another chain, after «Stop». The ids of both authors are left as ``@@A`` for the chat's own task."""
    def slow(world, left, verdict="ready"):                      # the changes take a moment, so the chat can be read meanwhile
        world.fake_agy.set(usage={"stdout": backend.usage(left)},
                           run={**backend.service_run(backend.result(verdict)), "sleep": 1.5})

    chains = world.services.review_chain
    states = {}
    author, _script = chain_to_warning(world, monkeypatch, "applying", percent)
    states["waiting"] = snapshot(world, author)
    warning = chains.status(author)["quota_warning"]
    assert warning["step"] == "applying" and warning["task_id"] == author
    monkeypatch.setattr(backend, "set_agy", slow)
    chains.continue_after_quota_warning(author, actor="user:operator", expected=expected_of(chains.status(author)))
    states["clicked"] = snapshot(world, author)
    deadline = time.monotonic() + 20
    while True:
        states["running"] = snapshot(world, author)
        task = states["running"][0]["task"]
        if task["state"] == "running" and len(task["routings"]) == 3:
            break
        assert time.monotonic() < deadline, task["state"]
        time.sleep(0.02)
    wait_chain()
    return states


STAGES = r"""
  // GUI5-T60: the chat reads the states the real server gave, one stage at a time.
  threeApps();
  const STATES = JSON.parse(__STATES__.replaceAll("@@A", TASK_ID));
  let stage = "waiting";
  api.routes["GET " + STATUS_PATH] = () => reply(STATES[stage][0]);
  api.routes["GET " + REVIEWER_PATH] = () => reply(STATES[stage][1]);
  api.routes["GET " + TASK_PATH] = () => reply(STATES[stage][2]);
  api.routes["POST " + STATUS_PATH + "/chain/continue"] = () => { stage = "clicked"; return reply({ task_id: TASK_ID, chain: null }, 202); };
  api.routes["POST " + STATUS_PATH + "/chain/stop"] = () => { stage = "stopped"; return reply({}); };
  const seen = (root) => {
    const detail = byClass(root, "ns-executor-details");
    const parts = (node) => (node === detail || hasClass(node, "ns-review") ? "" : node.nodeType === 3 ? node.data
      : hasClass(node, "help-block") ? "" : node.childNodes.map(parts).join(" "));
    return { turn: byClass(root, "ns-track")?.textContent ?? null, red: Boolean(byClass(root, "ns-track-failed")),
      detail: byClass(root, "ns-track-detail")?.textContent ?? null, page: parts(root).replace(/\s+/g, " "),
      accept: Boolean(buttonNamed(root, __ACCEPT__)), stop: Boolean(buttonNamed(root, __STOP__)) };
  };
"""


def stopped_state(world, monkeypatch, percent: int) -> list:  # noqa: F811
    author, _script = chain_to_warning(world, monkeypatch, "applying", percent)
    world.services.review_chain.stop(author)
    wait_chain()
    stopped = snapshot(world, author)
    status = stopped[0]
    assert status["chain"]["stop"] == "stopped_by_person" and status["chain"]["quota_warning"] is None
    return stopped


@needs_node
@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("mode, lang", [("simple", "es"), ("advanced", "en")])
def test_the_authors_turn_waits_for_the_person_and_works_again_once_accepted(agy, monkeypatch, percent, mode, lang):  # noqa: F811
    states = real_states(agy, monkeypatch, percent)
    assert states["waiting"][0]["task"]["attempts"][-1]["outcome"] == ("failed" if percent == LAUNCH_FLOOR else "quota_exhausted")
    out = chat(STAGES.replace("__STATES__", json.dumps(json.dumps(states))) + r"""
      MODE = __MODE__;
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning");
      await pause(150);
      const waiting = seen(root);
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => stage === "clicked" && !buttonNamed(root, __ACCEPT__), 5000, "the step again");
      await pause(100);
      const clicked = seen(root);
      stage = "running";
      await advance(4000);
      await pause(150);
      console.log(JSON.stringify({ waiting, clicked, running: seen(root) }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)), lang)
    waiting = out["waiting"]
    assert waiting["turn"] == ANSWER[lang] and waiting["red"] is False and waiting["detail"] is None
    assert waiting["accept"] is True and waiting["stop"] is True
    for stage in ("waiting", "clicked", "running"):
        for false in (RUN_FAILED[lang], LIMIT[lang], texts(lang)["new_session.attempt.failed"]):
            assert false not in out[stage]["page"], (stage, false)
    for stage in ("clicked", "running"):
        assert out[stage]["turn"].startswith(WORKING[lang]) and out[stage]["red"] is False, out[stage]
        assert ANSWER[lang] not in out[stage]["page"]


@needs_node
@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_after_stop_the_turn_goes_back_to_the_normal_words(agy, monkeypatch, percent):  # noqa: F811
    stopped = stopped_state(agy, monkeypatch, percent)
    waiting = json.loads(json.dumps(stopped))                    # the same author, before «Stop»
    waiting[0]["task"].update(state="paused", status="paused")
    waiting[0]["chain"].update(step="waiting_person", stop="quota_warning", quota_warning={
        "step": "applying", "task_id": "@@A", "attempt_seq": waiting[0]["task"]["attempts"][-1]["seq"],
        "band": "launch_floor", "pause_seq": None, "executor_id": backend.AGY})
    out = chat(STAGES.replace("__STATES__", json.dumps(json.dumps({"waiting": waiting, "stopped": stopped}))) + r"""
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __STOP__)), 5000, "the warning");
      await pause(100);
      const waiting = seen(root);
      click(buttonNamed(root, __STOP__));
      await waitUntil(() => stage === "stopped" && !buttonNamed(root, __ACCEPT__), 5000, "the stop");
      await pause(150);
      console.log(JSON.stringify({ waiting, stopped: seen(root) }));
      render(null, root);
    """)
    assert out["waiting"]["turn"] == ANSWER["es"]
    assert out["stopped"]["turn"] == RUN_FAILED["es"] and ANSWER["es"] not in out["stopped"]["page"]


@needs_node
def test_only_the_refused_last_attempt_of_the_waiting_step_is_not_a_failure():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const warning = { step: "applying", task_id: "a", attempt_seq: 32, band: "launch_floor" };
      const waits = (extra = {}) => ({ step: "waiting_person", stop: "quota_warning", quota_warning: { ...warning, ...extra } });
      let notes = ["failure:quota", "not_started: quota under the pause floor"];
      const of = (chain, seq = 32, state = "paused", id = "a") => m.chainAttemptState(chain, id, seq === null ? null : { seq, notes }, state);
      console.log(JSON.stringify({ answer: of(waits()),
        failures: [of(waits(), 33), of(waits(), null), of(waits({ task_id: "b" })), of(waits({ step: "analyzing" })),
          of(waits({ step: "reviewing" })), of(waits({ attempt_seq: undefined }), undefined), of({ ...waits(), stop: "author_failed" }),
          of({ step: "waiting_person", stop: "quota", quota_warning: null }), of({ step: "stopped", stop: "stopped_by_person" }),
          of({ step: "applying", stop: null }, 32, "failed"), of({ step: "applying", stop: null }, 32, "cancelled"),
          of({ step: "analyzing", stop: null }), of(null), of(undefined)],
        goesOn: ["paused", "claimed", "running"].map((state) => of({ step: "applying", stop: null }, 32, state)),
        resumed: ["claimed", "running"].map((state) => of(waits(), 32, state)), ended: ["failed", "cancelled"].map((state) => of(waits(), 32, state)),
        real: [["failure:other"], ["not_started: plan limit reached"], [], undefined].map((value) => {
          notes = value;
          return of({ step: "applying", stop: null });
        }) }));
    """)
    assert out["answer"] == "answer" and set(out["failures"]) == {""} and out["goesOn"] == ["goes_on"] * 3
    assert out["resumed"] == ["goes_on"] * 2 and out["ended"] == [""] * 2
    assert out["real"] == [""] * 4                               # only an attempt the warning refused is excused
    source = (JS / "new-session-model.js").read_text(encoding="utf-8")
    assert re.findall(r'"([^"]+)"', re.search(r"QUOTA_REFUSAL_NOTES = \[(.*?)\]", source)[1]) == [
        review_chain._LAUNCH_FLOOR_NOTE, review_chain._PAUSE_FLOOR_NOTE]


@needs_node
def test_a_real_failure_of_the_changes_is_still_shown():
    out = chat(r"""
      threeApps();
      reviewBack("needs_changes");
      const failedStatus = () => {
        const status = statusNow();
        status.task = { ...status.task, state: "paused", status: "paused", attempt: 2, attempts: [...status.task.attempts,
          { seq: 40, attempt: 2, outcome: "failed", run_status: "failed", failure_kind: null, created_at: new Date().toISOString() }] };
        return status;
      };
      api.routes["GET " + STATUS_PATH] = () => reply(failedStatus());
      chain = chainOf({ step: "waiting_person", stop: "author_failed", round: 1, rounds: 2 });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(byClass(root, "ns-track")), 5000, "the turn");
      await pause(100);
      console.log(JSON.stringify({ turn: byClass(root, "ns-track").textContent, red: Boolean(byClass(root, "ns-track-failed")),
        detail: byClass(root, "ns-track-detail")?.textContent ?? null }));
      render(null, root);
    """)
    assert out["turn"] == RUN_FAILED["es"] and out["red"] is True and out["detail"]


CRASH = {"stdout": good_run(status="ERROR", error="the tool crashed"), "exit_code": 1}


@needs_node
@pytest.mark.parametrize("percent, end, stop", [
    (LAUNCH_FLOOR, "no_place", "quota_warning"), (PAUSE_FLOOR, "no_place", "quota_warning"),
    (LAUNCH_FLOOR, "crash", "author_failed"), (PAUSE_FLOOR, "crash", "author_failed"), (LAUNCH_FLOOR, "limit", "quota"),
    (LAUNCH_FLOOR, "crash_no_coordinator", "restart"), (LAUNCH_FLOOR, "crash_not_told", None)])
def test_the_turn_never_stays_working_when_the_accepted_changes_do_not_go_on(agy, monkeypatch, percent, end, stop):  # noqa: F811
    """The accepted step finds no free place (the chain asks again, ORQ-T75) or really fails: the turn says it, also when
    another process holds the chains or the chain never heard of that end and is still ``applying``."""
    world, chains, executors = agy, agy.services.review_chain, agy.services.executors
    author, _script = chain_to_warning(world, monkeypatch, "applying", percent)
    states = {"waiting": snapshot(world, author)}
    warning = chains.status(author)["quota_warning"]
    wrapped, go = executors.run_task, Event()

    def run(*args, **kwargs):
        assert go.wait(20)
        return wrapped(*args, **kwargs)

    def failing(_world, _percent, _verdict="ready"):
        world.fake_agy.set(usage={"stdout": backend.usage(0 if end == "limit" else percent)}, run=CRASH)

    monkeypatch.setattr(executors, "run_task", run)
    if end == "no_place":
        hold_place(world, "antigravity")
    else:
        monkeypatch.setattr(backend, "set_agy", failing)
    chains.continue_after_quota_warning(author, actor="user:operator", expected=expected_of(chains.status(author)))
    states["clicked"] = snapshot(world, author)                  # accepted, and the app has not started
    if end == "crash_no_coordinator":
        chains.close()
    if end == "crash_not_told":
        monkeypatch.setattr(chains, "_dispatch_end", lambda *_args: None)
    go.set()
    wait_chain()
    states["after"] = snapshot(world, author)
    status = chains.status(author)
    assert (status["step"], status["stop"]) == (("applying", None) if stop is None else ("waiting_person", stop))
    last = states["after"][0]["task"]["attempts"][-1]
    if end == "no_place":
        assert status["quota_warning"] == warning and warning["attempt_seq"] == last["seq"]      # the same attempt again
    else:
        assert last["seq"] > warning["attempt_seq"] and states["after"][0]["task"]["state"] == "paused"
    out = chat(STAGES.replace("__STATES__", json.dumps(json.dumps(states))) + r"""
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning");
      await pause(100);
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => stage === "clicked" && !buttonNamed(root, __ACCEPT__), 5000, "the step again");
      await pause(100);
      const clicked = seen(root);
      stage = "after";
      await advance(4000);
      await pause(150);
      console.log(JSON.stringify({ clicked, after: seen(root) }));
      render(null, root);
    """)
    assert out["clicked"]["turn"].startswith(WORKING["es"]) and out["clicked"]["red"] is False
    after = out["after"]
    assert not after["turn"].startswith(WORKING["es"])
    if end == "no_place":
        assert after["turn"] == ANSWER["es"] and after["red"] is False and after["accept"] is True
    else:
        assert after["red"] is True and ANSWER["es"] not in after["page"] and after["detail"]


@needs_node
def test_the_turn_works_when_the_refused_attempt_is_resumed_without_the_click(agy, monkeypatch):  # noqa: F811
    """Under 10 % the task is held: when the pause is lifted the app resumes it by itself, and nobody is asked then."""
    world, executors = agy, agy.services.executors
    author, _script = chain_to_warning(world, monkeypatch, "applying", PAUSE_FLOOR)
    states = {"waiting": snapshot(world, author)}
    executors.lift_pause(backend.AGY, actor="user:operator", reason="test")
    world.fake_agy.set(usage={"stdout": backend.usage(100)}, run={**backend.service_run(backend.result()), "sleep": 1.5})
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(executors.resume_due)
        deadline = time.monotonic() + 20
        while world.services.tasks.get_task(author)["state"] != "running":
            assert time.monotonic() < deadline and not job.done()
            time.sleep(0.02)
        states["resumed"] = snapshot(world, author)
        assert [item["task_id"] for item in job.result(timeout=30)["resumed"]] == [author]
    wait_chain()
    assert states["resumed"][0]["chain"]["stop"] == "quota_warning" and states["resumed"][0]["task"]["state"] == "running"
    out = chat(STAGES.replace("__STATES__", json.dumps(json.dumps(states))) + r"""
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning");
      await pause(100);
      const waiting = seen(root);
      stage = "resumed";
      await advance(4000);
      await pause(150);
      console.log(JSON.stringify({ waiting, resumed: seen(root) }));
      render(null, root);
    """)
    assert out["waiting"]["turn"] == ANSWER["es"]
    assert out["resumed"]["turn"].startswith(WORKING["es"]) and out["resumed"]["red"] is False


# --- D9: the card «Context in this chat» ------------------------------------------------------------------------------

@needs_node
def test_the_card_waits_at_the_step_of_the_warning_and_the_next_ones_are_planned():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      setLanguage("en");
      const chain = (step, extra = {}) => ({ plan: { reviewer: { executor_id: "copilot_cli" }, author: { executor_id: "codex_cli" }, analyze: true },
        step: "waiting_person", stop: "quota_warning", round: 0, rounds: 2, reviewer_task_id: "r-1", analysis_task_id: null, analysis_result: null,
        quota_warning: { step, task_id: "x", attempt_seq: 2, band: "launch_floor" }, ...extra });
      const card = (task, review, facts) => Object.fromEntries(m.chatContext({ appId: "codex_cli", appName: "Codex", nameOf: (id) => id,
        task: { state: task }, review: review && { task_id: "r-1", executor_id: "copilot_cli", state: review }, chain: facts })
        .rows.flatMap((row) => row.roles.map((item) => [item.role, item.state])));
      const other = (stop) => card("submitted", "paused", chain("reviewing", { stop, quota_warning: null }));
      console.log(JSON.stringify({ reviewing: card("submitted", "paused", chain("reviewing")),
        refusedReview: card("submitted", "claimed", chain("reviewing")),
        secondReview: card("submitted", "submitted", chain("reviewing", { round: 1, reviewer_task_id: "r-2" })),
        analyzing: card("submitted", "submitted", chain("analyzing", { analysis_task_id: "a-1" })),
        applying: card("paused", "submitted", chain("applying", { round: 1 })),
        others: ["quota", "author_failed", "stopped_by_person", "restart"].map(other) }));
    """)
    assert out["reviewing"] == out["refusedReview"] == out["secondReview"] == {"work": "done", "review": "waiting", "analysis": "planned"}
    assert out["analyzing"] == {"work": "done", "review": "done", "analysis": "waiting"}
    assert out["applying"] == {"work": "waiting", "review": "planned", "analysis": "planned"}
    assert out["others"] == [{"work": "done", "review": "stopped", "analysis": "stopped"}] * 4      # the other stops do not change


@needs_node
def test_the_open_card_says_waiting_and_goes_back_after_accept_or_stop():
    out = chat(CARD + r"""
      threeApps();
      pausedReviewer();
      chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 0, rounds: 2, quota_warning: warningOf("launch_floor") });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)), 5000, "the warning");
      await ctxOpen(root, 2);
      const waiting = ctxRows(root).join(" | ");
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => !buttonNamed(root, __ACCEPT__), 5000, "the step again");
      await pause(100);
      const going = ctxRows(root).join(" | ");
      chain = { ...chain, step: "stopped", stop: "stopped_by_person", quota_warning: null };
      review = { ...review, state: "cancelled" };
      await advance(4000);
      await waitUntil(() => ctxRows(root).join().includes("se detuvo"), 5000, "the stop in the card");
      console.log(JSON.stringify({ waiting, going, stopped: ctxRows(root).join(" | ") }));
      render(null, root);
    """)
    assert "Revisión: en espera" in out["waiting"] and "Análisis: pendiente" in out["waiting"] and "se detuvo" not in out["waiting"]
    assert "Revisión: en curso" in out["going"] and "en espera" not in out["going"]
    assert "Revisión: se detuvo" in out["stopped"] and "Análisis: se detuvo" in out["stopped"]


# --- the texts --------------------------------------------------------------------------------------------------------

def test_the_new_texts_are_in_both_languages_next_to_their_neighbours_and_the_guide_says_the_same():
    both = {lang: texts(lang) for lang in ("en", "es")}
    assert list(both["en"]) == list(both["es"])
    for lang, words in both.items():
        keys = list(words)
        assert words["new_session.chain_confirm_folder_removed"] == REMOVED[lang]
        assert words["new_session.track_answer"] == ANSWER[lang]
        assert keys[keys.index("new_session.chain_confirm_folder_failed") + 1] == "new_session.chain_confirm_folder_removed"
        assert keys[keys.index("new_session.track_approval") + 1] == "new_session.track_answer"
        for text in (REMOVED[lang], ANSWER[lang]):
            assert not re.search(r"quota_warning|applying|attempt|_cli\b", text)
    guide = (STATIC_DIR.parents[2] / "docs" / "GUI.md").read_text(encoding="utf-8")
    assert "or it is no longer in the list), the box says" not in guide
    assert "the folder is no longer in your list" in guide and "«Waiting for your answer»" in guide

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T71: no screen accepts a work that is being reviewed, and «Stop» is for the review of now.

The server refuses to accept the author of a review chain that works or waits for the answer to a quota warning, from the
chat, «Tasks» or a project; a chain that stopped or ended blocks nothing, and «Stop» always opens the way. The chat reads
where the review is before it accepts, its «Stop» waits for the review just sent and not for the one before it, and the
acceptance of a warning says which warning was on the screen. The sentences say how far accepting reaches and, when
something was refused, why. The apps are fakes: no real CLI is started and no quota is spent."""
from __future__ import annotations

import json
import re
import threading

import pytest

from multiagent.services.review_chain import _STATE, ReviewChainServices
from multiagent.services.review_requests import review_task_id
from test_gui_executor_launch import post_launch
from test_gui_project import env, make_project  # noqa: F401  (the fixture is used by name)
from test_orq_t71b import GUI_LAUNCH, REVIEW_MODEL, decide, make_author, world  # noqa: F401
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain, chain_to_warning  # noqa: F401
from test_sec_t14 import seen_of
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t68 import live, live_chat, needs_node, slow_chat  # noqa: F401
from tests.test_gui_executor_chat_tracking import REF

WARNING = {"step": "reviewing", "task_id": "", "attempt_seq": 1, "band": "launch_floor", "pause_seq": None,
           "executor_id": "antigravity_cli"}
STOPS = sorted({key.removeprefix("new_session.chain_stop.") for key in texts("en") if key.startswith("new_session.chain_stop.")}
               & set("sensitive_path quota permission out_of_plan no_read_only restart start_refused no_free_place reviewer_blocked "
                     "reviewer_failed reviewer_unknown author_blocked author_failed author_questions stopped_by_person failed".split()))
# Every place of a chain that works or waits for the person's answer to a warning, and every other one.
OPEN = [("reviewing", None), ("analyzing", None), ("applying", None), ("waiting_person", "quota_warning")]
CLOSED = [("waiting_person", None), *(("stopped" if stop == "stopped_by_person" else "waiting_person", stop) for stop in STOPS)]


def chain_at(services, author: str, step: str, stop: str | None, *, started: bool = False) -> None:
    """A chain of ``author`` saved by the service and moved to that place; nothing is launched."""
    chain = services.review_chain
    task = services.tasks.get_task(author)
    reviewer = review_task_id(author, task["attempt"])
    chain.plan(author, reviewer, "copilot_cli", REVIEW_MODEL, actor="user:operator")
    if started or stop == "quota_warning":
        services.review_requests.request_review(author, actor="user:operator")
    if started:                                   # a reviewer marked as running whose program is gone
        for action in ("claim", "start"):
            services.tasks.transition(reviewer, action, actor="user:operator")
    if stop == "stopped_by_person":
        chain.stop(author)
    elif (step, stop) != ("reviewing", None):
        chain._write(author, _STATE, {"step": step, "stop": stop, "detail": None, "quota_warning":
                                      {**WARNING, "task_id": reviewer} if stop == "quota_warning" else None})
    status = chain.status(author)
    assert (status["step"], status["stop"]) == (step, stop), status


def accept(world, task_id: str, action: str = "accept", **values):
    body = {"action": action, "expected_revision": world.services.tasks.get_task(task_id)["revision"], **values}
    return world.client.post(f"/gui/api/tasks/{task_id}/review", headers=world.auth, json=body)


def trace(services, task_id: str) -> tuple:
    return services.tasks.get_task(task_id), services.review_chain.status(task_id), len(services.tasks.events(task_id=task_id))


# --------------------------------------------------------------------------- 1: the server

@pytest.mark.parametrize("step, stop", OPEN)
def test_a_work_being_reviewed_is_not_accepted_and_nothing_changes(world, step, stop):
    author = make_author(world)
    chain_at(world.services, author, step, stop)
    before = trace(world.services, author)
    response = accept(world, author)
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "review_in_progress" and detail["details"] == {"task_id": author, "step": step, "stop": stop}
    assert trace(world.services, author) == before
    assert world.client.post(f"{GUI_LAUNCH}/{author}/chain/stop", json={}, headers=world.auth).status_code == 200
    assert accept(world, author).status_code == 200                     # «Stop» opens the way
    assert world.services.tasks.get_task(author)["state"] == "accepted"


@pytest.mark.parametrize("step, stop", CLOSED)
def test_a_chain_that_ended_or_stopped_blocks_nothing(world, step, stop):
    author = make_author(world)
    chain_at(world.services, author, step, stop)
    response = accept(world, author)
    assert response.status_code == 200, response.text
    assert world.services.tasks.get_task(author)["state"] == "accepted"


def test_the_table_has_every_stop_of_the_chain():
    out = run_model("const m = await import(__MODEL__); console.log(JSON.stringify(m.CHAIN_STOP_REASONS));")
    assert sorted(set(out) - {"quota_warning"}) == STOPS


def test_a_task_without_a_chain_is_accepted_as_before(world):
    author = make_author(world)
    assert accept(world, author).status_code == 200


@pytest.mark.parametrize("step, stop", OPEN)
def test_asking_for_changes_stays_as_it_was(world, step, stop):
    author = make_author(world)
    chain_at(world.services, author, step, stop)
    response = accept(world, author, "request_changes", cause="Fix the footer")
    assert response.status_code == 200, response.text
    assert world.services.tasks.get_task(author)["state"] == "needs_changes"


def test_a_reviewer_left_running_by_a_closed_program_blocks_only_until_stop(world):
    author = make_author(world)
    chain_at(world.services, author, "reviewing", None, started=True)
    assert accept(world, author).status_code == 409
    stopped = world.client.post(f"{GUI_LAUNCH}/{author}/chain/stop", json={}, headers=world.auth)
    assert stopped.status_code == 200 and stopped.json()["running_elsewhere"] is True
    assert accept(world, author).status_code == 200


@pytest.mark.parametrize("saved", ["{", "{}", "null"])
def test_a_chain_whose_rows_cannot_be_read_does_not_hold_the_work(world, saved):
    """Nothing goes on from it and «Stop» could not open the way, so the person can still accept from «Tasks»."""
    author = make_author(world)
    chain_at(world.services, author, "reviewing", None)
    with world.services.tasks.store.db.connect() as conn:
        conn.execute("UPDATE team_events SET payload_json=? WHERE task_id=? AND type='review_chain.planned'", (saved, author))
        conn.commit()
    assert accept(world, author).status_code == 200
    assert world.services.tasks.get_task(author)["state"] == "accepted"


def test_the_decision_after_the_review_stays_as_it_was(world):
    author = make_author(world)
    assert ask_chain(world, author, "copilot_cli", REVIEW_MODEL).status_code in (200, 202)
    assert world.services.review_chain.status(author)["step"] == "waiting_person"
    assert decide(world, author).status_code == 200
    assert world.services.tasks.get_task(author)["state"] == "accepted"


def test_accepting_and_confirming_a_review_at_once_never_leaves_an_accepted_work_under_review(world, monkeypatch):
    """The check and the acceptance are one step for the chain: a review confirmed in between waits, and is refused."""
    author = make_author(world)
    chain = world.services.review_chain
    checked, planned, answers = threading.Event(), threading.Event(), []
    real = ReviewChainServices.open_chain

    def open_chain(self, author_id):
        found = real(self, author_id)
        checked.set()
        planned.wait(0.6)                         # the other request tries to save its plan meanwhile
        return found

    monkeypatch.setattr(ReviewChainServices, "open_chain", open_chain)
    job = threading.Thread(target=lambda: answers.append(accept(world, author)))
    job.start()
    assert checked.wait(10)
    try:
        chain.plan(author, f"{author}-review-1", "copilot_cli", REVIEW_MODEL, actor="user:operator")
        saved = True
    except Exception as error:  # noqa: BLE001
        saved = False
        assert error.details["reason"] == "author_not_submitted"
    planned.set()
    job.join(20)
    assert answers[0].status_code == 200 and saved is False and chain.status(author) is None


@pytest.mark.parametrize("step, stop", [*OPEN, ("waiting_person", None), ("stopped", "stopped_by_person")])
def test_the_project_screen_has_the_same_rule(env, step, stop):
    make_project(env)
    task_id, services = "snt-INV-T01", env.services
    chain_at(services, task_id, step, stop)
    before = trace(services, task_id)
    path, headers = f"/gui/api/projects/snt/tasks/{task_id}/review", {"Authorization": f"Bearer {env.token}"}
    body = {"action": "accept", "expected_revision": before[0]["revision"]}
    response = env.client.post(path, headers=headers, json=body)
    if (step, stop) not in OPEN:
        assert response.status_code == 200, response.text
        return
    assert response.status_code == 409 and response.json()["detail"]["code"] == "review_in_progress", response.text
    assert trace(services, task_id) == before
    changes = env.client.post(path, headers=headers, json={**body, "action": "request_changes", "cause": "Again"})
    assert changes.status_code == 200, changes.text


# --------------------------------------------------------------------------- 1: the chat

@needs_node
def test_on_the_real_server_another_tab_does_not_accept_the_work_under_review(agy, live, tmp_path):
    """The other tab opened before the review: it still offers the plain «yes»."""
    server = live()
    server.hold(tmp_path / "hold")
    out = live_chat(server, r"""
      const other = await open({ lang: "es" });
      await waitGhost(other, "Sí, lo acepto");
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await ready(root);
      click(confirmButton(root));
      await waitServer((status) => status.review?.state === "running", "the reviewer runs");
      const error = () => byClass(other, "ns-accept-error")?.textContent ?? null;
      await say(other, "Sí, lo acepto");
      await waitPage(() => Boolean(error()), "why nothing was accepted");
      await waitPage(() => Boolean(buttonNamed(other, "Detener")), "the review, on the other tab");
      const status = await serverStatus();
      const refused = { state: status.task.state, step: status.chain.step, error: error(), accepts: plainPosts().length,
        line: line(other)?.textContent ?? null, ghost: ghost(other) };
      click(buttonNamed(other, "Detener"));
      await waitPage(() => Boolean(buttonNamed(other, "Sí, detener")), "the question");
      click(buttonNamed(other, "Sí, detener"));
      await waitServer((now) => now.chain?.stop === "stopped_by_person", "the stop");
      await waitGhost(other, "Sí, lo acepto");
      const opened = { error: error() };
      await say(other, "Sí, lo acepto");
      await waitServer((now) => now.task.state === "accepted", "the acceptance");
      release();
      await pause(300);
      console.log(JSON.stringify({ refused, opened, accepts: plainPosts().map((call) => call.status) }));
      render(null, root);
      render(null, other);
    """, tmp_path)
    refused = out["refused"]
    assert refused["state"] == "submitted" and refused["step"] == "reviewing" and refused["accepts"] == 0
    assert refused["error"] == texts("es")["new_session.accept_in_review"]
    assert refused["line"].startswith("Antigravity (agy) está revisando…") and refused["ghost"] != "Sí, lo acepto"
    assert out["opened"]["error"] is None and out["accepts"] == [200]


STATES = {"running": 'chainOf({ step: "analyzing" })',
          "warning": 'chainOf({ step: "waiting_person", stop: "quota_warning", quota_warning: warningOf("launch_floor") })'}


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize("late", [False, True], ids=["read_before", "server_409"])
def test_a_yes_that_meets_an_open_review_sends_nothing_or_says_why(state, late, lang):
    """`late`: the review starts between the read and the POST, so the server's 409 is what stops it."""
    out = slow_chat(r"""
      twoApps();
      const YES = __LANG__ === "es" ? "Sí, lo acepto" : "Yes, I accept it";
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, YES);
      const start = () => { reviewerState = "running"; review = { ...reviewOf(), state: "running" }; chain = __CHAIN__; };
      api.routes["POST " + TASK_PATH + "/review"] = () => {
        start();
        return reply({ detail: { code: "review_in_progress", message: "Raw server words", details: { task_id: TASK_ID, step: chain.step, stop: chain.stop } } }, 409);
      };
      if (!__LATE__) start();
      await say(root, YES);
      const error = () => byClass(root, "ns-accept-error")?.textContent ?? null;
      await waitUntil(() => Boolean(error()), 5000, "the reason");
      await waitUntil(() => Boolean(buttonNamed(root, __STOP__)), 5000, "Stop");
      await pause(60);
      const shown = { error: error(), posts: plainPosts().length, ghost: ghost(root) === YES, state: author.state };
      chain = { ...chain, step: "stopped", stop: "stopped_by_person", quota_warning: null };
      reviewerState = "cancelled";
      review = { ...review, state: "cancelled" };
      if (__STATE__ === "warning") click(buttonNamed(root, __STOP__)); else await advance(4000);
      await waitGhost(root, YES);
      await pause(60);
      console.log(JSON.stringify({ shown, after: error() }));
      render(null, root);
    """.replace("__LATE__", json.dumps(late)).replace("__CHAIN__", STATES[state]).replace("__STATE__", json.dumps(state)), lang)
    assert out["shown"] == {"error": texts(lang)["new_session.accept_in_review"], "posts": int(late), "ghost": False,
                            "state": "submitted"}
    assert out["after"] is None                                          # the review is over: the sentence goes


@needs_node
def test_a_status_that_cannot_be_read_accepts_nothing_and_a_refusal_already_over_says_look_again():
    out = slow_chat(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      const good = api.routes["GET " + STATUS_PATH];
      const error = () => byClass(root, "ns-accept-error")?.textContent ?? null;
      api.routes["GET " + STATUS_PATH] = () => reply({ detail: { code: "internal", message: "Broken", details: {} } }, 500);
      await say(root, "Sí, lo acepto");
      await waitUntil(() => Boolean(error()), 5000, "the failed read");
      const failed = { posts: plainPosts().length, state: author.state };
      api.routes["GET " + STATUS_PATH] = good;
      const accepts = api.routes["POST " + TASK_PATH + "/review"];
      api.routes["POST " + TASK_PATH + "/review"] = () => reply({ detail: { code: "review_in_progress", message: "Raw", details: {} } }, 409);
      await say(root, "Sí, lo acepto");
      await waitUntil(() => plainPosts().length === 1 && error() && !/Broken/.test(error()), 5000, "the refusal");
      await pause(60);
      const over = error();
      api.routes["POST " + TASK_PATH + "/review"] = accepts;
      await say(root, "Sí, lo acepto");
      await waitUntil(() => author.state === "accepted", 5000, "the acceptance");
      console.log(JSON.stringify({ failed, over }));
      render(null, root);
    """)
    assert out["failed"] == {"posts": 0, "state": "submitted"}
    assert out["over"] == texts("es")["new_session.accept_conflict"]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_reviewer_that_still_says_running_does_not_hide_accept_once_its_chain_stopped(mode):
    """Its program was closed: «Stop» ends the chain and nobody ends the reviewer."""
    out = slow_chat(r"""
      twoApps();
      MODE = __MODE__;
      reviewerState = "running";
      review = { ...reviewOf(), state: "running" };
      chain = chainOf();
      const root = await open({ lang: "es" });
      const offered = () => (MODE === "simple" ? ghost(root) === "Sí, lo acepto" : Boolean(buttonNamed(root, "Dar por bueno")));
      await waitUntil(() => Boolean(buttonNamed(root, "Detener")), 5000, "Stop");
      const before = offered();
      click(buttonNamed(root, "Detener"));
      await waitUntil(() => Boolean(buttonNamed(root, "Sí, detener")), 5000, "the question");
      click(buttonNamed(root, "Sí, detener"));
      await waitUntil(offered, 5000, "the plain accept");
      if (MODE === "simple") await say(root, "Sí, lo acepto");
      else {
        click(buttonNamed(root, "Dar por bueno"));
        await waitUntil(() => Boolean(buttonNamed(root, "Sí, dar por bueno")), 5000, "the question");
        click(buttonNamed(root, "Sí, dar por bueno"));
      }
      await waitUntil(() => author.state === "accepted", 5000, "the acceptance");
      console.log(JSON.stringify({ before, posts: plainPosts().length, reviewer: reviewerState }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out == {"before": False, "posts": 1, "reviewer": "running"}


@needs_node
def test_on_the_real_server_the_review_of_an_earlier_attempt_decides_nothing_about_the_new_result(agy, monkeypatch, live, tmp_path):
    """After the review the person asks something else and the app answers: the new result has no review of its own, so its
    decision is the plain one (the route of the review's decision would refuse it for ever)."""
    server = live()
    Script(agy, monkeypatch, verdicts={"review": ["needs_changes"]})
    author = "gui-executor-" + REF
    assert ask_chain(agy, author).status_code in (200, 202)
    more = post_launch(agy, {"task": "And the footer?", "executor_id": "", "confirmed": True, "follow_up_of": author})
    assert more.status_code in (200, 202), more.text
    wait_chain()
    task = agy.services.tasks.get_task(author)
    assert (task["state"], task["attempt"]) == ("submitted", 2), task
    assert decide(agy, author).status_code == 409
    out = live_chat(server, r"""
      const root = await open({ lang: "es" });
      await waitPage(() => ghost(root) === "Sí, lo acepto" && !box(root).disabled, "the plain yes");
      await pause(300);
      await say(root, "Sí, lo acepto");
      await waitPage(() => plainPosts().length + decisionPosts().length > 0, "the acceptance");
      await pause(500);
      console.log(JSON.stringify({ state: (await serverStatus()).task.state, plain: plainPosts().map((call) => call.status),
        decisions: decisionPosts().map((call) => call.status) }));
      render(null, root);
    """, tmp_path)
    assert out == {"state": "accepted", "plain": [200], "decisions": []}


@needs_node
def test_a_review_of_an_older_attempt_offers_a_new_review_and_the_plain_accept():
    out = slow_chat(r"""
      twoApps();
      author.attempt = 2;
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", stop: "sensitive_path", round: 1, rounds: 1, detail: ".github/workflows/ci.yml" });
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await pause(100);
      const old = { prompt: Boolean(byClass(root, "ns-decision-prompt")), row: chainRow(root)?.textContent ?? null };
      render(null, root);
      author.attempt = 1;
      const same = await open({ lang: "es" });
      await waitGhost(same, "Aplica lo recomendado");       // the same attempt: that review decides
      console.log(JSON.stringify({ old, same: Boolean(byClass(same, "ns-decision-prompt")) }));
      render(null, same);
    """)
    assert out["old"]["prompt"] is False and ".github/workflows/ci.yml" in out["old"]["row"]
    assert out["same"] is True


@needs_node
@pytest.mark.parametrize("state", ["running", "submitted"])
def test_a_review_of_the_attempt_of_now_is_never_taken_as_an_old_one(state):
    """An earlier chain ended, the work went on, and the review of the new attempt was asked for without a chain (the command
    line): the chain still names its own reviewer, but the server has a newer one, and that one decides."""
    out = slow_chat(r"""
      twoApps();
      author.attempt = 2;
      reviewBack("needs_changes");
      review = { ...review, task_id: REVIEWER.replace(/1$/, "2"), state: __STATE__, verdict: null };
      chain = chainOf({ step: "waiting_person" });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(byClass(root, "ns-decision-prompt")), 5000, "the decision of the review");
      await waitGhost(root, "Aplica lo recomendado");
      await pause(100);
      console.log(JSON.stringify({ ghost: ghost(root), offer: (byClass(root, "ns-accept-offer")?.textContent ?? "").includes("aceptas") }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    assert out == {"ghost": "Aplica lo recomendado", "offer": False}


@needs_node
def test_a_reviewer_that_delivers_after_its_chain_stopped_leaves_one_decision():
    """It went on in another process: once its result is read, the plain question goes and only the decision stays."""
    out = slow_chat(r"""
      twoApps();
      reviewerState = "running";
      review = { ...reviewOf(), state: "running" };
      chain = chainOf({ step: "stopped", stop: "stopped_by_person" });
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      reviewerState = "submitted";
      await advance(4000);
      await waitUntil(() => Boolean(byClass(root, "ns-decision-prompt")), 5000, "the decision");
      await pause(100);
      console.log(JSON.stringify({ offer: (byClass(root, "ns-accept-offer")?.textContent ?? "").includes("aceptas") }));
      render(null, root);
    """)
    assert out == {"offer": False}


@needs_node
def test_the_tasks_screen_says_the_refusal_as_a_sentence():
    """Another screen where a person accepts: the new 409 is a sentence of its own, never its code."""
    out = run_model(r"""
      const { setLanguage } = await import(__I18N__);
      const { ApiError } = await import(new URL("api.js", __MODEL__));
      await import(new URL("../extensions/tasks/i18n.js", __MODEL__));
      const tasks = await import(new URL("../extensions/tasks/model.js", __MODEL__));
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = tasks.failureText(new ApiError({ status: 409, code: "review_in_progress", message: "Raw server words",
          details: { task_id: "t", step: "reviewing", stop: null } }), "ext.tasks.error.save");
      }
      console.log(JSON.stringify(result));
    """)
    for text in out.values():
        assert text and "review_in_progress" not in text and "Raw server words" not in text, text


# --------------------------------------------------------------------------- 2: «Stop» is for the review of now

@needs_node
@pytest.mark.parametrize("identity", ["plan_ref", "confirmed_at"])
def test_stop_waits_for_the_second_review_when_the_server_still_answers_about_the_first(identity):
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      const planned = (number, extra = {}) => {
        const made = chainOf(extra);
        return __ID__ === "plan_ref" ? { ...made, plan_ref: number } : { ...made, plan: { ...made.plan, confirmed_at: "2026-12-22T20:00:0" + number } };
      };
      review = { task_id: REVIEWER, state: "cancelled", executor_id: "copilot_cli", verdict: null };
      reviewerState = "cancelled";
      chain = planned(1, { step: "stopped", stop: "stopped_by_person" });
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await waitUntil(() => Boolean(buttonNamed(root, "Detener")), 5000, "Stop");
      click(buttonNamed(root, "Detener"));
      await waitUntil(() => Boolean(buttonNamed(root, "Sí, detener")), 5000, "the question");
      click(buttonNamed(root, "Sí, detener"));
      await waitUntil(() => stopPosts().length === 1, 5000, "the first stop");
      await pause(60);
      const waiting = { stops: stopPosts().length, chain: chain.stop };
      startsChain()({ rounds: 0 });              // the server saves the new plan a moment later (ORQ-T76)
      chain = planned(2);
      await waitUntil(() => chain.stop === "stopped_by_person", 5000, "the stop of the second review");
      reviewerState = "cancelled";
      review = { ...review, state: "cancelled" };
      await waitUntil(() => chainRow(root)?.textContent.startsWith("Se detuvo."), 5000, "the stopped line");
      const stops = stopPosts().length;
      const seen = seesReview(root);             // the POST is still open, and the chain of now is already stopped
      answers = () => reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "cancelled" }, status: reviewerStatus(), limit: null });
      hold.open();
      await pause(700);
      console.log(JSON.stringify({ waiting, stops, later: stopPosts().length, seen, ended: seesReview(root), launches: approvedPosts().length }));
      render(null, root);
    """.replace("__ID__", json.dumps(identity)))
    assert out["waiting"]["stops"] == 1
    assert out["stops"] >= 2 and out["later"] == out["stops"]            # it stops asking once the second one is stopped
    assert out["seen"]["line"] is None and out["seen"]["stop"] is False
    assert out["ended"]["error"] is None and out["launches"] == 1


@needs_node
def test_stop_ends_when_the_send_ends_even_if_no_new_review_was_saved():
    """The send is refused in the end: the last answer about the earlier review is taken, and nothing loops."""
    out = slow_chat(r"""
      twoApps();
      hold = gated();
      review = { task_id: REVIEWER, state: "cancelled", executor_id: "copilot_cli", verdict: null };
      reviewerState = "cancelled";
      chain = { ...chainOf({ step: "stopped", stop: "stopped_by_person" }), plan_ref: 7 };
      answers = () => reply({ detail: { code: "invalid_state", message: "No", details: { reason: "author_not_submitted" } } }, 409);
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await confirmTyped(root, "que lo revise Copilot", "Confirmar");
      click(confirmButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      await waitUntil(() => Boolean(buttonNamed(root, "Detener")), 5000, "Stop");
      click(buttonNamed(root, "Detener"));
      await waitUntil(() => Boolean(buttonNamed(root, "Sí, detener")), 5000, "the question");
      click(buttonNamed(root, "Sí, detener"));
      await waitUntil(() => stopPosts().length >= 1, 5000, "the stop");
      hold.open();
      await pause(800);
      const stops = stopPosts().length;
      await pause(800);
      console.log(JSON.stringify({ quiet: stopPosts().length === stops, stop: Boolean(buttonNamed(root, "Detener")), ghost: ghost(root) }));
      render(null, root);
    """)
    assert out == {"quiet": True, "stop": False, "ghost": "Sí, lo acepto"}


# --------------------------------------------------------------------------- 3: the warning that was seen

@needs_node
@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
def test_on_the_real_server_accepting_sends_the_warning_on_the_screen(agy, monkeypatch, live, tmp_path, percent):
    server = live()
    author = "gui-executor-" + REF
    Script(agy, monkeypatch, quota={"review": [percent, percent]})
    ask_chain(agy, author)
    seen = seen_of(agy, author)
    out = live_chat(server, r"""
      const root = await open({ lang: "es" });
      await waitPage(() => buttonNamed(root, "Aceptar el aviso y seguir")?.disabled === false, "the warning");
      click(buttonNamed(root, "Aceptar el aviso y seguir"));
      await waitServer((status) => status.chain?.step === "waiting_person" && !status.chain.stop, "the chain ends");
      console.log(JSON.stringify(continuePosts().map((call) => ({ status: call.status, seen: call.body.seen, click: Boolean(call.body.approval_id) }))));
      render(null, root);
    """, tmp_path)
    assert out == [{"status": 409, "seen": seen, "click": False}, {"status": 202, "seen": seen, "click": True}]
    assert seen["remaining_percent"] == percent


@needs_node
def test_a_warning_that_changed_its_percent_uses_the_existing_sentence_and_the_screen_ones_travel():
    out = slow_chat(r"""
      threeApps();
      pausedReviewer();
      const at = (left) => chainOf({ step: "waiting_person", stop: "quota_warning", round: 1, rounds: 2,
        quota_warning: warningOf("pause_floor"), quota_remaining_percent: left });
      chain = at(8);
      const goes = api.routes["POST " + STATUS_PATH + "/chain/continue"];
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = (body) => (body.seen?.remaining_percent !== chain.quota_remaining_percent
        ? reply({ detail: { code: "chain_step_changed", message: "Raw", details: { stop: chain.stop } } }, 409) : goes(body));
      const root = await open({ lang: "es" });
      await waitUntil(() => buttonNamed(root, __ACCEPT__)?.disabled === false, 5000, "the warning");
      chain = at(5);                                     // the same warning by every other field
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => continuePosts().length === 1, 5000, "the refused answer");
      await waitUntil(() => alerts(root).length > 0 && buttonNamed(root, __ACCEPT__)?.disabled === false, 5000, "the sentence");
      const said = alerts(root);
      click(buttonNamed(root, __ACCEPT__));              // now the screen shows the one of now
      await waitUntil(() => continuePosts().length === 3, 5000, "the accepted warning");
      console.log(JSON.stringify({ said, seen: continuePosts().map((call) => call.body.seen) }));
      render(null, root);
    """)
    assert out["said"] == [texts("es")["new_session.chain_quota_changed"]]
    first = {"task_id": f"gui-executor-{REF}-review-1", "attempt_seq": 2, "pause_seq": 4, "round": 1, "remaining_percent": 8}
    assert out["seen"] == [first, {**first, "remaining_percent": 5}, {**first, "remaining_percent": 5}]


# --------------------------------------------------------------------------- 4: how far accepting reaches

GAPS = [("gemini", "claude-sonnet-5-5-high", 3.0), ("gemini", "claude-sonnet-5-5-high", None), ("claude_gpt", "gemini-3-pro", 12.5),
        ("claude_gpt", "gemini-3-pro", None), ("gemini", None, 4.0), ("claude_gpt", None, None), (None, "gemini-3-pro", None)]


@needs_node
def test_a_stop_for_the_other_quota_says_so_with_the_words_the_server_really_writes(world, monkeypatch):
    """The reason travels only as an English sentence of ``_quota_gap``: every branch of it is read here, so a change of
    its words fails this test instead of silently losing the cause."""
    chain, details = world.services.review_chain, []
    for accepted, model, left in GAPS:
        monkeypatch.setattr(chain, "_other_quota_left", lambda *_args, value=left: value)
        details.append(chain._quota_gap(accepted, "antigravity_cli", model))
    assert all(details)
    out = run_model(r"""
      const m = await import(new URL("new-session.js", __MODEL__));
      const { setLanguage } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = __DETAILS__.map((detail) => m.chainReachLine({ step: "waiting_person", stop: "quota", detail, round: 1, rounds: 1 },
          { author: "Codex", unreviewed: detail === __DETAILS__[0] }).text);
      }
      console.log(JSON.stringify(result));
    """.replace("__DETAILS__", json.dumps([*details, None, "Author routing changed."])))
    names = {"es": {"gemini": "Gemini", "claude_gpt": "Claude y GPT"}, "en": {"gemini": "Gemini", "claude_gpt": "Claude and GPT"}}
    for lang in ("es", "en"):
        words, lines = texts(lang), out[lang]
        for (accepted, model, left), line in zip(GAPS, lines):
            assert not line.startswith(words["new_session.chain_stop.quota"]) and "Antigravity (agy)" in line, line
            assert "claude_gpt" not in line and "«gemini»" not in line and "_" not in line and "{" not in line, line
            if accepted:
                assert names[lang][accepted] in line, line
                other = names[lang]["claude_gpt" if accepted == "gemini" else "gemini"]
                assert (other in line) is bool(model), line
            assert (left is not None and accepted is not None) is (f"{left:g} %" in line if left is not None else False), line
        assert words["new_session.chain_stop.quota_unreviewed"].replace("{author}", "Codex") in lines[0]
        assert lines[-2:] == [words["new_session.chain_stop.quota"]] * 2          # any other limit keeps its words


@pytest.mark.parametrize("lang, quotas", [("es", "(Gemini, o Claude y GPT)"), ("en", "(Gemini, or Claude and GPT)")])
def test_the_sentences_about_the_whole_review_name_the_quota_they_cover(lang, quotas):
    for key in ("chain_quota_whole_chain", "chain_quota_accepted", "chain_quota_scope_note"):
        assert quotas in texts(lang)["new_session." + key], key


# --------------------------------------------------------------------------- 5: sentences with their cause

@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_accepting_a_warning_says_why_it_was_refused(lang):
    out = slow_chat(r"""
      threeApps();
      pausedReviewer();
      chain = chainOf({ step: "waiting_person", stop: "quota_warning", round: 1, rounds: 2, quota_warning: warningOf("launch_floor") });
      let refusal = null;
      api.routes["POST " + STATUS_PATH + "/chain/continue"] = () => reply({ detail: { message: "Raw server words", ...refusal } }, 409);
      const root = await open({ lang: __LANG__ });
      const said = [];
      for (refusal of [{ code: "chain_coordinator_busy", details: {} }, { code: "invalid_state", details: { reason: "folder_unavailable" } }]) {
        await waitUntil(() => buttonNamed(root, __ACCEPT__)?.disabled === false, 5000, "the warning");
        click(buttonNamed(root, __ACCEPT__));
        await waitUntil(() => alerts(root).length === 1 && alerts(root)[0] !== said[0] && buttonNamed(root, __ACCEPT__)?.disabled === false, 5000, "the reason");
        said.push(alerts(root)[0]);
      }
      console.log(JSON.stringify({ said, stop: Boolean(buttonNamed(root, __STOP__)) }));
      render(null, root);
    """, lang)
    words = texts(lang)
    assert out["said"] == [words["new_session.chain_busy_elsewhere"], words["new_session.chain_quota_folder_away"]]
    assert out["stop"] is True


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("reason, key", [("chain_plan_differs", "chain_other_open"), ("author_not_submitted", "chain_work_changed"),
                                         ("no_result", "chain_no_result"), ("folder_unavailable", "folder_error_unavailable")])
def test_asking_for_a_review_says_why_it_was_refused(reason, key, lang):
    out = slow_chat(r"""
      twoApps();
      const ES_ = __LANG__ === "es";
      answers = () => {
        if (__REASON__ === "chain_plan_differs") startsChain()({ rounds: 0 });     // another tab asked first
        return reply({ detail: { code: "invalid_state", message: "Raw server words", details: { reason: __REASON__ } } }, 409);
      };
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, ES_ ? "Sí, lo acepto" : "Yes, I accept it");
      await confirmTyped(root, ES_ ? "que lo revise Copilot" : "have Copilot review it", ES_ ? "Confirmar" : "Confirm");
      click(buttonNamed(root, ES_ ? "Confirmar" : "Confirm"));
      const error = () => byClass(root, "ns-review-error")?.textContent ?? null;
      await waitUntil(() => Boolean(error()), 5000, "the reason");
      await pause(80);
      const said = error();
      let after = null;
      if (__REASON__ === "chain_plan_differs") {
        chain = { ...chain, step: "stopped", stop: "stopped_by_person" };
        await advance(4000);
        await waitUntil(() => !error(), 5000, "the sentence gone with that review");
        after = error();
      }
      console.log(JSON.stringify({ said, after }));
      render(null, root);
    """.replace("__REASON__", json.dumps(reason)), lang)
    assert out == {"said": texts(lang)["new_session." + key], "after": None}


@needs_node
def test_a_review_stopped_in_the_middle_of_a_round_does_not_offer_to_send_its_own_request_again():
    out = slow_chat(r"""
      twoApps();
      const ROUND = "Round 1 of 2, confirmed by the person at 14:05 (event 31)";
      const turnsWith = (last) => [{ by: "person", text: "Fix the page title", at: iso(T0) },
        { by: "app", summary: "Done", attempt: 1, outcome: "submitted", at: iso(T0 + 1000) }, { by: "person", text: last, at: iso(T0 + 2000) }];
      let last = ROUND;
      author.state = "needs_changes";
      author.label = { key: "changes" };
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", stop: "no_free_place", round: 1, rounds: 2 });
      api.routes["GET " + STATUS_PATH] = () => reply({ ...statusNow(), turns: turnsWith(last) });
      const resend = (root) => Boolean(byClass(root, "ns-follow-resume"));
      const root = await open({ lang: "es" });
      const applies = (root) => Boolean(buttonNamed(root, "Aplicar los cambios ahora"));     // GUI5-T72: the round has its own way out
      await waitUntil(() => applies(root), 5000, "the button of the round");
      const round = [resend(root), applies(root)];
      render(null, root);
      last = "Make the footer blue";
      const own = await open({ lang: "es" });
      await waitUntil(() => resend(own), 5000, "the person's own text");
      console.log(JSON.stringify({ round, own: [resend(own), applies(own)] }));
      render(null, own);
    """)
    assert out == {"round": [False, True], "own": [True, False]}


# --------------------------------------------------------------------------- the texts

NEW_TEXTS = ["accept_in_review", "chain_stop.quota_other", "chain_stop.quota_other_unnamed", "chain_stop.quota_not_named",
             "chain_quota_left", "chain_quota_left_unknown", "chain_quota_gemini", "chain_quota_claude_gpt", "chain_quota_folder_away",
             "chain_other_open", "chain_work_changed", "chain_no_result"]


def test_the_new_texts_are_in_both_languages_and_name_nothing_internal():
    en, es = texts("en"), texts("es")
    assert list(en) == list(es)
    for name in NEW_TEXTS:
        key = "new_session." + name
        assert en[key] and es[key] and en[key] != es[key], key
        assert sorted(re.findall(r"\{(\w+)\}", en[key])) == sorted(re.findall(r"\{(\w+)\}", es[key])), key
        for text in (en[key], es[key]):
            assert not re.search(r"\bchains?\b|\bcadenas?\b|executor|ejecutor|\bcupo|_|\b409\b", text, re.I), text
    assert "Detener" in es["new_session.accept_in_review"] and "Stop" in en["new_session.accept_in_review"]

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T72: in a review, what the person writes or presses always does what it says.

A round of changes that could not start keeps a way out (its own button sends the same request again, with the person's
click); the answer to agy's quota warning is never sent to the author as a message; no sentence offers a review the chat
cannot ask for; a network cut while the review is sent never shows its error next to the review; and the confirmation says
who can edit from how the work started, not only from the folder. The apps are fakes: no real CLI is started and no quota
is spent."""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time

import pytest

import tests.test_gui5_t68 as t68
from edge_gate import EDGE, needs_edge
from test_executor_antigravity import MODEL
from test_gui_executor_launch import allow_write, register_folder
from test_orq_t71b import GUI_LAUNCH, REVIEW_MODEL, world  # noqa: F401  (the fixture is used by name)
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import AGY, COPILOT, LAUNCH_FLOOR, PAUSE_FLOOR, Script, agy, ask_chain, kind_of  # noqa: F401
from test_orq_t75 import click_continue, click_stop, hold_place, where
from test_orq_t80 import held_step, message
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t68 import NODE, STATIC_DIR, live, live_chat, needs_node, slow_chat  # noqa: F401
from tests.test_gui_executor_chat_tracking import REF

AUTHOR = "gui-executor-" + REF
JS = STATIC_DIR / "js"
APPLY = {"es": "Aplicar los cambios ahora", "en": "Apply the changes now"}
# What a sentence may only say while the chat can really ask for another review.
OFFERS = {"es": re.compile(r"otra vez|otra revisión|Elige otra app|pedirl[ao]", re.I),
          "en": re.compile(r"\bagain\b(?! by itself)|another review|Choose another app", re.I)}
ES, EN = texts("es"), texts("en")


def say_(lang: str, key: str, **values) -> str:
    text = texts(lang)["new_session." + key]
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


SEE = r"""
  const APPLY = { es: "Aplicar los cambios ahora", en: "Apply the changes now" };
  const applyButton = (root) => buttonNamed(root, ES ? APPLY.es : APPLY.en);
  const issue = (root) => byClass(root, "ns-apply-issue")?.textContent ?? null;
  const approveIt = (root) => buttonNamed(root, ES ? "Aprobar y lanzar" : "Approve and launch");
  const launchPosts = () => calls.filter((call) => call.method === "POST" && call.path === "/gui/api/executors/launch");
  const chainLineOf = (root) => chainRow(root)?.textContent ?? null;
  const errorsOf = (root) => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
"""
# A chain stopped in the middle of a round: the reviewer asked for changes, the work went back to its author and that step
# did not start. The last turn is the request of the round, as review_chain.py writes it.
ROUND = SEE + r"""
  const ROUND_TEXT = "Round 1 of 2, confirmed by the person at 14:05 (event 31)";
  const roundTurns = () => [{ by: "person", text: "Fix the page title", at: iso(T0) },
    { by: "app", summary: "Done", attempt: 1, outcome: "submitted", at: iso(T0 + 1000) }, { by: "person", text: ROUND_TEXT, at: iso(T0 + 2000) }];
  let turnsNow = roundTurns;
  const CHECK = "POST /gui/api/connections/codex_cli/check";          // what the button reads of the app
  const checked = () => reply(api.connections.find((row) => row.id === "codex_cli"));
  api.routes[CHECK] = checked;
  const inRound = (stop = "no_free_place") => {
    author.state = "needs_changes";
    author.label = { key: "changes" };
    reviewBack("needs_changes");
    chain = chainOf({ step: stop === "stopped_by_person" ? "stopped" : "waiting_person", stop, round: 1, rounds: 2 });
    api.routes["GET " + STATUS_PATH] = () => reply({ ...statusNow(), turns: turnsNow() });
  };
  const runsAgain = () => { author.state = "running"; return reply({ task_id: TASK_ID, launch: { outcome: "running" }, limit: null,
    status: { ...statusNow(), turns: turnsNow() } }, 202); };
  const refuses = (reason, details = {}, code = "invalid_state", status = 409) => () => reply({ detail: { code, message: "Raw server words",
    details: { reason, ...details } } }, status);
"""


# --------------------------------------------------------------------------- 1: a round that did not start has a way out

def when_released(tmp_path, action):
    """The page says «now» by deleting ``hold``; ``action`` runs and ``done`` tells the page. No fixed pauses."""
    hold, done = tmp_path / "hold", tmp_path / "done"
    hold.write_text("wait", encoding="utf-8")

    def wait():
        deadline = time.monotonic() + 120
        while hold.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        action()
        done.write_text("ok", encoding="utf-8")

    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    return done


def stop_in_round(world, monkeypatch, cause: str):
    """The real chain, stopped with the author waiting for the changes of its round. Returns (script, what clears the cause)."""
    executors, chain = world.services.executors, world.services.review_chain
    if cause == "paused":
        script = Script(world, monkeypatch, quota={"review": [PAUSE_FLOOR, PAUSE_FLOOR]}, verdicts={"review": ["ready", "needs_changes"]})
        ask_chain(world, AUTHOR, AGY, "gemini-4-argon-low", rounds=1)
        click_continue(world, AUTHOR)
        clear = lambda: executors.lift_pause(AGY, actor="user:operator", reason="test")  # noqa: E731
    else:
        script = Script(world, monkeypatch, verdicts={"review": ["needs_changes"]})
        held = []
        if cause == "restart":
            real = chain._launch_step

            def cut(author, task, *args, **kwargs):
                if task == author:
                    raise SystemExit                          # the program was closed just before the author's step
                return real(author, task, *args, **kwargs)
            monkeypatch.setattr(chain, "_launch_step", cut)
        else:
            wrapped = executors.run_task

            def run(task_id, *args, **kwargs):
                if kind_of(task_id) == "author" and not held:
                    held.append(hold_place(world, "codex") if cause == "no_place" else None)
                    if cause == "off":
                        world.configure({"copilot_cli", "claude_cli", AGY})
                return wrapped(task_id, *args, **kwargs)
            monkeypatch.setattr(executors, "run_task", run)
        ask_chain(world, AUTHOR, COPILOT, REVIEW_MODEL, rounds=1)
        if cause == "restart":
            chain.close()
            chain.start_and_reconcile()

        def clear():
            if cause == "no_place":
                held[0]()
            elif cause == "off":
                world.configure({"codex_cli", "copilot_cli", "claude_cli", AGY})
    task = world.services.tasks.get_task(AUTHOR)
    assert task["state"] == "needs_changes", (cause, task["state"], world.services.review_chain.status(AUTHOR))
    return script, clear


ROUND_STOPS = {"paused": "quota", "off": "failed", "no_place": "no_free_place", "restart": "restart"}
ISSUES = {"paused": ("apply_changes_paused", {"app": "Antigravity (agy)"}), "off": ("apply_changes_off", {"app": "Codex"}),
          "no_place": ("apply_changes_no_place", {})}


@needs_node
@pytest.mark.parametrize("cause, stopped", [("paused", False), ("off", False), ("no_place", False), ("restart", False),
                                            ("no_place", True), ("paused", True)])
def test_on_the_real_server_a_round_that_did_not_start_is_applied_with_one_click(agy, live, monkeypatch, tmp_path, cause, stopped):
    left = 100
    if cause == "paused":                                     # the author is agy itself
        real = t68.launch_body
        monkeypatch.setattr(t68, "launch_body", lambda _app, **values: real(AGY, **{**values, "model": MODEL}))
        left = LAUNCH_FLOOR
    server = live(left)
    script, clear = stop_in_round(agy, monkeypatch, cause)
    if stopped:
        click_stop(agy, AUTHOR)
    before = len(script.calls)
    round_text = agy.client.get(f"{GUI_LAUNCH}/{AUTHOR}", headers=agy.auth).json()["turns"][-1]["text"]
    refused_first = cause in ISSUES
    done = when_released(tmp_path, clear)
    out = live_chat(server, SEE + r"""
      const { existsSync } = await import("node:fs");
      const root = await open({ lang: "es" });
      await waitPage(() => applyButton(root)?.disabled === false, "the button of the round");
      const state = async () => { const now = await serverStatus(); return [now.task.state, now.task.attempt]; };
      const press = async () => {                        // the button, and the card when the chat asks for it
        const button = applyButton(root);
        click(button);
        click(button);
        await waitPage(() => Boolean(card(root)) || (!applyButton(root) || applyButton(root).disabled === false), "the card or the answer");
        await waitPage(() => Boolean(card(root)) || Boolean(issue(root)) || !applyButton(root), "the card or the end of the click");
        if (!card(root)) return null;
        const said = card(root).textContent;
        const yes = approveIt(root);
        click(yes);
        click(yes);
        return said;
      };
      const first = { line: chainLineOf(root), state: await state(), posts: launchPosts().length, resend: Boolean(byClass(root, "ns-follow-resume")) };
      let refused = null;
      if (__REFUSED__) {
        const said = await press();
        await waitPage(() => Boolean(issue(root)) && applyButton(root)?.disabled === false, "why it did not start");
        refused = { card: said, issue: issue(root), state: await state(), errors: errorsOf(root), value: box(root).value,
          posts: launchPosts().map((call) => [call.status, Boolean(call.body.approval_id)]) };
      }
      unlinkSync(__HOLD__);
      await waitPage(() => existsSync(__DONE__), "the cause cleared");
      calls.length = 0;
      const said = await press();
      await waitServer((now) => now.task.state === "submitted" && now.task.attempt === 2, "the changes");
      for (let turn = 0; turn < 6 && applyButton(root); turn += 1) { await advance(4000); await pause(100); }
      await waitPage(() => !applyButton(root), "the button gone");
      console.log(JSON.stringify({ first, refused, card: said, state: await state(), issue: issue(root),
        posts: launchPosts().map((call) => ({ status: call.status, body: call.body })) }));
      render(null, root);
    """.replace("__REFUSED__", json.dumps(refused_first)).replace("__DONE__", json.dumps(str(done))), tmp_path)
    wait_chain()
    first = out["first"]
    assert first["state"] == ["needs_changes", 1] and first["posts"] == 0 and first["resend"] is False
    assert first["line"].endswith(say_("es", "chain_next.apply")), first["line"]
    assert not OFFERS["es"].search(first["line"].replace(say_("es", "chain_next.apply"), "")), first["line"]
    assert where(agy, AUTHOR) == (("stopped", "stopped_by_person") if stopped else ("waiting_person", ROUND_STOPS[cause]))
    if refused_first:
        key, values = ISSUES[cause]
        refused = out["refused"]
        assert refused["issue"] == say_("es", key, **values)
        assert refused["errors"] == [refused["issue"]] and refused["value"] == ""       # said once; nothing in the box
        assert refused["state"] == ["needs_changes", 1]
        assert len(refused["posts"]) <= 2                      # the click's question and its answer: one launch, never repeated
    assert out["state"] == ["submitted", 2] and out["issue"] is None
    assert [post["body"].get("approval_id") is not None for post in out["posts"]] == [False, True]
    for post in out["posts"]:
        body = post["body"]
        assert body["task"] == round_text and body["follow_up_of"] == AUTHOR and body["follow_up_mode"] == "new_session"
        assert ("accept_quota_warning" in body) is (cause == "paused"), body           # only because the card showed the warning
    assert (out["card"] is None) is (cause != "paused")
    # The author worked once more, and that was all.
    started = [task for task, _kwargs in script.calls[before:]]
    assert started and set(started) == {AUTHOR}


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize("lang", ["es", "en"])
def test_a_folder_that_can_be_edited_asks_with_the_same_card_and_one_approval_launches_once(mode, lang):
    out = slow_chat(ROUND + r"""
      twoApps();
      MODE = __MODE__;
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      inRound();
      api.routes["POST /gui/api/executors/launch"] = runsAgain;
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => applyButton(root)?.disabled === false, 5000, "the button");
      click(applyButton(root));
      await waitUntil(() => Boolean(card(root)), 5000, "the card");
      const first = { text: card(root).textContent, posts: launchPosts().length, button: Boolean(applyButton(root)) };
      click(buttonNamed(root, ES ? "Editar" : "Edit"));
      await waitUntil(() => !card(root) && applyButton(root)?.disabled === false, 5000, "the card closed");
      const closed = { value: box(root).value, posts: launchPosts().length };
      click(applyButton(root));
      await waitUntil(() => Boolean(card(root)), 5000, "the card again");
      const yes = approveIt(root);
      click(yes);
      click(yes);
      await waitUntil(() => launchPosts().length > 0 && !card(root) && !applyButton(root), 5000, "the launch");
      console.log(JSON.stringify({ first, closed, bodies: launchPosts().map((call) => call.body), round: ROUND_TEXT }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)), lang)
    assert out["first"]["posts"] == 0 and out["first"]["button"] is False
    assert say_(lang, "confirm_reason_write", name="site") in out["first"]["text"]
    assert out["round"] not in out["first"]["text"]                       # the card says the round in the page's words
    assert say_(lang, "chain_round_turn", round=1, rounds=2, time="14:05") in out["first"]["text"]
    assert out["closed"] == {"value": "", "posts": 0}
    assert len(out["bodies"]) == 1
    body = out["bodies"][0]
    assert body["task"] == out["round"] and body["follow_up_mode"] == "new_session" and "accept_quota_warning" not in body


@needs_node
def test_a_click_that_could_not_read_the_apps_or_lost_the_network_says_so_and_repeats_nothing():
    out = slow_chat(ROUND + r"""
      twoApps();
      inRound();
      const root = await open({ lang: "es" });
      await waitUntil(() => applyButton(root)?.disabled === false, 5000, "the button");
      api.routes[CHECK] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      click(applyButton(root));
      await waitUntil(() => Boolean(issue(root)) && applyButton(root)?.disabled === false, 5000, "the read that failed");
      const unread = { posts: launchPosts().length, errors: errorsOf(root).length };
      api.routes[CHECK] = () => reply({ id: "codex_cli", measured: false });
      click(applyButton(root));
      await waitUntil(() => issue(root)?.includes("comprobando") && applyButton(root)?.disabled === false, 5000, "the check still running");
      unread.checking = launchPosts().length;
      api.routes[CHECK] = checked;
      // The network breaks and nothing had started: the cause and the button stay.
      api.routes["POST /gui/api/executors/launch"] = () => { throw new TypeError("Failed to fetch"); };
      click(applyButton(root));
      await waitUntil(() => launchPosts().length === 1 && Boolean(issue(root)) && applyButton(root)?.disabled === false, 5000, "the cut");
      const cut = { errors: errorsOf(root).length, value: box(root).value };
      await advance(12000);
      const after = launchPosts().length;
      // It breaks once the server had started it: the chat shows the app at work and no error.
      api.routes["POST /gui/api/executors/launch"] = () => { author.state = "running"; throw new TypeError("Failed to fetch"); };
      click(applyButton(root));
      await waitUntil(() => launchPosts().length === 2 && Boolean(byClass(root, "ns-track")) && !applyButton(root), 5000, "the work");
      await waitUntil(() => author.state === "running" && !errorsOf(root).length, 5000, "no error");
      console.log(JSON.stringify({ unread, cut, after, issue: issue(root), track: byClass(root, "ns-track").textContent }));
      render(null, root);
    """)
    assert out["unread"] == {"posts": 0, "errors": 1, "checking": 0}
    assert out["cut"] == {"errors": 1, "value": ""} and out["after"] == 1
    assert out["issue"] is None and "Trabajando" in out["track"]


@needs_node
def test_the_person_s_own_text_that_waits_keeps_its_button_and_a_round_keeps_its_own():
    out = slow_chat(ROUND + r"""
      twoApps();
      inRound();
      const seen = (root) => ({ apply: Boolean(applyButton(root)), resend: Boolean(byClass(root, "ns-follow-resume")) });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(applyButton(root)), 5000, "the round");
      const round = seen(root);
      render(null, root);
      turnsNow = () => [...roundTurns().slice(0, 2), { by: "person", text: "Make the footer blue", at: iso(T0 + 2000) }];
      const own = await open({ lang: "es" });
      await waitUntil(() => Boolean(byClass(own, "ns-follow-resume")), 5000, "the own text");
      const mine = seen(own);
      render(null, own);
      turnsNow = roundTurns;
      chain = chainOf({ step: "applying", round: 1, rounds: 2 });
      const applying = await open({ lang: "es" });
      await waitUntil(() => Boolean(chainRow(applying)), 5000, "the step");
      console.log(JSON.stringify({ round, mine, running: seen(applying) }));
      render(null, applying);
    """)
    assert out == {"round": {"apply": True, "resend": False}, "mine": {"apply": False, "resend": True},
                   "running": {"apply": False, "resend": False}}


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_while_the_click_reads_the_app_a_line_says_so_and_a_chat_that_was_left_starts_nothing(lang):
    """The check of an app may take some seconds: the button is not dead in silence, and leaving the chat drops the click."""
    out = slow_chat(ROUND + r"""
      twoApps();
      inRound();
      api.routes["POST /gui/api/executors/launch"] = runsAgain;
      const slow = gated();
      let asked = 0;
      api.routes[CHECK] = async () => { asked += 1; await slow.promise; return checked(); };
      const checking = (root) => byClass(root, "ns-apply-checking")?.textContent ?? null;
      const root = await open({ lang: __LANG__ });
      await waitUntil(() => applyButton(root)?.disabled === false, 5000, "the button");
      const before = checking(root);
      click(applyButton(root));
      await waitUntil(() => asked === 1 && Boolean(checking(root)), 5000, "the line of the read");
      click(applyButton(root));
      const during = { line: checking(root), disabled: applyButton(root).disabled, asked };
      render(null, root);
      slow.open();
      await pause(120);                                    // nothing is left to wait for: it must not start
      console.log(JSON.stringify({ before, during, asked, posts: launchPosts().length, state: author.state }));
    """, lang)
    assert out["before"] is None
    assert out["during"] == {"line": say_(lang, "apply_changes_checking", app="Codex"), "disabled": True, "asked": 1}
    assert out["asked"] == 1 and out["posts"] == 0 and out["state"] == "needs_changes"


@needs_node
def test_the_card_of_a_round_closes_when_another_tab_already_started_it():
    out = slow_chat(ROUND + r"""
      twoApps();
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      inRound();
      const root = await open({ lang: "es" });
      await waitUntil(() => applyButton(root)?.disabled === false, 5000, "the button");
      click(applyButton(root));
      await waitUntil(() => Boolean(card(root)), 5000, "the card");
      author.state = "running";                            // the other tab
      await advance(4000);
      await waitUntil(() => !card(root), 5000, "the card closed");
      console.log(JSON.stringify({ apply: Boolean(applyButton(root)), posts: launchPosts().length, errors: errorsOf(root) }));
      render(null, root);
    """)
    assert out == {"apply": False, "posts": 0, "errors": []}


@needs_node
def test_on_the_real_server_a_review_stopped_by_a_message_of_the_person_still_has_an_action(agy, live, monkeypatch, tmp_path):
    """ORQ-T80 stops it with ``out_of_plan``: the newer work can be accepted or reviewed, and there is no round to apply."""
    server = live()
    Script(agy, monkeypatch, verdicts={"review": ["needs_changes"]})
    with held_step(agy, monkeypatch, AUTHOR, "reviewing", rounds=1):
        message(agy, AUTHOR)
    assert where(agy, AUTHOR) == ("waiting_person", "out_of_plan")
    out = live_chat(server, SEE + r"""
      MODE = "advanced";
      const root = await open({ lang: "es" });
      await waitPage(() => Boolean(ask(root)) && Boolean(chainRow(root)) && !box(root).disabled, "the other review and the box");
      console.log(JSON.stringify({ line: chainLineOf(root), apply: Boolean(applyButton(root)), box: box(root).disabled,
        accept: Boolean(buttonNamed(root, "Dar por bueno")) }));
      render(null, root);
    """, tmp_path)
    assert out == {"line": say_("es", "chain_stop.out_of_plan"), "apply": False, "box": False, "accept": True}


# --------------------------------------------------------------------------- 2: the answer to the warning, in writing

ANSWERS = {"es": ["Sí, lo acepto", "sí", "acepto", "Aceptar el aviso y seguir", "Confirmar", "detener", "para", "cancela", "Detente."],
           "en": ["Yes, I accept it", "yes", "accept", "Accept the warning and go on", "Confirm", "stop", "cancel", "Stop it."]}


@needs_node
@pytest.mark.parametrize("percent", [LAUNCH_FLOOR, PAUSE_FLOOR])
@pytest.mark.parametrize("lang", ["es", "en"])
def test_on_the_real_server_no_word_answers_the_warning_and_the_button_still_does(agy, monkeypatch, live, tmp_path, lang, percent):
    server = live(percent)
    script = Script(agy, monkeypatch, quota={"review": [percent, percent]})
    ask_chain(agy, AUTHOR)
    assert where(agy, AUTHOR) == ("waiting_person", "quota_warning")
    before = len(script.calls)
    names = {"accept": say_(lang, "chain_quota_continue"), "stop": say_(lang, "stop")}
    out = live_chat(server, SEE + r"""
      const NAMES = __NAMES__;
      const root = await open({ lang: __LANGUAGE__ });
      const accept = () => buttonNamed(root, NAMES.accept);
      await waitPage(() => accept()?.disabled === false && !box(root).disabled, "the warning");
      const said = [];
      for (const text of __TEXTS__) {
        type(root, "");
        await waitPage(() => box(root).value === "", "the empty box");
        type(root, text);
        await waitPage(() => box(root).value === text, "the text");
        for (let times = 0; times < 2; times += 1) {      // a second Enter changes nothing for these words
          enter(root);
          await waitPage(() => Boolean(note(root)), "the line");
        }
        said.push([box(root).value, note(root).textContent]);
      }
      const posts = calls.filter((call) => call.method === "POST").length;
      const status = await serverStatus();
      const kept = { posts, attempt: status.task.attempt, stop: status.chain.stop, buttons: [Boolean(accept()), Boolean(buttonNamed(root, NAMES.stop))] };
      click(accept());
      await waitServer((now) => now.chain?.step === "waiting_person" && !now.chain.stop, "the chain ends");
      console.log(JSON.stringify({ said, kept, launches: launchPosts().length, clicks: continuePosts().filter((call) => call.body.approval_id).length }));
      render(null, root);
    """.replace("__NAMES__", json.dumps(names)).replace("__TEXTS__", json.dumps(ANSWERS[lang])).replace("__LANGUAGE__", json.dumps(lang)), tmp_path)
    wait_chain()
    line = say_(lang, "decision_warning")
    assert names["accept"] in line and names["stop"] in line
    assert out["said"] == [[text, line] for text in ANSWERS[lang]]
    assert out["kept"] == {"posts": 0, "attempt": 1, "stop": "quota_warning", "buttons": [True, True]}
    assert out["launches"] == 0 and out["clicks"] == 1
    assert [kind_of(task) for task, _kwargs in script.calls[before:]] == ["review", "analysis"]
    assert agy.services.tasks.get_task(AUTHOR)["attempt"] == 1


@needs_node
def test_on_the_real_server_any_other_message_at_the_warning_needs_a_second_enter(agy, monkeypatch, live, tmp_path):
    server = live(LAUNCH_FLOOR)
    script = Script(agy, monkeypatch, quota={"review": [LAUNCH_FLOOR]})
    ask_chain(agy, AUTHOR)
    before = len(script.calls)
    out = live_chat(server, SEE + r"""
      const root = await open({ lang: "es" });
      await waitPage(() => buttonNamed(root, "Aceptar el aviso y seguir")?.disabled === false && !box(root).disabled, "the warning");
      const write_ = async (text) => { type(root, text); await waitPage(() => box(root).value === text, "the text"); enter(root); };
      await write_("Pon el pie en azul");
      await waitPage(() => Boolean(note(root)), "the line");
      const first = { note: note(root).textContent, value: box(root).value, posts: launchPosts().length };
      await write_("Pon el pie en verde");                // another text is another message: it is asked about again
      await waitPage(() => Boolean(note(root)), "the line again");
      await pause(60);
      const other = { note: note(root).textContent, value: box(root).value, posts: launchPosts().length, attempt: (await serverStatus()).task.attempt };
      enter(root);
      await waitServer((now) => now.task.attempt === 2 && now.task.state === "submitted", "the message");
      console.log(JSON.stringify({ first, other, bodies: launchPosts().map((call) => call.body.task), accepts: continuePosts().length }));
      render(null, root);
    """, tmp_path)
    line = say_("es", "decision_warning_leave", author="Codex")
    assert out["first"] == {"note": line, "value": "Pon el pie en azul", "posts": 0}
    assert out["other"] == {"note": line, "value": "Pon el pie en verde", "posts": 0, "attempt": 1}
    assert set(out["bodies"]) == {"Pon el pie en verde"} and out["accepts"] == 0
    assert not [task for task, _kwargs in script.calls[before:] if kind_of(task) != "author"]      # no step of the review started
    assert agy.services.tasks.get_task(AUTHOR)["attempt"] == 2                                      # the author ran once more, once


@needs_node
def test_the_second_enter_is_for_the_warning_it_was_asked_about_and_an_editable_folder_still_asks():
    out = slow_chat(SEE + r"""
      threeApps();
      pausedReviewer();
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      const warned = (round) => chainOf({ step: "waiting_person", stop: "quota_warning", round, rounds: 2, quota_warning: warningOf("launch_floor") });
      chain = warned(0);
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, __ACCEPT__)) && !box(root).disabled, 5000, "the warning");
      await say(root, "Pon el pie en azul");
      await waitUntil(() => Boolean(note(root)), 5000, "the line");
      // The person's click finds another warning: the old line goes, and the next Enter asks again.
      chain = warned(1);
      click(buttonNamed(root, __ACCEPT__));
      await waitUntil(() => !note(root) && Boolean(byClass(root, "ns-review-error")), 5000, "the newer warning");
      await waitUntil(() => buttonNamed(root, __ACCEPT__)?.disabled === false && !box(root).disabled, 5000, "its buttons");
      enter(root);
      await waitUntil(() => Boolean(note(root)), 5000, "the line of the newer one");
      const again = { value: box(root).value, posts: launchPosts().length, card: Boolean(card(root)) };
      enter(root);
      await waitUntil(() => Boolean(card(root)), 5000, "the card of the folder");
      console.log(JSON.stringify({ again, posts: launchPosts().length, continues: continuePosts().length }));
      render(null, root);
    """)
    assert out == {"again": {"value": "Pon el pie en azul", "posts": 0, "card": False}, "posts": 0, "continues": 0}


@needs_node
def test_the_words_of_an_answer_are_read_the_same_in_both_languages_and_a_longer_text_is_a_message():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const each = (list) => list.map((text) => m.warningAnswer(text));
      console.log(JSON.stringify({ yes: each(__YES__), no: each(["para el pie usa azul", "stop the footer from moving", "sí, pero cambia el pie",
        "cancela la segunda regla", "Aplica lo recomendado", "que lo revise agy", "", "¿qué pasa si acepto?"]) }));
    """.replace("__YES__", json.dumps([*ANSWERS["es"], *ANSWERS["en"], "por favor, detén la revisión", "Sí, acepto el aviso", "please stop",
                                        "«Detener»", "no", "ok"])))
    assert set(out["yes"]) == {True}
    assert set(out["no"]) == {False}


# --------------------------------------------------------------------------- 3: no sentence offers what the chat does not allow

@needs_node
def test_on_the_real_server_a_review_already_delivered_is_not_asked_for_again(agy, monkeypatch, live, tmp_path):
    server = live()
    script = Script(agy, monkeypatch, verdicts={"review": ["needs_changes"]})
    executors, places = agy.services.executors, []
    wrapped = executors.run_task

    def run(task_id, *args, **kwargs):
        if kind_of(task_id) == "analysis" and not places:
            places.append(hold_place(agy, "codex"))
        return wrapped(task_id, *args, **kwargs)
    monkeypatch.setattr(executors, "run_task", run)
    ask_chain(agy, AUTHOR, COPILOT, REVIEW_MODEL, rounds=0)
    places[0]()
    before = len(script.calls)
    out = live_chat(server, SEE + r"""
      const root = await open({ lang: "es" });
      await waitPage(() => Boolean(byClass(root, "ns-decision-prompt")) && !box(root).disabled, "the decision");
      const line_ = chainLineOf(root);
      const said = [];
      for (const text of ["que lo revise agy", "¿Puedes pedirle a Copilot que lo revise?"]) {
        await say(root, text);
        await waitPage(() => Boolean(note(root)), "the line");
        said.push([box(root).value, note(root).textContent]);
      }
      const status = await serverStatus();
      const posts = calls.filter((call) => call.method === "POST").length;
      await say(root, "Cambia el pie como dice la revisión");
      await waitServer((now) => now.task.state === "needs_changes" || now.task.attempt === 2, "the changes");
      console.log(JSON.stringify({ line: line_, said, posts, state: status.task.state, causes: decisionPosts().map((call) => call.body.cause) }));
      render(null, root);
    """, tmp_path)
    assert out["line"] == say_("es", "chain_cause.no_free_place") + " " + say_("es", "chain_next.decide")
    line = say_("es", "decision_reviewed")
    assert out["said"] == [["que lo revise agy", line], ["¿Puedes pedirle a Copilot que lo revise?", line]]
    assert out["posts"] == 0 and out["state"] == "submitted" and len(script.calls) == before
    assert out["causes"] == ["Cambia el pie como dice la revisión"]


# Where a work can be when its chain stopped, and the action that moves it forward from there.
STATES = {
    "round": ('inRound(stop);', "apply"),
    "delivered": ('reviewBack("needs_changes"); chain = chainOf({ step: "waiting_person", stop, round: 0, rounds: 1 });', "decide"),
    "not_delivered": ('review = { task_id: REVIEWER, state: "failed", executor_id: "copilot_cli", verdict: null }; reviewerState = "failed";'
                      ' chain = chainOf({ step: "waiting_person", stop, round: 0, rounds: 1 });', "accept"),
    "not_asked": ('chain = chainOf({ step: "waiting_person", stop, round: 0, rounds: 1 }); chain.reviewer_task_id = null;', "ask"),
    "applied_later": ('reviewBack("needs_changes"); author.attempt = 2; chain = chainOf({ step: "waiting_person", stop, round: 1, rounds: 1 });', "ask"),
    "author_paused": ('author.state = "paused"; author.label = { key: "paused" }; reviewBack("needs_changes");'
                      ' chain = chainOf({ step: "waiting_person", stop, round: 1, rounds: 1 });', "restart"),
}


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
@pytest.mark.parametrize("name", list(STATES))
def test_every_stop_leaves_an_action_and_its_sentence_offers_only_what_can_be_done(name, lang):
    setup, wanted = STATES[name]
    out = slow_chat(ROUND + r"""
      twoApps();
      MODE = "advanced";
      const m = await import(__MODEL_JS__);
      const plainStatus = api.routes["GET " + STATUS_PATH];
      const first = { ...author };
      const found = {};
      for (const cause of m.CHAIN_STOP_REASONS) {
        if (cause === "quota_warning") continue;                       // its own stage: the tests above
        author = { ...first };
        review = null;
        reviewerState = "running";
        turnsNow = roundTurns;
        api.routes["GET " + STATUS_PATH] = plainStatus;
        const stop = cause;
        __SETUP__
        const root = await open({ lang: __LANG__ });
        const actions = { apply: () => applyButton(root), ask: () => ask(root),
          decide: () => byClass(root, "ns-review-decision"), accept: () => buttonNamed(root, ES ? "Dar por bueno" : "Accept"),
          restart: () => buttonNamed(root, ES ? "Empezar de nuevo" : "Start over") };
        await waitUntil(() => Boolean(actions.__WANTED__()) && Boolean(chainRow(root)), 5000, cause + ": the action and the line");
        found[cause] = { line: chainLineOf(root), actions: Object.keys(actions).filter((key) => actions[key]()),
          posts: calls.filter((call) => call.method !== "GET").length };
        render(null, root);
      }
      console.log(JSON.stringify(found));
    """.replace("__SETUP__", setup).replace("__WANTED__", wanted)
       .replace("__MODEL_JS__", json.dumps((JS / "new-session-model.js").as_uri())), lang)
    assert len(out) == 16
    for cause, seen in out.items():
        line = seen["line"]
        assert wanted in seen["actions"] and seen["posts"] == 0, (cause, seen)
        assert "{" not in line and "new_session" not in line and "_" not in line, (cause, line)
        applies = line.endswith(say_(lang, "chain_next.apply"))
        assert applies is ("apply" in seen["actions"]), (cause, line)
        rest = line.replace(say_(lang, "chain_next.apply"), "")
        if "ask" not in seen["actions"]:
            assert not OFFERS[lang].search(rest), (cause, line)
        if name == "delivered" and "chain_cause." + cause in {key.removeprefix("new_session.") for key in texts(lang)} \
                and cause != "stopped_by_person":
            assert line.endswith(say_(lang, "chain_next.decide")), (cause, line)
        if wanted == "ask":                                    # the sentence of before, word for word
            whole = say_(lang, "chain_stop." + cause) if cause != "sensitive_path" else say_(lang, "chain_stop.sensitive_path_unnamed")
            if cause == "author_questions":                    # GUI5-T80: no questions on the screen, so nothing left to answer
                whole = say_(lang, "chain_cause.author_questions")
            head = re.split(r"\{\w+\}", whole)[0]
            assert line.startswith(head) and line.endswith(re.split(r"\{\w+\}", whole)[-1]) or cause == "quota", (cause, line)


@needs_node
@pytest.mark.parametrize("lang", ["es", "en"])
def test_a_review_that_cannot_be_asked_for_is_not_sent_to_the_app_as_a_message(lang):
    out = slow_chat(SEE + r"""
      twoApps();
      review = { task_id: REVIEWER, state: "failed", executor_id: "copilot_cli", verdict: null };
      reviewerState = "failed";
      chain = chainOf({ step: "waiting_person", stop: "reviewer_failed", round: 0, rounds: 0 });
      const root = await open({ lang: __LANG__ });
      await waitGhost(root, ES ? "Sí, lo acepto" : "Yes, I accept it");
      const text = ES ? "que lo revise Copilot" : "have Copilot review it";
      await say(root, text);
      await waitUntil(() => Boolean(note(root)), 5000, "the line");
      console.log(JSON.stringify({ kept: box(root).value === text, note: note(root).textContent, posts: writesOf().length }));
      render(null, root);
    """, lang)
    assert out == {"kept": True, "note": say_(lang, "decision_no_review"), "posts": 0}


# --------------------------------------------------------------------------- 4: the network breaks while the review is sent

CUT = SEE + r"""
  twoApps();
  hold = gated();
  answers = () => { throw new TypeError("Failed to fetch"); };
  const reviewError = (root) => byClass(root, "ns-review-error")?.textContent ?? null;
  const shows = (root) => ({ line: Boolean(line(root)), stop: Boolean(buttonNamed(root, "Detener")), error: Boolean(reviewError(root)) });
  const both = [];                                       // the review and the error of its send, at the same time
  const watch = (root) => { const now = shows(root); if (now.error && (now.line || now.stop)) both.push(now); return now; };
  const sendIt = async () => {
    const root = await open({ lang: "es" });
    await waitGhost(root, "Sí, lo acepto");
    await confirmTyped(root, "que lo revise Copilot", "Confirmar");
    click(buttonNamed(root, "Confirmar"));
    await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
    return root;
  };
"""


@needs_node
@pytest.mark.parametrize("polled", [True, False], ids=["seen_before", "not_seen"])
def test_a_network_cut_with_the_review_running_shows_the_review_and_no_error(polled):
    out = slow_chat(CUT + r"""
      creates = startsChain();
      const root = await sendIt();
      if (__POLLED__) { await advance(4000); await waitUntil(() => Boolean(line(root)), 5000, "the review"); }
      const reads = authorReads();
      hold.open();
      await waitUntil(() => { watch(root); return authorReads() > reads; }, 5000, "the chat reads again");
      await waitUntil(() => { watch(root); return shows(root).line && shows(root).stop; }, 5000, "the review, followed");
      for (let turn = 0; turn < 3; turn += 1) { await advance(4000); await pause(40); watch(root); }
      const later = shows(root);
      reviewBack("ready");
      chain = chainOf({ step: "waiting_person" });
      for (let turn = 0; turn < 4 && !byClass(root, "ns-decision-prompt"); turn += 1) { await advance(4000); await pause(40); watch(root); }
      await waitUntil(() => Boolean(byClass(root, "ns-decision-prompt")), 5000, "the decision");
      console.log(JSON.stringify({ later, both, ended: reviewError(root), posts: approvedPosts().length }));
      render(null, root);
    """.replace("__POLLED__", json.dumps(polled)))
    assert out == {"later": {"line": True, "stop": True, "error": False}, "both": [], "ended": None, "posts": 1}


@needs_node
def test_a_network_cut_before_anything_started_keeps_the_error_until_the_review_is_seen():
    out = slow_chat(CUT + r"""
      const root = await sendIt();
      hold.open();
      await waitUntil(() => { watch(root); return Boolean(reviewError(root)); }, 5000, "the error");
      const cut = shows(root);
      await advance(4000);
      await pause(40);
      const still = { ...shows(root), posts: approvedPosts().length };
      startsChain()({ rounds: 0 });                      // the server had received it after all
      await advance(4000);
      let seen = null;                                     // the first draw that has the review: the error is already gone in it
      await waitUntil(() => { seen = watch(root); return seen.line; }, 5000, "the review");
      console.log(JSON.stringify({ cut, still, seen, both, posts: approvedPosts().length }));
      render(null, root);
    """)
    assert out["cut"] == {"line": False, "stop": False, "error": True}
    assert out["still"] == {"line": False, "stop": False, "error": True, "posts": 1}
    assert out["seen"] == {"line": True, "stop": True, "error": False}
    assert out["both"] == [] and out["posts"] == 1


@needs_node
def test_a_network_cut_after_the_review_already_ended_closes_the_panel_and_shows_the_decision():
    out = slow_chat(CUT + r"""
      MODE = "advanced";
      creates = (body) => { startsChain()(body); reviewBack("ready"); chain = chainOf({ step: "waiting_person" }); };
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(ask(root)), 5000, "the ask button");
      click(ask(root));
      await waitUntil(() => launchButton(root)?.disabled === false, 5000, "the panel, ready");
      click(launchButton(root));
      await waitUntil(() => approvedPosts().length === 1, 5000, "the approved POST");
      hold.open();
      await waitUntil(() => Boolean(byClass(root, "ns-review-decision")), 5000, "the decision");
      await waitUntil(() => !buttonNamed(root, "Detener"), 5000, "the end of the send");
      console.log(JSON.stringify({ panel: Boolean(panel(root)), error: reviewError(root), posts: approvedPosts().length }));
      render(null, root);
    """)
    assert out == {"panel": False, "error": None, "posts": 1}


@needs_node
def test_the_reads_after_a_cut_stop_when_the_server_says_nothing_started():
    out = slow_chat(CUT + r"""
      const root = await sendIt();
      hold.open();
      await waitUntil(() => Boolean(reviewError(root)), 5000, "the error");
      for (let turn = 0; turn < 8; turn += 1) { await advance(4000); await pause(30); }
      const reads = authorReads();
      for (let turn = 0; turn < 4; turn += 1) { await advance(4000); await pause(30); }
      console.log(JSON.stringify({ more: authorReads() - reads, error: Boolean(reviewError(root)), posts: approvedPosts().length }));
      render(null, root);
    """)
    assert out == {"more": 0, "error": True, "posts": 1}


# --------------------------------------------------------------------------- 6: who can edit, from how the work started

@needs_node
def test_who_can_edit_comes_from_the_work_and_the_folder_and_nothing_is_said_without_the_fact():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const site = (permission) => ({ id: "f1", name: "site", path: "C:/site", permission, available: true });
      const of = (startedToEdit, folder, rounds = 1) => m.chainConfirmSummary({ author: { executorId: "codex_cli", name: "Codex" },
        reviewer: { executorId: "copilot_cli", name: "Copilot" }, rounds, folder, connections: { connections: [] }, startedToEdit }).editsText;
      const found = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        found[lang] = { opened: of(false, site("write")), write: of(true, site("write")), closed: of(true, site("read")), both: of(false, site("read")),
          unread: of(null, site("write")), unreadRead: of(null, site("read")), none: of(false, null), zero: of(false, site("write"), 0), before: of(undefined, site("write")) };
      }
      console.log(JSON.stringify(found));
    """)
    for lang in ("en", "es"):
        found = out[lang]
        started = say_(lang, "chain_confirm_edits_started_read")
        author = say_(lang, "chain_confirm_edits_author", author="Codex")
        read = say_(lang, "chain_confirm_edits_read")
        assert found == {"opened": started, "write": author, "closed": read, "both": read, "unread": "", "unreadRead": read,
                         "none": started, "zero": say_(lang, "chain_confirm_edits_none"), "before": author}
    assert "solo lectura" in ES["new_session.chain_confirm_edits_started_read"] and "sesión nueva" in ES["new_session.chain_confirm_edits_started_read"]
    assert "read-only" in EN["new_session.chain_confirm_edits_started_read"] and "new session" in EN["new_session.chain_confirm_edits_started_read"]


@needs_node
@pytest.mark.parametrize("opened", ["before", "after"])
def test_on_the_real_server_the_confirmation_says_a_work_that_started_read_only_stays_so(agy, live, monkeypatch, tmp_path, opened):
    """The folder allows editing now in both cases; only the work launched with that permission can edit."""
    folder_id = register_folder(agy, tmp_path / "workspace")
    if opened == "before":
        allow_write(agy, folder_id)
    real = t68.launch_body
    monkeypatch.setattr(t68, "launch_body", lambda app, **values: real(app, folder_id=folder_id, **values))
    server = live()
    if opened == "after":
        allow_write(agy, folder_id)
    out = live_chat(server, SEE + r"""
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy hasta 1 vuelta");
      await waitPage(() => Boolean(byClass(root, "ns-chain-confirm-edits")), "who can edit");
      console.log(JSON.stringify({ edits: byClass(root, "ns-chain-confirm-edits").textContent, box: byClass(root, "ns-chain-confirm").textContent }));
      render(null, root);
    """, tmp_path)
    assert out["edits"] == (say_("es", "chain_confirm_edits_author", author="Codex") if opened == "before"
                            else say_("es", "chain_confirm_edits_started_read"))
    assert bool(agy.services.tasks.get_task(AUTHOR)["file_scope"]) is (opened == "before")


# --------------------------------------------------------------------------- the texts, the help and the size

NEW_TEXTS = ["apply_changes", "apply_changes_note", "apply_changes_paused", "apply_changes_off", "apply_changes_no_place", "apply_changes_unread",
             "apply_changes_checking",
             "decision_warning", "decision_warning_leave", "decision_reviewed", "decision_no_review", "chain_confirm_edits_started_read",
             "chain_next.apply", "chain_next.decide",
             *("chain_cause." + name for name in ("quota", "quota_other", "quota_other_unnamed", "quota_not_named", "permission", "out_of_plan",
                                                  "no_read_only", "restart", "start_refused", "no_free_place", "reviewer_failed",
                                                  "stopped_by_person", "failed"))]


def test_the_new_texts_are_in_both_languages_with_no_code_and_a_cause_offers_nothing():
    assert list(EN) == list(ES)
    for name in NEW_TEXTS:
        key = "new_session." + name
        assert EN[key] and ES[key] and EN[key] != ES[key], key
        assert sorted(re.findall(r"\{(\w+)\}", EN[key])) == sorted(re.findall(r"\{(\w+)\}", ES[key])), key
        for lang, text in (("en", EN[key]), ("es", ES[key])):
            assert not re.search(r"\bchains?\b|\bcadenas?\b|executor|ejecutor|\bcupo|_|\b409\b", text, re.I), text
            if name.startswith("chain_cause."):
                assert not OFFERS[lang].search(text), text
                stop = texts(lang)["new_session.chain_stop." + name.removeprefix("chain_cause.")]
                assert stop.startswith(text.rstrip(".")), (name, lang)  # the same cause, without what to do next
    assert ES["new_session.apply_changes"] == APPLY["es"] and EN["new_session.apply_changes"] == APPLY["en"]
    for words, texts_ in ((APPLY["es"], ES), (APPLY["en"], EN)):
        assert words in texts_["new_session.chain_next.apply"]


@needs_node
def test_the_button_has_its_help_in_both_languages_within_the_limits():
    script = f"""
      const {{ localizedHelp }} = await import({json.dumps((JS / 'help-text.js').as_uri())});
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const found = {{}};
      for (const lang of ["en", "es"]) {{ setLanguage(lang); found[lang] = localizedHelp("chat.apply_changes"); }}
      console.log(JSON.stringify(found));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    for lang in ("en", "es"):
        topic = found[lang]
        assert topic["title"] == APPLY[lang] and 0 < len(topic["hint"]) <= 110
        assert 2 <= len(topic["more"]) <= 4 and all(len(line) <= 220 for line in topic["more"]) and sum(map(len, topic["more"])) <= 700
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    assert 'helpFor("chat.apply_changes")' in view and '<${Help} topic="chat.apply_changes" compact=${true} />' in view
    assert "innerHTML" not in view and " style=" not in view


@needs_node
@needs_edge
def test_the_button_is_44_pixels_high_and_nothing_overflows_at_390(agy, live, monkeypatch, tmp_path):
    server = live()
    _script, clear = stop_in_round(agy, monkeypatch, "no_place")
    measure = r"""(() => {
        const button = [...document.querySelectorAll(".ns-apply button")].find((node) => node.innerText.trim() === "Aplicar los cambios ahora");
        button?.scrollIntoView({ block: "center" });
        const box = button?.getBoundingClientRect();
        for (const node of document.querySelectorAll("[data-help]")) node.dataset.help = "on";      // the person turned the help on
        const mark = document.querySelector(".ns-apply .help-toggle");
        const circle = mark?.getBoundingClientRect();
        const reach = mark ? -parseFloat(getComputedStyle(mark, "::after").top) : 0;                  // its touch area is wider than the circle
        const now = button?.getBoundingClientRect();
        const issueTop = document.querySelector(".ns-apply-issue")?.getBoundingClientRect().top ?? Infinity;
        const hit = box && document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
        return { box: box ? [box.width, box.height, box.left, innerWidth - box.right] : null, onTop: Boolean(hit && button.contains(hit)),
          help: circle ? [circle.width + 2 * reach, circle.height + 2 * reach] : null,
          apart: Boolean(circle && circle.top - reach >= now.bottom && circle.bottom + reach <= issueTop && circle.left - reach >= 0),
          overflow: document.documentElement.scrollWidth - innerWidth,
          issue: document.querySelector(".ns-apply-issue")?.innerText ?? null };
      })()"""
    body = f"""
      const until = async (expression, label) => {{
        for (let tries = 0; tries < 400; tries += 1) {{
          if (await evaluate(`Boolean(${{expression}})`)) return;
          await new Promise((resolve) => setTimeout(resolve, 50));
        }}
        throw new Error("Timed out waiting for " + label + ": " + await evaluate("document.body.innerText"));
      }};
      await resize(390, 844);
      await send("Page.addScriptToEvaluateOnNewDocument", {{ source: `try {{ localStorage.setItem("multiagent.gui.language", "es"); }} catch (_) {{}}` }});
      await send("Page.navigate", {{ url: {json.dumps(f"http://127.0.0.1:{server.port}/gui/#token={agy.token}&approval={server.code}")} }});
      await until(`document.querySelector("#ns-composer-input")`, "the page");
      await evaluate(`location.hash = "#new/exec/{AUTHOR}"`);
      await until(`document.querySelector(".ns-apply button")`, "the button");
      cases.push(await evaluate({json.dumps(measure)}));
      await evaluate(`document.querySelector(".ns-apply button").click()`);
      await until(`document.querySelector(".ns-apply-issue")`, "why it did not start");
      cases.push(await evaluate({json.dumps(measure)}));
      await resize(1280, 800);
      await until(`innerWidth === 1280`, "the wide page");
      cases.push(await evaluate({json.dumps(measure)}));
    """
    done = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    clear()
    assert done.returncode == 0, done.stderr
    seen = json.loads(done.stdout)
    assert [case["issue"] for case in seen] == [None, ES["new_session.apply_changes_no_place"], ES["new_session.apply_changes_no_place"]]
    for case in seen:
        width, height, left, right = case["box"]
        assert width >= 44 and height >= 44 and left >= 0 and right >= 0 and case["onTop"] is True, case
        assert case["help"][0] >= 44 and case["help"][1] >= 44 and case["apart"] is True and case["overflow"] <= 0, case
    assert agy.services.tasks.get_task(AUTHOR)["state"] == "needs_changes"      # refused: nothing started

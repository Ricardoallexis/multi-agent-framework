# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EXA-T22 part B: «Stop» in an app's chat line.

While the task runs, the app's tracking line offers «Stop». It asks once («The app stops working. What it already wrote
stays.») and only «Yes, stop» sends the one POST to ``/gui/api/executors/launch/{task_id}/stop``, with an empty body. A double
click is one POST. After it the line says «Stopped»; a reply with ``stopped: false`` is no error and the chat goes on with what
the next read says. The network and the clock are fakes: no app runs here."""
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
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_reopen import REOPEN, REF, TASK_ID
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import run_folder_scene


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
I18N = STATIC_DIR / "i18n"
KEYS = ("new_session.stop", "new_session.stop_confirm", "new_session.stop_yes", "new_session.stopped")


def keys_of(lang: str) -> list[str]:
    text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return re.findall(r'^\s*"(new_session\.[a-z_.]+)"\s*:', text, flags=re.M)


@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_four_texts_exist_once_in_each_language(lang):
    found = keys_of(lang)
    for key in KEYS:
        assert found.count(key) == 1, key
    text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    assert "executor" not in "".join(re.findall(r'"new_session\.stop[a-z_]*"\s*:\s*"([^"]*)"', text)).lower()


def test_the_spanish_texts_are_the_ones_the_card_names():
    text = (I18N / "es" / "new-session.js").read_text(encoding="utf-8")
    assert '"new_session.stop": "Detener"' in text
    assert '"new_session.stop_confirm": "La app deja de trabajar. Lo que ya escribió se queda."' in text
    assert '"new_session.stop_yes": "Sí, detener"' in text
    assert '"new_session.stopped": "Detenida"' in text


SCENE = REOPEN.replace("__REF__", json.dumps(REF)) + r"""
  const STOP_PATH = STATUS_PATH + "/stop";
  let state = "running";
  let stopReply = { stopped: true };
  let stopStatus = 200;
  api.routes["GET " + STATUS_PATH] = () => state === "running" ? reply(statusOf(Date.now() - 60000))
    : state === "paused" ? reply(statusOf(Date.now() - 60000, { state: "paused", status: "paused" }))
    : reply(doneOf(Date.now() - 600000, 250));
  api.routes["POST " + STOP_PATH] = () => { if (stopStatus === 200 && stopReply.stopped) state = "paused"; return reply(stopReply, stopStatus); };
  const stopPosts = () => calls.filter((call) => call.method === "POST" && call.path === STOP_PATH);
  const stopButton = (root, label) => buttonNamed(root, label);
  const confirmBox = (root) => allElements(root).find((node) => node.getAttribute?.("role") === "group"
    && (node.getAttribute("class") || "").includes("ns-stop-confirm"));
"""


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + CLOCK + SCENE + steps)


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_stop_asks_once_and_one_post_is_sent_only_after_yes(mode):
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es", mode: __MODE__ });
      await waitFor(() => Boolean(stopButton(root, "Detener")), "the stop button");
      const before = { posts: stopPosts().length, confirm: Boolean(confirmBox(root)) };
      click(stopButton(root, "Detener"));
      await waitFor(() => Boolean(confirmBox(root)), "the confirmation");
      const asked = { posts: stopPosts().length, text: confirmBox(root).textContent, track: byClass(root, "ns-track").textContent };
      const yes = stopButton(root, "Sí, detener");
      click(yes);
      click(yes);                                         // a double click is still one POST
      await waitFor(() => stopPosts().length >= 1, "the POST");
      await pause(80);
      await waitFor(() => (byClass(root, "ns-track")?.textContent || "").includes("Detenida"), "the stopped line");
      await advance(5000);                                // the next read finds the task paused
      console.log(JSON.stringify({ before, asked, posts: stopPosts().map((c) => c.body), line: byClass(root, "ns-track").textContent,
        button: Boolean(stopButton(root, "Detener")), confirm: Boolean(confirmBox(root)), alerts: alerts(root),
        all: allElements(root).map((n) => n.textContent || "").join(" ") }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["before"] == {"posts": 0, "confirm": False}
    assert out["asked"]["posts"] == 0
    assert "La app deja de trabajar. Lo que ya escribió se queda." in out["asked"]["text"]
    assert out["posts"] == [{}]                          # exactly one POST, with an empty JSON body (never an «actor»)
    assert "Detenida" in out["line"] and out["button"] is False and out["confirm"] is False
    assert out["alerts"] == []


@needs_node
def test_cancel_in_the_confirmation_sends_nothing_and_the_button_comes_back():
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitFor(() => Boolean(stopButton(root, "Detener")), "the stop button");
      click(stopButton(root, "Detener"));
      await waitFor(() => Boolean(confirmBox(root)), "the confirmation");
      click(buttonNamed(confirmBox(root), "Cancelar"));
      await waitFor(() => !confirmBox(root), "closed confirmation");
      console.log(JSON.stringify({ posts: stopPosts().length, button: Boolean(stopButton(root, "Detener")) }));
      render(null, root);
    """)
    assert out == {"posts": 0, "button": True}


@needs_node
@pytest.mark.parametrize("state", ["done", "paused"])
def test_stop_shows_only_while_the_task_is_running(state):
    out = scene(r"""
      state = __STATE__;
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitFor(() => Boolean(byClass(root, "ns-track")) || Boolean(byClass(root, "ns-executor-response")), "the chat");
      await pause(80);
      console.log(JSON.stringify({ button: Boolean(stopButton(root, "Detener")), posts: stopPosts().length }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)))
    assert out == {"button": False, "posts": 0}


@needs_node
def test_stopped_false_is_no_error_and_the_chat_keeps_what_the_next_read_says():
    out = scene(r"""
      stopReply = { stopped: false };
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitFor(() => Boolean(stopButton(root, "Detener")), "the stop button");
      click(stopButton(root, "Detener"));
      await waitFor(() => Boolean(confirmBox(root)), "the confirmation");
      click(stopButton(root, "Sí, detener"));
      await waitFor(() => stopPosts().length === 1, "the POST");
      await pause(80);
      const noError = { alerts: alerts(root), posts: stopPosts().length };
      state = "done";                                     // it had already finished
      await advance(5000);
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the answer");
      console.log(JSON.stringify({ noError, line: stateText(root) || "",
        button: Boolean(stopButton(root, "Detener")), alerts: alerts(root) }));
      render(null, root);
    """)
    assert out["noError"] == {"alerts": [], "posts": 1}
    assert out["button"] is False and out["alerts"] == [] and out["line"].startswith("Listo")


@needs_node
def test_a_failed_stop_shows_the_message_and_offers_the_button_again():
    out = scene(r"""
      stopStatus = 500;
      stopReply = { detail: { code: "boom", message: "The server said no" } };
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitFor(() => Boolean(stopButton(root, "Detener")), "the stop button");
      click(stopButton(root, "Detener"));
      await waitFor(() => Boolean(confirmBox(root)), "the confirmation");
      click(stopButton(root, "Sí, detener"));
      await waitFor(() => Boolean(byClass(root, "ns-stop-error")), "the error");
      console.log(JSON.stringify({ posts: stopPosts().length, error: byClass(root, "ns-stop-error").textContent,
        button: Boolean(stopButton(root, "Detener")), line: byClass(root, "ns-track").textContent }));
      render(null, root);
    """)
    assert out["posts"] == 1 and out["button"] is True and out["error"]
    assert "Detenida" not in out["line"]


@needs_node
def test_english_texts_and_the_simple_mode_say_no_executor_word():
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "en", mode: "simple" });
      await waitFor(() => Boolean(stopButton(root, "Stop")), "the stop button");
      click(stopButton(root, "Stop"));
      await waitFor(() => Boolean(confirmBox(root)), "the confirmation");
      console.log(JSON.stringify({ text: confirmBox(root).childNodes.find((n) => n.localName === "p").textContent, yes: Boolean(stopButton(root, "Yes, stop")) }));
      render(null, root);
    """)
    assert "The app stops working. What it already wrote stays." in out["text"]
    assert out["yes"] is True and "executor" not in out["text"].lower()


@needs_node
@needs_edge
def test_the_round_stop_and_its_question_fit_at_390_pixels(tmp_path):
    # UX-T34: the square sits in the place of «↑», and its question (or its error) opens above it.
    def markup(inside):
        return f"""<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot">Trabajando</div></div>
          <div class="ns-composer-shell"><form class="ns-composer"><textarea rows="2" disabled></textarea>
          <div class="ns-box-controls"><div class="ns-control-slot ns-model-slot"><button class="btn secondary">Codex</button></div>
          <div class="ns-control-slot ns-send-slot"><div class="ns-stop ns-stop-round">
          <button type="button" class="btn ns-send"><span class="sr-only">Detener</span><span class="ns-stop-mark"></span></button>
          {inside}</div></div></div></form></div></div></main>"""
    question = markup("""<div class="ns-stop-confirm" role="group"><p>La app deja de trabajar. Lo que ya escribió se queda.</p>
      <div class="ns-stop-actions"><button class="btn small">Sí, detener</button><button class="btn secondary small">Cancelar</button></div></div>""")
    error = markup('<p class="ns-stop-error message error">The server said no, and it says it in a rather long sentence.</p>')
    body = f"""
      await resize(390, 844);
      for (const markup of {json.dumps([question, error])}) {{
        await load(markup, ".ns-stop");
        cases.push(await evaluate(`(() => {{
          const box = document.querySelector('.ns-stop');
          const buttons = [...box.querySelectorAll('button')];
          const rect = (node) => node.getBoundingClientRect();
          const round = box.querySelector('.ns-send'), over = box.querySelector('.ns-stop-confirm, .ns-stop-error');
          const outside = (node) => !node.classList.contains('sr-only') && (rect(node).right > innerWidth + 0.5 || rect(node).left < -0.5);
          return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth, overflow: over.scrollWidth - over.clientWidth,
            outside: [...box.querySelectorAll('*')].some(outside), above: rect(over).bottom <= rect(round).top,
            circle: Math.abs(rect(round).width - rect(round).height) < 1 && ['50%', '999px'].includes(getComputedStyle(round).borderTopLeftRadius),
            minTarget: Math.min(...buttons.map(b => Math.min(rect(b).width, rect(b).height))) }};
        }})()`));
      }}
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    for measured in json.loads(result.stdout):
        assert measured["pageOverflow"] <= 0 and measured["overflow"] <= 0 and measured["outside"] is False, measured
        assert measured["above"] is True and measured["circle"] is True and measured["minTarget"] >= 44, measured

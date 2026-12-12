# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T41: only a person can accept a submitted app result in its chat."""
from __future__ import annotations

import json
import os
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
JS = STATIC_DIR / "js"


@needs_node
def test_accept_offer_uses_the_tasks_review_rule_and_localized_text():
    script = f"""
      import {{ acceptOffer }} from {json.dumps((JS / 'new-session-model.js').as_uri())};
      import {{ setLanguage }} from {json.dumps((JS / 'i18n.js').as_uri())};
      const output = {{}};
      for (const lang of ['en', 'es']) {{
        setLanguage(lang);
        output[lang] = ['submitted', 'accepted', 'failed', 'cancelled', 'running'].map((state) =>
          acceptOffer({{ state, label: {{ key: 'review' }} }}));
        output[lang].push(acceptOffer({{ state: 'submitted', label: {{ key: 'done' }} }}));
      }}
      console.log(JSON.stringify(output));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    for lang in ("en", "es"):
        offered, accepted, *hidden = output[lang]
        assert offered["show"] is True and offered["text"]
        assert accepted["show"] is True and accepted["text"]
        assert all(item["show"] is False for item in hidden)
    assert output["es"][0]["text"] == "La app terminó. ¿Lo aceptas?"
    assert output["es"][1]["text"] == "Dado por bueno"


SCENE = REOPEN.replace("__REF__", json.dumps(REF)) + r"""
  const TASK_PATH = "/gui/api/tasks/" + TASK_ID;
  let current = { id: TASK_ID, state: "submitted", label: { key: "review" }, revision: 7 };
  let reviewError = 0;
  api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 600000, 250,
    { task: { ...doneOf(Date.now() - 600000, 250).task, state: current.state } }));
  api.routes["GET " + TASK_PATH] = () => reply({ ...current });
  api.routes["POST " + TASK_PATH + "/review"] = (body) => {
    if (reviewError) return reply({ detail: { code: "revision_conflict", message: "Changed" } }, reviewError);
    current = { ...current, state: "accepted", label: { key: "done" }, revision: 8 };
    return reply({ ...current });
  };
  const reviewCalls = () => calls.filter((call) => call.path === TASK_PATH || call.path === TASK_PATH + "/review");
  const offer = (root) => byClass(root, "ns-accept-offer");
  const confirm = (root) => byClass(root, "ns-accept-confirm");
  const reviewPosts = () => reviewCalls().filter((call) => call.method === "POST");
"""


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + CLOCK + SCENE + steps)


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_person_confirms_once_and_the_post_uses_the_fresh_revision(mode):
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es", mode: __MODE__ });
      await waitUntil(() => Boolean(offer(root)), 5000, "the review offer");
      const before = { prompt: offer(root).textContent, calls: reviewCalls().map((c) => c.method), posts: reviewPosts().length };
      if (__MODE__ === "simple") {   // GUI5-T49: simple mode answers in the box; the button is an entry of «＋»
        click(byClass(root, "ns-plus"));
        await waitUntil(() => Boolean(buttonNamed(root, "Dar por bueno")), 5000, "Accept in the + menu");
      }
      click(buttonNamed(root, "Dar por bueno"));
      await waitUntil(() => Boolean(confirm(root)), 5000, "confirmation");
      const opened = { calls: reviewCalls().map((c) => c.method), text: confirm(root).textContent };
      current.revision = 9;
      click(buttonNamed(root, "Sí, dar por bueno"));
      await waitUntil(() => offer(root)?.textContent.includes("Dado por bueno"), 5000, "accepted result");
      const after = { calls: reviewCalls().map((c) => c.method), body: reviewPosts()[0].body,
        button: Boolean(buttonNamed(root, "Dar por bueno")), done: offer(root).textContent };
      console.log(JSON.stringify({ before, opened, after }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["before"]["posts"] == 0
    assert out["opened"]["calls"] == out["before"]["calls"]
    assert "Se cierra la tarea. No se puede deshacer." in out["opened"]["text"]
    assert out["after"]["body"] == {"action": "accept", "expected_revision": 9}
    assert out["after"]["button"] is False and "Dado por bueno" in out["after"]["done"]


@needs_node
def test_cancel_and_conflict_never_retry_the_post_without_a_new_confirmation():
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es", mode: "advanced" });   // GUI5-T49: the button of the bubble
      await waitUntil(() => Boolean(offer(root)), 5000, "the review offer");
      click(buttonNamed(root, "Dar por bueno"));
      await waitUntil(() => Boolean(confirm(root)), 5000, "first confirmation");
      click(buttonNamed(root, "Cancelar"));
      await waitUntil(() => Boolean(buttonNamed(root, "Dar por bueno")), 5000, "cancelled offer");
      const cancelled = reviewPosts().length;
      reviewError = 409;
      click(buttonNamed(root, "Dar por bueno"));
      await waitUntil(() => Boolean(confirm(root)), 5000, "second confirmation");
      click(buttonNamed(root, "Sí, dar por bueno"));
      await waitUntil(() => Boolean(byClass(root, "ns-accept-error")), 5000, "conflict");
      await pause(60);
      console.log(JSON.stringify({ cancelled, posts: reviewPosts().length,
        conflict: byClass(root, "ns-accept-error").textContent, confirmed: Boolean(confirm(root)) }));
      render(null, root);
    """)
    assert out == {"cancelled": 0, "posts": 1,
                   "conflict": "La tarea cambió mientras tanto. Vuelve a mirar.", "confirmed": False}


@needs_node
@pytest.mark.parametrize("state,label,expected", [
    ("accepted", "done", "Dado por bueno"), ("failed", "review", ""),
    ("cancelled", "review", ""), ("running", "review", ""), ("submitted", "done", ""),
])
def test_reopened_chat_only_offers_a_submitted_review(state, label, expected):
    out = scene(r"""
      current.state = __STATE__;
      current.label = { key: __LABEL__ };
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es" });
      await waitUntil(() => Boolean(byClass(root, "ns-executor-response")), 5000, "the answer");
      await pause(70);
      console.log(JSON.stringify({ text: offer(root)?.textContent || "",
        button: Boolean(buttonNamed(root, "Dar por bueno")), posts: reviewPosts().length }));
      render(null, root);
    """.replace("__STATE__", json.dumps(state)).replace("__LABEL__", json.dumps(label)))
    assert expected in out["text"] if expected else out["text"] == ""
    assert out["button"] is False and out["posts"] == 0


@needs_node
def test_another_server_error_keeps_the_offer_and_shows_its_message():
    out = scene(r"""
      const root = await reopen("#new/exec/" + TASK_ID, { lang: "es", mode: "advanced" });   // GUI5-T49: the button of the bubble
      await waitUntil(() => Boolean(offer(root)), 5000, "the review offer");
      reviewError = 422;
      click(buttonNamed(root, "Dar por bueno"));
      await waitUntil(() => Boolean(confirm(root)), 5000, "confirmation");
      click(buttonNamed(root, "Sí, dar por bueno"));
      await waitUntil(() => Boolean(byClass(root, "ns-accept-error")), 5000, "server error");
      console.log(JSON.stringify({ error: byClass(root, "ns-accept-error").textContent,
        button: Boolean(buttonNamed(root, "Dar por bueno")), posts: reviewPosts().length }));
      render(null, root);
    """)
    assert out == {"error": "Changed", "button": True, "posts": 1}


@needs_node
@needs_edge
def test_accept_controls_fit_at_390_pixels(tmp_path):
    markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-accept-offer"><p>La app terminó. ¿Lo das por bueno?</p>
      <div class="ns-accept-confirm"><p>Se cierra la tarea. No se puede deshacer.</p>
      <div class="ns-accept-actions"><button class="btn">Sí, dar por bueno</button>
      <button class="btn secondary">Cancelar</button></div></div></div></div></div></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-accept-actions");
      cases.push(await evaluate(`(() => {{
        const actions = document.querySelector('.ns-accept-actions');
        const buttons = [...actions.querySelectorAll('button')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
          actionsOverflow: actions.scrollWidth - actions.clientWidth,
          minTarget: Math.min(...buttons.map(b => Math.min(b.getBoundingClientRect().width, b.getBoundingClientRect().height))) }};
      }})()`));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)[0]
    assert measured["pageOverflow"] <= 0 and measured["actionsOverflow"] <= 0
    assert measured["minTarget"] >= 44

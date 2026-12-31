# SPDX-License-Identifier: Apache-2.0
"""OFA-T27: an office app can ask bounded questions during review."""
from __future__ import annotations

import functools
import http.server
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

from multiagent.executors.questions import is_gui_chat_task, normalize_questions
from multiagent.gui import STATIC_DIR
from multiagent.services import ApplicationServices
from multiagent.services.app_draft import AppDraftServices
from multiagent.services.office_app_step import read_app_questions
from multiagent.tasks.envelopes import validate_task_result
from edge_gate import EDGE, EdgeServer, needs_edge
from test_ofa_t15 import approved, waiting, world  # noqa: F401
from test_ofa_t29 import steps
from test_ofa_t19a import EDGE_PAGE, EDGE_WALK, JS, NODE, SERVER_JS, SETUP, TEXT, kept, needs_node, page, run_node


SECRET = "sk-test123456789012345678901234567890"
SAVED = ["1. Which choice 1?\n- First\n- Second"]
DELIVERED = {"state": "delivered", "executor_id": "codex_cli", "model": "gpt-6-luna", "attempt": 1, "needs_info": True}
# The shared double of the page is older than the questions: here it also gives the field that the real thread has.
WITH_QUESTIONS = SETUP.replace("...(text.app_notes ? { app_notes: text.app_notes, app_notes_raw: text.app_notes_raw } : {})",
                               "...(text.app_questions ? { app_questions: text.app_questions, app_notes_raw: text.app_notes_raw } : {})")
HELPERS = r"""
  const cards = () => waitUntil(() => byClass("question-cards").length > 0, 4000, "the cards | " + read());
  const other = () => byClass("question-cards-option").at(-1).childNodes.find((node) => node.localName === "input");
  const type = async (value) => { other().value = value; other().emit("input", { target: other(), currentTarget: other() }); await settle(); };
  const pick = async (index) => { byClass("question-cards-option")[index].childNodes[0].emit("change"); await settle(); };
  const submit = () => { const form = allElements(root).find((node) => node.localName === "form" && node.closestClass("question-cards")); form.emit("submit", { target: form }); };
  const go = async () => { submit(); await settle(); };
  const changes = () => server.posts.filter(([url]) => url.endsWith("changes")).map(([, body]) => body.feedback);
"""


def question_page(body, server, *, language="es", storage=None):
    config = {"language": language, "mode": "simple", "storage": storage or {}, "server": server}
    return run_node(WITH_QUESTIONS.replace("__CFG__", json.dumps(config)) + HELPERS + body)


def asking(*questions, **more):
    """A text in review whose app asks these questions."""
    return {"reason": "review", "texts": [{**TEXT, "app_questions": SAVED}], "app": {**DELIVERED, "questions": list(questions)}, **more}


def question(index=1, **more):
    return {"id": f"q{index}", "header": f"Choice {index}", "question": f"Which choice {index}?",
            "options": [{"label": "First", "description": "A short explanation"}, {"label": "Second"}], **more}


def test_only_the_office_launch_can_enable_questions():
    assert is_gui_chat_task("gui-executor-" + "a" * 32)
    assert is_gui_chat_task("office-app-" + "a" * 32)
    assert not is_gui_chat_task("app-draft-" + "a" * 32)
    assert not is_gui_chat_task("office-app-not-an-id")
    assert normalize_questions([question(required=True)])[0]["required"] is True


def test_a_generic_draft_keeps_its_non_question_task_id(world):
    result = AppDraftServices(world.services)._one("codex_cli", "test-model", "Request", "Write", "Draft", "Draft-",
                                                   30, None, None)
    assert result["reason"] == "" and world.calls[0][0]["id"].startswith("app-draft-")


@pytest.mark.parametrize("executor_id", ["claude_cli", "codex_cli", "copilot_cli", "antigravity_cli"])
def test_questions_and_text_are_separate_and_reach_the_next_attempt(world, executor_id):
    run_id = waiting(world)
    world.answer.update(questions=[question(required=True)], risks=["Keep this note."])
    assert approved(world, run_id, {"executor_id": executor_id, "model": "test-model"})[0].json()["reason"] == ""
    assert world.calls[-1][0]["id"].startswith("office-app-")
    entry = steps(world, run_id)[0]
    assert entry["app_questions"] == ["1. Which choice 1?\n- First\n- Second"]
    assert entry["app_notes"]["items"] == ["Keep this note."]
    assert "Which choice" not in str(world.services.runs.get(run_id)["artifacts"][-1]["data"])
    assert read_app_questions(entry["app_notes_raw"]) == entry["app_questions"]
    world.services.runs.request_changes(run_id, "First")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    assert approved(world, run_id, {"executor_id": executor_id, "model": "test-model"})[0].json()["reason"] == ""
    assert "Which choice 1?" in world.blobs[-1]
    assert "Keep this note." not in world.blobs[-1]


def test_questions_without_text_make_a_valid_delivery(world):
    run_id = waiting(world)
    world.answer.update(summary="Missing details", decisions=[], verdict="blocked", questions=[question()])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    data = world.services.runs.get(run_id)["artifacts"][-1]["data"]
    assert "Which choice 1?" in data["content"]


def test_a_text_that_came_in_the_summary_is_not_changed_for_the_questions(world):
    run_id = waiting(world)
    world.answer.update(summary="A title\n\nThe whole text of the app.", decisions=[], questions=[question()])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert world.services.runs.get(run_id)["artifacts"][-1]["data"] == {"title": "A title", "content": "The whole text of the app."}
    assert steps(world, run_id)[0]["app_questions"] == SAVED


def test_what_the_app_says_with_only_questions_is_not_lost(world):
    run_id = waiting(world)
    said = "I need two details before I write the message for the families of the school. " * 3
    world.answer.update(summary=said, decisions=[], verdict="blocked", questions=[question()])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    data = world.services.runs.get(run_id)["artifacts"][-1]["data"]
    assert data["content"] == SAVED[0] and len(data["title"]) <= 120 and (said.strip() + " ").startswith(data["title"] + " ")
    assert steps(world, run_id)[0]["app_notes"]["items"] == [said.strip()]


@pytest.mark.parametrize("chosen", ["The person chose version 1, written by Codex.", "La persona eligió la versión 1, que escribió Codex."])
@pytest.mark.parametrize("risks", [[], ["Keep this note."]])
def test_a_version_that_is_chosen_again_keeps_its_questions_as_they_were(world, chosen, risks):
    run_id = waiting(world)
    world.answer.update(questions=[question(1), question(2)], risks=risks)
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    first = steps(world, run_id)[0]
    world.services.runs.request_changes(run_id, "Use the first")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    response = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers, json={
        "raw_response": json.dumps(world.services.runs.get(run_id)["artifacts"][-1]["data"]), "provider": "app:codex_cli", "model": "test-model",
        "notes": first["app_notes_raw"] + "\n" + chosen})
    assert response.status_code == 200, response.text
    again = steps(world, run_id)[1]
    assert len(first["app_questions"]) == 2 and again["app_questions"] == first["app_questions"]
    assert (again["app_notes"], again["app_notes_raw"]) == (first["app_notes"], first["app_notes_raw"])
    assert "questions" not in world.services.office_app_step.status(run_id)            # they are text now: the box answers them


def test_a_saved_question_or_note_with_a_key_never_reaches_the_page(world):
    run_id = waiting(world)
    response = world.client.post(f"/gui/api/runs/{run_id}/human-submit", headers=world.headers, json={
        "raw_response": json.dumps({"title": "A title", "content": "A text."}), "provider": "app:codex_cli", "model": "test-model",
        "notes": f"Questions from the app:\n1. Is it {SECRET}?\n- Yes\n- No\n\n{SAVED[0].replace('1. ', '2. ')}\nNotes from the app:\n- Use {SECRET}"})
    assert response.status_code == 200, response.text
    entry = steps(world, run_id)[0]
    assert SECRET not in json.dumps(entry) and entry["app_questions"] == ["2. Which choice 1?\n- First\n- Second"]
    assert entry["app_notes"] == {"items": [], "omitted": 0, "withheld": 1}


def test_a_question_with_a_key_is_never_a_card(world):
    run_id = waiting(world)
    result = {"base_commit": "a" * 40, "patch": None, "summary": "A title", "decisions": ["A text."], "tests_not_run": [], "requests": [],
              "questions": [question(1, options=[{"label": SECRET}, {"label": "Second"}]), question(2)]}
    world.answer.update(validate_task_result(result, task_id="office-app-" + "a" * 32, attempt=1, agent="codex_cli"))   # as submit_result
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert [item["question"] for item in world.services.office_app_step.status(run_id)["questions"]] == ["Which choice 2?"]
    assert SECRET not in json.dumps(steps(world, run_id)) and steps(world, run_id)[0]["app_questions"] == ["1. Which choice 2?\n- First\n- Second"]


def test_a_question_about_a_long_name_of_a_file_stays_as_text_and_does_not_stop_the_next_version(world):
    run_id, name = waiting(world), "minutes-of-the-meeting-2026-12-30-final-version.docx"
    world.answer.update(questions=[question(options=[{"label": name}, {"label": "Another one"}])])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert world.services.office_app_step.status(run_id)["questions"][0]["options"][0]["label"] == name
    assert steps(world, run_id)[0]["app_questions"] == [f"1. Which choice 1?\n- {name}\n- Another one"]
    world.services.runs.request_changes(run_id, "Choice 1: Another one")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""


def test_malformed_questions_do_not_break_a_text(world):
    run_id = waiting(world)
    world.answer.update(questions=[{}, {"question": "No options", "options": []}])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert "app_questions" not in steps(world, run_id)[0]
    world.services.runs.request_changes(run_id, "Again")
    assert world.services.runs._bundle_runtime("pilot-office__writing").worker.process_once()
    world.answer.update(questions="not a list")
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    assert "app_questions" not in steps(world, run_id)[1]


def test_four_questions_take_priority_over_notes_and_are_optional(world):
    run_id = waiting(world)
    world.answer.update(questions=[question(index) for index in range(1, 6)], risks=["n" * 300] * 12)
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    entry = steps(world, run_id)[0]
    assert len(entry["app_questions"]) == 4
    assert len(entry["app_notes_raw"]) <= 4000
    assert entry["app_notes"]["omitted"] > 0
    status = world.services.office_app_step.status(run_id)
    assert len(status["questions"]) == 4 and all(not item["required"] for item in status["questions"])


def test_restart_keeps_question_text_without_cards(world):
    run_id = waiting(world)
    world.answer.update(questions=[question(required=True)])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    reopened = ApplicationServices.create(world.services.settings, dry_run=True)
    try:
        assert "questions" not in reopened.office_app_step.status(run_id)
        from multiagent.gui.threads_api import build_thread
        saved = [entry for entry in build_thread(reopened, reopened.runs.get(run_id))["entries"] if entry["kind"] == "step"][0]
        assert "Which choice 1?" in saved["app_questions"][0]
    finally:
        reopened.bundle_scans.close()
        reopened.runs.close()


def test_a_secret_answer_is_rejected_before_another_app_run(world):
    run_id = waiting(world)
    world.answer.update(questions=[question()])
    assert approved(world, run_id, {"executor_id": "codex_cli"})[0].json()["reason"] == ""
    response = world.client.post(f"/gui/api/runs/{run_id}/changes", headers=world.headers,
                                 json={"feedback": SECRET})
    assert response.status_code == 422 and response.json()["detail"]["details"]["reason"] == "secret_in_change"
    assert len(world.calls) == 1 and world.services.runs.get(run_id)["waiting_reason"] == "review"


@needs_node
@pytest.mark.parametrize("language,skip,said,quota", [("es", "Omitir", "omitida", "usa su cupo otra vez"),
                                                      ("en", "Skip", "skipped", "uses its usage limit again")])
def test_cards_skip_a_required_question_and_send_a_change(language, skip, said, quota):
    out = question_page(r"""
      await show(); await cards(); const visible = read(); press(__SKIP__);
      await waitUntil(() => changes().length, 4000, "the change"); await settle(); done({ sent: changes(), visible });
    """.replace("__SKIP__", json.dumps(skip)), asking(question(required=False)), language=language)
    assert len(out["sent"]) == 1 and said in out["sent"][0]
    assert quota in out["visible"]


@needs_node
def test_a_double_click_sends_one_change_and_one_launch():
    out = question_page(r"""
      await show(); await cards(); await pick(1); submit(); submit();
      await waitUntil(() => server.gate, 4000, "the app"); await settle();
      done({ sent: changes(), launches: server.posts.filter(([url, body]) => url.endsWith("app-step") && body.approval_id).length });
    """, asking(question()))
    assert len(out["sent"]) == 1 and "Choice 1: Second" in out["sent"][0] and out["launches"] == 1


@needs_node
def test_with_the_keyboard_the_box_of_another_answer_does_not_take_away_the_option():
    out = question_page(r"""
      await show(); await cards(); await pick(0);
      other().emit("focus", { target: other() }); await settle(); await go(); const second = [read(focused), changes().length];
      await type("My own answer"); await go(); const review = [read(byClass("question-cards")[0]), read(focused)];
      press("Cambiar"); await settle(); const again = read(focused); await go(); const back = read(focused);
      await go(); await waitUntil(() => changes().length, 4000, "the change"); await settle();
      done({ second, review, again, back, sent: changes() });
    """, asking(question(1), question(2)))
    assert out["second"] == ["Which choice 2?", 0]                      # the focus goes with the person, and nothing is sent yet
    assert "First" in out["review"][0] and "My own answer" in out["review"][0]
    assert out["review"][1] == out["back"] == "¿Está bien así?" and out["again"] == "Which choice 1?"
    assert len(out["sent"]) == 1 and "Choice 1: First\n- Choice 2: My own answer" in out["sent"][0]


@needs_node
def test_an_answer_is_asked_for_before_going_on_and_the_reason_of_the_app_is_read():
    out = question_page(r"""
      await show(); await cards(); const first = read(byClass("question-cards")[0]); await go(); const held = read(byClass("question-cards")[0]);
      const bold = primary(); done({ first, held, bold, sent: changes() });
    """, asking(question(recommended=0, why="It is what you said before.")))
    assert "Recomendada" in out["first"] and "Por qué: It is what you said before." in out["first"]
    assert "Si la omites, se envía ya y usará «First»." in out["first"]
    assert "Elige una opción, escribe tu respuesta u omítela." in out["held"] and out["sent"] == []
    assert out["bold"] == ["Enviar"]                                   # one main button on the screen


@needs_node
def test_four_long_answers_use_the_office_change_limit():
    out = question_page(r"""
      await show(); await cards();
      for (let index = 1; index <= 4; index += 1) { await type("a".repeat(__LONG__)); await go(); }
      await go(); const tried = [changes().length, read(byClass("question-cards")[0])];
      press("Cambiar"); await settle(); await type("a".repeat(700)); await go(); await go();
      await waitUntil(() => changes().length, 4000, "the change"); await settle(); done({ tried, sent: changes() });
    """.replace("__LONG__", "1000"), asking(*[question(index) for index in range(1, 5)]))
    assert out["tried"][0] == 0 and "caben hasta 4000 caracteres" in out["tried"][1] and "a" * 1000 in out["tried"][1]
    assert len(out["sent"]) == 1 and 3500 < len(out["sent"][0]) <= 4000


@needs_node
def test_what_was_answered_and_not_sent_is_there_after_another_page_and_a_lost_connection():
    out = question_page(r"""
      await show(); await cards(); await pick(1); await go(); await type("Half an answer");
      render(null, root); await settle(); await show(); await cards(); const back = other().value;
      server.down = true; await go(); await go(); await has("No se envió"); const lost = [changes().length, read(byClass("question-cards")[0])];
      server.down = false; await go(); await waitUntil(() => changes().length, 4000, "the change"); await settle();
      done({ back, lost, sent: changes() });
    """, asking(question(1), question(2)))
    assert out["back"] == "Half an answer" and out["lost"][0] == 0 and "Half an answer" in out["lost"][1]
    assert len(out["sent"]) == 1 and "Choice 1: Second\n- Choice 2: Half an answer" in out["sent"][0]


@needs_node
def test_an_app_without_quota_does_not_lose_the_answers():
    out = question_page(r"""
      await show(); await cards(); await pick(1); await go();
      await has("Intentar otra vez"); const after = [read(), byClass("question-cards").length];
      done({ after, sent: changes() });
    """, asking(question(), refuse="limit_reached"))
    assert len(out["sent"]) == 1 and "Choice 1: Second" in out["after"][0] and out["after"][1] == 0


@needs_node
def test_only_the_text_that_waits_asks_for_the_answers():
    texts = [{**TEXT, "app_questions": SAVED}, {**TEXT, "content": "Otro texto.", "app_questions": ["1. Which choice 2?\n- First\n- Second"]}]
    out = question_page("await show(); await waitUntil(() => buttons().includes('Usar este texto'), 4000, 'the review'); done({ text: read(), boxes: count('Contesta estas preguntas en la caja de abajo'), bold: primary() });",
                        {"reason": "review", "attempt": 2, "texts": texts, "changes": ["First"]})
    assert "Which choice 1?" in out["text"] and out["boxes"] == 1 and out["bold"] == ["Pedir un cambio"]
    only = {**TEXT, "content": SAVED[0], "app_questions": SAVED}
    alone = question_page("await show(); await waitUntil(() => buttons().includes('Usar este texto'), 4000, 'the review'); done({ asked: count('Which choice 1?'), boxes: count('Contesta estas preguntas en la caja de abajo') });",
                          {"reason": "review", "texts": [only]})
    assert alone["asked"] == alone["boxes"] == 1
    ended = question_page("await show(); await waitUntil(() => buttons().includes('Copiar texto'), 4000, 'the end'); done({ boxes: count('Pedir un cambio') });",
                          {"status": "completed", "pause": False, "texts": [texts[0]]})
    assert ended["boxes"] == 0                                           # there is no change to ask for in a job that ended


@needs_node
def test_internal_office_app_sessions_stay_out_of_the_chat_list():
    uri = (JS / "sidebar-model.js").as_uri()
    out = run_node(f'''const {{ isInternalDraft }} = await import({json.dumps(uri)});
      const id = "a".repeat(32);
      process.stdout.write(JSON.stringify({{
        office: isInternalDraft({{ task_ids: ["office-app-" + id] }}),
        folder: isInternalDraft({{ cwd: "/tmp/task-office-app-" + id }}),
        personal: isInternalDraft({{ cwd: "/tmp/my-office-app-notes" }})
      }}));''')
    assert out == {"office": True, "folder": True, "personal": False}


@needs_node
def test_a_rejected_secret_answer_stays_in_the_cards():
    refused = ('server.fetch = globalThis.fetch = ((next) => async (path, options = {}) => String(path).endsWith("/changes") && options.body.includes("sk-test") '
               '? (server.posts.push(["runs/run-1/changes", JSON.parse(options.body)]), { ok: false, status: 422, json: async () => ({ detail: { code: "invalid_request", '
               'message: "raw server text", details: { reason: "secret_in_change" } } }) }) : next(path, options))(server.fetch);')
    out = question_page(refused + r"""await show(); await cards(); await type(__SECRET__); await go(); await has("parece llevar una contraseña");
      const held = [other().value, byClass("question-cards").length, changes().length, read().includes("raw server text")];
      await type("Another one"); await go(); await waitUntil(() => changes().length === 2, 4000, "the change"); await settle(); done({ held, last: changes().at(-1) });
    """.replace("__SECRET__", json.dumps(SECRET)), asking(question()))
    assert out["held"] == [SECRET, 1, 1, False] and "Choice 1: Another one" in out["last"]


@needs_node
def test_without_review_or_after_restart_questions_remain_plain_text():
    saved = {**TEXT, "app_questions": SAVED}
    script = r"""await show(); await has("Which choice 1?");
      if (buttons().includes("Copiar texto")) { press("Copiar texto"); await settle(); }
      done({ text: read(), cards: byClass("question-cards").length, copied });"""
    ended = question_page(script, {"status": "completed", "pause": False, "texts": [saved], "app": DELIVERED},
                          storage=kept(phase="done", stepId="write_draft", needsInfo=True))
    restarted = question_page(script, {"reason": "review", "texts": [saved]})
    assert ended["cards"] == restarted["cards"] == 0
    assert "Which choice 1?" in ended["text"] and "Which choice 1?" in restarted["text"]
    assert ended["copied"] == [TEXT["content"]]
    only = {**saved, "content": saved["app_questions"][0]}
    question_only = question_page(script, {"status": "completed", "pause": False, "texts": [only], "app": DELIVERED},
                                  storage=kept(phase="done", stepId="write_draft", needsInfo=True))
    assert question_only["text"].count("Which choice 1?") == 1
    assert question_only["copied"] == [only["content"]]


@needs_node
@needs_edge
def test_in_edge_the_questions_fit_a_phone_and_work_with_the_keyboard(tmp_path):
    sheets = "".join(re.findall(r'<link rel="stylesheet"[^>]*>', (STATIC_DIR / "index.html").read_text(encoding="utf-8")))
    body = EDGE_PAGE.replace("__SHEETS__", sheets).replace("__SERVER__", SERVER_JS).encode("utf-8")

    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def guess_type(self, path):
            return {".js": "text/javascript", ".css": "text/css"}.get(Path(str(path)).suffix.lower()) or super().guess_type(path)

        def translate_path(self, path):
            return super().translate_path(path.removeprefix("/gui/static"))

        def do_GET(self):
            if self.path.split("?")[0] != "/t27.html":
                return super().do_GET()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    markup = '<img src=x onerror="window.hacked=1"><b>x</b>'
    config = asking(question(question="Which of these long choices works for the private pilot " + "today " * 18 + "?", recommended=0, why="Preparación" * 9),
                    question(2, options=[{"label": markup, "description": markup}, {"label": "Preparación" * 5}]), question(3))
    walk = EDGE_WALK.split("  const measure = `", 1)[0] + r"""
  const cfg = __CFG__, cases = [], out = {};
  const measure = `(() => {
    const visible = (el) => el.getClientRects().length > 0;
    const targets = [...document.querySelectorAll(".question-cards label, .question-cards .btn, .question-cards input[type=text]")]
      .filter(visible).map((el) => { const r = el.getBoundingClientRect(); return { text: el.textContent.trim().slice(0, 30), w: r.width, h: r.height }; });
    // The radio, the first line of its text and its row: the same measures as the other radios of the GUI (test_gui5_t69.py).
    const radios = [...document.querySelectorAll('.question-cards input[type="radio"]')].map((input) => {
      const range = document.createRange(); range.selectNodeContents(input.nextElementSibling);
      const dot = input.getBoundingClientRect(), line = range.getClientRects()[0];
      return { width: dot.width, height: dot.height, off: dot.y + dot.height / 2 - line.y - line.height / 2, gap: input.nextElementSibling.getBoundingClientRect().x - dot.right }; });
    return { overflow: document.documentElement.scrollWidth - innerWidth, radios, targets: targets.length, small: targets.filter((r) => r.w < 43.9 || r.h < 43.9),
      wide: [...document.querySelectorAll(".question-cards *")].filter(visible).filter((el) => el.getBoundingClientRect().right > innerWidth + 0.5).map((el) => el.className || el.localName) };
  })()`;
  const key = async (name, code, text) => { for (const type of [text ? "keyDown" : "rawKeyDown", "keyUp"])
    await send("Input.dispatchKeyEvent", { type, key: name, code: name === " " ? "Space" : name, windowsVirtualKeyCode: code, ...(text && type === "keyDown" ? { text } : {}) }); };
  const tab = () => key("Tab", 9), enter = () => key("Enter", 13, "\r"), space = () => key(" ", 32, " ");
  const active = () => evaluate(`document.activeElement.innerText || document.activeElement.getAttribute("aria-label") || document.activeElement.value`);
  const title = (text) => until(`document.activeElement?.innerText === ${JSON.stringify(text)}`, text);
  let visit = 0;
  const draw = async (width, help) => {     // loaded again: a page keeps what was answered and not sent
    visit += 1; await send("Page.navigate", { url: `${url}?${visit}` }); await until(`window.ready && location.search === "?${visit}"`, "the page again");
    await send("Emulation.setDeviceMetricsOverride", { width, height: 812, deviceScaleFactor: 1, mobile: true });
    await evaluate(`window.show(${JSON.stringify(cfg)}, "es", "${help}")`); await until(`document.querySelector(".question-cards-option")`, "the questions"); };
  for (const width of [390, 375]) for (const help of ["off", "on"]) {
    await draw(width, help);
    for (const moment of ["first", "second", "third", "review"]) {
      await pause(60); cases.push({ width, help, moment, ...await evaluate(measure) });
      if (process.argv[4]) writeFileSync(`${process.argv[4]}/t27-${width}-${help}-${moment}.png`, Buffer.from((await send("Page.captureScreenshot")).data, "base64"));
      if (moment !== "review") { const at = await evaluate(`document.querySelector(".question-cards-step").innerText`);
        await evaluate(`[...document.querySelectorAll(".question-cards .btn")].find((el) => el.innerText.trim() === "Omitir").click()`);
        await until(`document.querySelector(".question-cards-step").innerText !== ${JSON.stringify(at)}`, "the next one"); }
    }
  }
  // With the keyboard alone: an option, a text and the review. Going through the box of another answer changes nothing.
  await draw(390, "off");
  out.quiet = await evaluate("document.activeElement === document.body");
  await evaluate(`document.querySelector(".question-cards legend").focus()`);
  await tab(); await space(); await tab(); out.box = await evaluate("document.activeElement.type");
  await tab(); out.skip = await active(); await tab(); out.next = await active(); await enter();
  await title("Which choice 2?"); out.markup = await evaluate(`[document.querySelectorAll(".question-cards img, .question-cards b").length, Boolean(window.hacked), document.querySelector(".question-cards").innerText]`);
  await tab(); await tab(); await send("Input.insertText", { text: "Mi respuesta" }); await enter();
  await title("Which choice 3?"); await tab(); await space(); await enter(); await title("¿Está bien así?");
  out.unsent = await evaluate("window.server.posts.length");
  for (let n = 0; n < 5; n += 1) await tab();
  out.send = await active(); await enter(); await enter();
  await until("window.server.gate", "the app"); await pause(150); out.after = await evaluate("document.activeElement.id");
  out.sent = await evaluate(`window.server.posts.filter(([url]) => url.endsWith("changes")).map(([, body]) => body.feedback)`);
  console.log(JSON.stringify({ cases, problems, ...out }));
} finally { ws?.close(); await closeEdge(browser, port); }
""".replace("__CFG__", json.dumps(config).replace("<", "\\u003c"))
    server = EdgeServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(STATIC_DIR)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        done = subprocess.run([NODE, "--input-type=module", "-e", walk,
                               f"http://127.0.0.1:{server.server_address[1]}/t27.html", str(EDGE),
                               str(tmp_path / "edge-profile"), os.environ.get("MAF_EDGE_SHOTS", "")],
                              capture_output=True, text=True, encoding="utf-8", timeout=150)
    finally:
        server.shutdown()
        server.server_close()
    assert done.returncode == 0, done.stderr
    measured = json.loads(done.stdout)
    assert not measured["problems"]
    assert len(measured["cases"]) == 16
    for case in measured["cases"]:
        assert case["overflow"] <= 0 and case["wide"] == [] and case["small"] == [] and case["targets"] >= 5, case
        assert len(case["radios"]) == (0 if case["moment"] == "review" else 3), case
        for radio in case["radios"]:
            assert 18 <= radio["width"] <= 24 and radio["width"] == radio["height"] and abs(radio["off"]) <= 1.5 and 0 < radio["gap"] <= 12, (case, radio)
    assert measured["quiet"] is True                                     # the cards appear and take no focus
    assert (measured["box"], measured["skip"], measured["next"], measured["send"]) == ("text", "Omitir", "Siguiente", "Enviar")
    tags, hacked, text = measured["markup"]
    assert tags == 0 and hacked is False and markup in text              # what an app writes is text, also when it looks like a page
    assert measured["unsent"] == 0 and measured["after"] == "thread-inbox-text"
    assert measured["sent"] == ["Respuestas a tus preguntas:\n- Choice 1: First\n- Choice 2: Mi respuesta\n- Choice 3: First"]

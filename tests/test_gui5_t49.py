# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T49: accept or ask for a review by writing in the box, with a suggested text in gray, and the visible part of the
review chain (ORQ-T72a/b).

When the app ends, the chat asks in one line and the empty box shows a suggestion in gray («Yes, I accept it», or «Have
Copilot review it» when the rule of the model says so). Right arrow or Tab writes it and Enter sends it. A typed request
for a review names the app, the model and the rounds; one line says what was understood and what it may spend, and its one
confirmation launches the chain. The author's analysis, the automatic steps and the stops are lines of the author's chat.
Today's buttons stay in advanced mode and in «＋». The network and the clock are fakes; no real app runs."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui5_t40 import SCENE as REVIEW_SCENE
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import FOLDER_SCENE


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
ROOT = Path(__file__).resolve().parents[1]
I18N = {lang: STATIC_DIR / "i18n" / lang / "new-session.js" for lang in ("en", "es")}


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def texts(lang: str) -> dict[str, str]:
    return dict(re.findall(r'^  "([^"]+)": "((?:[^"\\]|\\.)*)",$', I18N[lang].read_text(encoding="utf-8"), re.M))


# --- the pure model --------------------------------------------------------------------------------------------------

@needs_node
def test_a_review_is_suggested_only_for_long_or_large_edits_or_when_the_message_asked_for_it():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const rule = (facts) => { const r = m.reviewSuggestion(facts); return [r.review, r.reason]; };
      console.log(JSON.stringify({
        short: rule({ permission: "read", files: 0, minutes: 4, tokens: 18500, request: "Fix the page title" }),
        longEdit: rule({ permission: "write", files: 2, minutes: 11, tokens: 18500, request: "Fix the page title" }),
        tenMinutes: rule({ permission: "write", files: 1, minutes: 10, tokens: 0, request: "" }),
        nineMinutes: rule({ permission: "write", files: 2, minutes: 9.9, tokens: 999999, request: "" }),
        manyTokens: rule({ permission: "write", files: 1, minutes: 2, tokens: 1000000, request: "" }),
        fiveFiles: rule({ permission: "write", files: 5, minutes: 2, tokens: 10, request: "" }),
        longReadOnly: rule({ permission: "read", files: 6, minutes: 30, tokens: 2000000, request: "Fix it" }),
        longNoFiles: rule({ permission: "write", files: 0, minutes: 30, tokens: 2000000, request: "Fix it" }),
        askedEs: rule({ permission: "read", files: 0, minutes: 1, tokens: 0, request: "Arregla el título y que lo revise alguien" }),
        askedEs2: rule({ permission: "read", files: 0, minutes: 1, tokens: 0, request: "Haz una revisión del sitio" }),
        askedEn: rule({ permission: "", files: 0, minutes: 1, tokens: 0, request: "Fix the footer and review the links" }),
        empty: rule(),
      }));
    """)
    assert out["short"] == [False, ""] and out["empty"] == [False, ""]
    assert out["longEdit"] == [True, "work"] and out["tenMinutes"] == [True, "work"]
    assert out["nineMinutes"] == [False, ""]
    assert out["manyTokens"] == [True, "work"] and out["fiveFiles"] == [True, "work"]
    assert out["longReadOnly"] == [False, ""] and out["longNoFiles"] == [False, ""]      # read only, or nothing changed
    assert out["askedEs"] == [True, "asked"] and out["askedEs2"] == [True, "asked"] and out["askedEn"] == [True, "asked"]


@needs_node
def test_a_typed_sentence_is_an_acceptance_a_review_request_a_change_or_a_plain_message():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const each = (stage, list) => list.map((text) => m.decisionIntent(text, stage));
      console.log(JSON.stringify({
        accept: each("result", ["sí", "Si", "acepto", "Sí, lo acepto", "yes", "Accept", "Yes, I accept it", "  SÍ.  "]),
        review: each("result", ["que lo revise Copilot", "Revísalo con Codex", "review with Claude", "que lo revise agy",
          "revísenlo entre ustedes, máximo 2 veces", "Que lo revise Copilot con gpt-6-luna", "review it with Copilot"]),
        message: each("result", ["arregla el título", "fix the title", "", "no", "sí, pero cambia el pie"]),
        decide: each("decide", ["sí", "Aplica lo recomendado", "aplica la 1 y la 3", "que lo revise Copilot", "yes"]),
        confirm: each("confirm", ["Confirmar", "sí", "confirm", "yes", "arregla el título", "que lo revise Codex"]),
        busy: each("busy", ["sí", "que lo revise Copilot", "arregla el título"]),
        none: each("", ["sí", "que lo revise Copilot"]),
      }));
    """)
    assert set(out["accept"]) == {"accept"}
    assert set(out["review"]) == {"review"}
    assert set(out["message"]) == {"message"}
    assert out["decide"] == ["accept", "changes", "changes", "changes", "accept"]       # with a review back, any other text asks for changes
    assert out["confirm"] == ["confirm", "confirm", "confirm", "confirm", "message", "review"]
    assert out["busy"] == ["accept", "review", "message"]
    assert out["none"] == ["message", "message"]


@needs_node
def test_only_an_explicit_request_asks_for_a_review_and_a_question_after_a_review_is_a_message():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const each = (stage, list) => list.map((text) => m.decisionIntent(text, stage));
      const app = (id, label, models) => ({ id, label, models, available: true });
      const apps = [app("codex_cli", "Codex", ["gpt-6-sol"]), app("copilot_cli", "Copilot", ["gpt-6-luna", "gemini-3.8-flash"])];
      const ask = (text) => m.reviewRequest(text, apps, { executorId: "codex_cli", model: "gpt-6-sol" });
      console.log(JSON.stringify({
        notAsked: each("result", ["I have nothing to review", "no hay nada que revisar", "revisé el título", "the review looks fine",
          "sí, pero cambia el título", "let me review the plan first", "ask me before you review anything", "I have to review this myself",
          "quiero que revise el título otra vez", "no lo revises", "No quiero que lo revisen", "quiero que lo revises otra vez", "The review with Copilot was helpful",
          "don't have Copilot review it", "I think Copilot should not review it", "do not ask Copilot to review it",
          "nunca que lo revise Copilot", "please don't review it with Copilot"]),
        asked: each("result", ["Have Copilot review it", "ask Copilot to review it", "let Copilot review this", "que lo revise Copilot",
          "please have Copilot review it", "pídele una revisión a Copilot", "Could you have Copilot review it?",
          "¿Puedes pedirle a Copilot que lo revise?", "por favor, que lo revise Copilot", "could you please ask Copilot to review it",
          "Podrías revisarlo con Copilot", "Quiero que lo revise Copilot", "me gustaría que lo revise Copilot", "would you review it with Copilot?"]),
        politeAfterReview: each("decide", ["Could you have Copilot review it?", "que lo revise Copilot", "¿Puedes pedirle a Copilot que lo revise?"]),
        questions: each("decide", ["¿qué significa la 2?", "why the second one?", "Qué cambia con la 1", "cómo quedaría el pie",
          "por qué la 3", "what does the first one change", "how long would it take", "y si no aplico ninguna?"]),
        changes: each("decide", ["aplica la 1 y la 3", "que lo revise Copilot", "cambia el pie como dice la 2"]),
        bare: ask("review with Copilot gpt-9"),
        bareEs: ask("que lo revise Copilot gpt-9"),
        listed: ask("review with Copilot gemini-3.8-flash"),
        polite: ask("que lo revise Copilot por favor"),
      }));
    """)
    assert set(out["notAsked"]) == {"message"}
    assert set(out["asked"]) == {"review"}
    # After a review, an explicit request wins over its question form: it is handled as the same request without it.
    assert set(out["politeAfterReview"]) == {"changes"}
    assert set(out["questions"]) == {"message"}            # a question is no request for changes: it goes to the app
    assert set(out["changes"]) == {"changes"}
    for found in (out["bare"], out["bareEs"]):             # a model the app does not list launches nothing, with or without «with»
        assert found["ok"] is False and found["problem"] == "unknown_model" and found["name"] == "gpt-9"
    assert out["listed"]["ok"] is True and out["listed"]["model"] == "gemini-3.8-flash"
    assert out["polite"]["ok"] is True and out["polite"]["model"] == "gpt-6-luna"


@needs_node
def test_a_review_request_names_the_app_its_model_and_the_rounds_or_says_what_it_did_not_understand():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const app = (id, label, models, available = true) => ({ id, label, models, available });
      const codex = app("codex_cli", "Codex", ["gpt-6-sol", "gpt-6-luna"]);
      const copilot = app("copilot_cli", "Copilot", ["gpt-6-luna", "gemini-3.8-flash"]);
      const claude = app("claude_cli", "Claude", ["claude-opus-5", "claude-fable-5"]);
      const agy = app("antigravity_cli", "Antigravity (agy)", ["g1-pro"], false);
      const apps = [claude, codex, copilot, agy];
      const author = { executorId: "codex_cli", model: "gpt-6-sol" };
      const ask = (text, list = apps, by = author) => m.reviewRequest(text, list, by);
      console.log(JSON.stringify({
        choices: m.reviewChoices(apps, author).map((c) => [c.id, c.models]),
        plain: ask("que lo revise Copilot"),
        withModel: ask("Que lo revise Copilot con gemini-3.8-flash"),
        english: ask("review with Claude Fable"),
        sameApp: ask("revísalo con Codex"),
        sameAppModel: ask("que lo revise Codex con gpt-6-luna"),
        sameModel: ask("que lo revise Codex con gpt-6-sol"),
        unknownModel: ask("que lo revise Copilot con gpt-9"),
        off: ask("que lo revise agy"),
        unknown: ask("que lo revise Pepito"),
        someone: ask("que lo revise alguien"),
        two: ask("que lo revisen Copilot y Claude"),
        between: ask("revísenlo entre ustedes"),
        max2: ask("revísenlo entre ustedes, máximo 2 veces"),
        upTo3: ask("que lo revise Copilot hasta 3 vueltas"),
        four: ask("que lo revise Claude, 4 revisiones"),
        nine: ask("review with Copilot, up to 9 rounds"),
        alone: ask("que lo revise Copilot", [app("codex_cli", "Codex", ["gpt-6-sol"]), app("copilot_cli", "Copilot", ["gpt-6-luna"], false)]),
        nobody: ask("que lo revise alguien", [app("codex_cli", "Codex", ["gpt-6-sol"])]),
        rounds: ["que lo revise Copilot", "entre ustedes", "hasta 2 vueltas", "hasta 3 veces", "máximo 4", "5 revisiones", "máximo 0",
          "up to 2 rounds", "at most 3"].map((text) => m.reviewRounds(text).rounds),
        turns: [m.chainTurns(true, 0), m.chainTurns(true, 2), m.chainTurns(false, 0), m.chainTurns(true, 5)],
      }));
    """)
    # Criterion 9: the author's own app only with another model; every other active app with its models.
    assert out["choices"] == [["claude_cli", ["claude-opus-5", "claude-fable-5"]], ["codex_cli", ["gpt-6-luna"]],
                              ["copilot_cli", ["gpt-6-luna", "gemini-3.8-flash"]]]
    assert out["plain"] == {"ok": True, "executorId": "copilot_cli", "model": "gpt-6-luna", "label": "Copilot",
                            "rounds": 0, "defaulted": False, "capped": False}
    assert out["withModel"]["ok"] is True and out["withModel"]["model"] == "gemini-3.8-flash"
    assert out["english"]["ok"] is True and (out["english"]["executorId"], out["english"]["model"]) == ("claude_cli", "claude-fable-5")
    assert (out["sameApp"]["executorId"], out["sameApp"]["model"]) == ("codex_cli", "gpt-6-luna")
    assert out["sameAppModel"]["model"] == "gpt-6-luna"
    assert out["sameModel"]["ok"] is False and out["sameModel"]["problem"] == "same_model"
    assert out["unknownModel"]["ok"] is False and out["unknownModel"]["problem"] == "unknown_model" and out["unknownModel"]["name"] == "gpt-9"
    assert out["off"]["ok"] is False and out["off"]["problem"] == "app_unavailable" and out["off"]["name"] == "Antigravity (agy)"
    assert out["off"]["propose"] == {"executorId": "claude_cli", "model": "claude-opus-5", "label": "Claude"}
    assert out["unknown"]["ok"] is False and out["unknown"]["problem"] == "unknown_app" and out["unknown"]["name"] == "pepito"
    assert out["someone"]["ok"] is True and out["someone"]["executorId"] == "claude_cli"          # nobody named: the first other app
    assert out["two"]["ok"] is False and out["two"]["problem"] == "two_reviewers" and out["two"]["propose"]["label"] == "Claude"
    assert (out["between"]["ok"], out["between"]["rounds"], out["between"]["defaulted"]) == (True, 1, True)
    assert (out["max2"]["rounds"], out["max2"]["defaulted"]) == (2, False)
    assert (out["upTo3"]["executorId"], out["upTo3"]["rounds"], out["upTo3"]["model"]) == ("copilot_cli", 3, "gpt-6-luna")
    assert (out["four"]["executorId"], out["four"]["rounds"]) == ("claude_cli", 4)
    assert (out["nine"]["rounds"], out["nine"]["capped"]) == (5, True)
    assert out["alone"] == {"ok": False, "problem": "none", "name": "Copilot", "propose": None}
    assert out["nobody"] == {"ok": False, "problem": "none", "name": "", "propose": None}
    assert out["rounds"] == [0, 1, 2, 3, 4, 5, 1, 2, 3]
    assert out["turns"] == [2, 6, 1, 12]


@needs_node
def test_the_line_to_confirm_says_who_reviews_what_follows_and_the_most_it_spends_in_both_languages():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const names = { reviewer: "Copilot (gpt-6-luna)", author: "Codex" };
        result[lang] = {
          once: m.chainPlanText({ ...names, rounds: 0 }),
          two: m.chainPlanText({ ...names, rounds: 2 }),
          one: m.chainPlanText({ ...names, rounds: 1, defaulted: true }),
          capped: m.chainPlanText({ ...names, rounds: 5, capped: true }),
          steps: ["analyzing", "applying", "reviewing"].map((step) => m.chainLine({ step, stop: null, round: 1, rounds: 2 }, names)),
          first: m.chainLine({ step: "reviewing", stop: null, round: 0, rounds: 2 }, names),
          waiting: m.chainLine({ step: "waiting_person", stop: null, round: 0, rounds: 0 }, names),
          none: m.chainLine(null, names),
        };
      }
      console.log(JSON.stringify(result));
    """)
    en, es = out["en"], out["es"]
    assert es["once"] == ("Copilot (gpt-6-luna) revisa en solo lectura. Después Codex lee la revisión, te la resume y tú decides. "
                          "Puede gastar hasta 2 turnos, uno por paso.")
    assert "hasta 2 vueltas" in es["two"] and "hasta 6 turnos" in es["two"] and "para antes si queda lista" in es["two"]
    assert "Codex los aplica con el permiso de la carpeta" in es["two"] and "tú decides" in es["two"]
    assert "hasta 1 vuelta" in es["one"] and "No dijiste cuántas, así que es 1 vuelta." in es["one"] and "hasta 4 turnos" in es["one"]
    assert "El máximo son 5 vueltas." in es["capped"] and "hasta 12 turnos" in es["capped"]
    assert "read-only" in en["once"] and "up to 2 turns" in en["once"]
    assert "up to 2 rounds" in en["two"] and "up to 6 turns" in en["two"] and "you decide" in en["two"]
    assert [line["text"] for line in es["steps"]] == ["Codex está leyendo la revisión…",
                                                      "Vuelta 1 de 2: Codex aplica lo que pidió Copilot (gpt-6-luna)…",
                                                      "Vuelta 1 de 2: Copilot (gpt-6-luna) revisa otra vez…"]
    assert [line["clock"] for line in es["steps"]] == [True, False, False]
    assert en["steps"][0]["text"] == "Codex is reading the review…" and en["steps"][1]["text"].startswith("Round 1 of 2: Codex applies")
    assert all(line["phase"] == "running" for line in en["steps"])
    for lang in (en, es):                                  # the first review has today's own line; a waiting chain has none
        assert lang["first"] is None and lang["waiting"] is None and lang["none"] is None


def server_stop_reasons() -> set[str]:
    """The causes the server stops a chain for, read from its code: the literals given to ``stop_reason`` (or chosen just
    before the call) and the ``stop`` of the events. Comparisons, subscripts and ``.get`` keys are not causes."""
    source = (ROOT / "multiagent" / "services" / "review_chain.py").read_text(encoding="utf-8") \
        + (ROOT / "multiagent" / "gui" / "executor_launch_api.py").read_text(encoding="utf-8")
    reasons = set(re.findall(r'"stop":\s*"([a-z_]+)"', source))
    verdicts = set(re.findall(r'"([a-z_]+)"', re.search(r'verdict"?\)? in \(([^)]*)\)', source)[1]))
    assert verdicts == {"blocked", "failed"}
    blocks = re.findall(r'stop_reason\(\s*\w+,(.*?)\)\s*\n', source, re.S)
    blocks += re.findall(r'\breason = \((.*?)\)\n\s+self\.stop_reason\(', source, re.S)
    for block in blocks:
        block = re.sub(r'\[\s*"[^"]*"\s*\]|\.get\("[^"]*"\)|(?:==|!=)\s*"[^"]*"|\bin \([^)]*\)', " ", block)
        words = re.findall(r'"([a-z_]+)"', block)
        for word in words:
            if word.endswith("_"):
                reasons |= {word + verdict for verdict in verdicts}
            else:
                reasons.add(word)
    return reasons


@needs_node
def test_every_stop_cause_of_the_server_has_its_plain_sentence_in_english_and_spanish():
    server = server_stop_reasons()
    assert {"sensitive_path", "quota", "permission", "stopped_by_person"} <= server and len(server) >= 14
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const result = { reasons: m.CHAIN_STOP_REASONS, en: {}, es: {} };
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        for (const stop of __REASONS__) {
          result[lang][stop] = m.chainLine({ step: stop === "stopped_by_person" ? "stopped" : "waiting_person", stop,
            detail: stop === "sensitive_path" ? ".github/workflows/ci.yml" : "start_failed", sensitive: [], round: 1, rounds: 2 },
            { author: "Codex", reviewer: "Copilot" });
        }
        result[lang].unnamed = m.chainStopText({ step: "waiting_person", stop: "sensitive_path", detail: null, sensitive: [] }, {});
        result[lang].unknown = m.chainStopText({ step: "waiting_person", stop: "a_new_cause" }, {});
      }
      console.log(JSON.stringify(result));
    """.replace("__REASONS__", json.dumps(sorted(server))))
    assert set(out["reasons"]) == server                       # the one list, as the server has it
    en_texts, es_texts = texts("en"), texts("es")
    for stop in sorted(server):
        assert "new_session.chain_stop." + stop in en_texts and "new_session.chain_stop." + stop in es_texts, stop
        en, es = out["en"][stop], out["es"][stop]
        assert en["phase"] == "stopped" and es["phase"] == "stopped" and en["clock"] is False
        assert en["text"] and es["text"] and en["text"] != es["text"], stop
        for text in (en["text"], es["text"]):                  # plain words: no key, no id, no technical detail
            assert "chain_stop" not in text and ("_" not in stop or stop not in text) and "start_failed" not in text and "{" not in text, (stop, text)
    assert ".github/workflows/ci.yml" in out["en"]["sensitive_path"]["text"]
    assert ".github/workflows/ci.yml" in out["es"]["sensitive_path"]["text"]
    assert "Límite alcanzado" in out["es"]["quota"]["text"]
    assert "cancelado" in out["es"]["stopped_by_person"]["text"] and "Codex" in out["es"]["stopped_by_person"]["text"]
    assert out["es"]["unnamed"] and "{" not in out["es"]["unnamed"]
    assert out["en"]["unknown"] == out["en"]["failed"]["text"]


def test_the_new_texts_exist_in_both_languages_next_to_the_review_texts_and_the_code_adds_no_markup():
    en_texts, es_texts = texts("en"), texts("es")
    new = [key for key in en_texts if key.startswith(("new_session.decision_", "new_session.chain_"))]
    new += ["new_session.review_none", "new_session.review_none_app", "new_session.review_model_choose", "new_session.review_reviewed",
            "new_session.review_full", "new_session.review_parent", "new_session.review_parent_untitled", "new_session.review_parent_link"]
    assert len(new) >= 45
    for key in new:
        assert key in en_texts and key in es_texts, key
        assert en_texts[key] and es_texts[key] and en_texts[key] != es_texts[key], key
        assert sorted(re.findall(r"\{(\w+)\}", en_texts[key])) == sorted(re.findall(r"\{(\w+)\}", es_texts[key])), key
    for lang, found in (("en", en_texts), ("es", es_texts)):
        keys = list(found)
        assert set(key for key in found if key.startswith(("new_session.decision_", "new_session.chain_"))) <= set(new)
        first, last = keys.index("new_session.review_none"), max(keys.index(key) for key in new)
        assert keys[first - 1] == "new_session.review_answer", lang         # next to the review's own texts
        assert last < len(keys) - 1, lang                                    # never at the end of the file
    assert es_texts["new_session.decision_yes"] == "Sí, lo acepto" and en_texts["new_session.decision_yes"] == "Yes, I accept it"
    assert es_texts["new_session.decision_review"] == "Que lo revise {app}"
    assert es_texts["new_session.decision_apply"] == "Aplica lo recomendado"
    assert es_texts["new_session.decision_apply_cause"] == "Aplica lo que recomendaste."
    for name in ("new-session.js", "new-session-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name


# --- the chat --------------------------------------------------------------------------------------------------------

SCENE = REVIEW_SCENE + r"""
  // GUI5-T49: the author's status also carries the chain, the files of its report, its time and its folder.
  MODE = "simple";
  let chain = null;
  let paths = [];
  let workSeconds = 250;
  let workFolder = null;
  let objective = null;
  let askCode = "invalid_state";
  const ANALYSIS = TASK_ID + "-analysis-1";
  const chainOf = (extra = {}) => ({ plan: { reviewer: { executor_id: "copilot_cli", model: "gpt-6-luna", task_id: REVIEWER },
    author: { executor_id: "codex_cli", model: "gpt-test" }, folder_id: workFolder, permission: "read", analyze: true, rounds: 0 },
    step: "reviewing", stop: null, round: 0, rounds: 0, reviewer_task_id: REVIEWER, detail: null, sensitive: [],
    analysis_task_id: null, analysis_result: null, ...extra });
  const analysisOf = (verdict, decisions = []) => ({ task_id: ANALYSIS, attempt: 1, verdict, decisions,
    summary: "The reviewer found two problems in the footer. I recommend fixing both." });
  const statusNow = () => {
    const status = doneOf(T0, workSeconds, { review, chain });
    status.task.state = author.state;
    if (paths.length) status.latest_result = { ...status.latest_result, paths, task_id: TASK_ID };
    status.request = { ...status.request, folder_id: workFolder, ...(objective ? { objective } : {}) };
    return status;
  };
  api.routes["GET " + STATUS_PATH] = () => reply(statusNow());
  api.routes["POST " + STATUS_PATH + "/review"] = async (body) => {
    if (gate) await gate;
    if (askError) return reply({ detail: { code: askCode, message: "Server refusal", details: {} } }, askError);
    reviewerAt = Date.now();
    reviewerState = "running";
    review = reviewOf();
    if (body.analyze) chain = chainOf({ rounds: body.rounds || 0 });
    return reply({ task_id: REVIEWER, author_task_id: TASK_ID, created: true, launch: { outcome: "running" },
      status: reviewerStatus(), limit: null }, 202);
  };
  api.routes["POST " + TASK_PATH + "/review"] = (body) => {
    author = { ...author, state: "accepted", label: { key: "done" }, revision: author.revision + 1 };
    return reply({ ...author });
  };
  api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: TASK_ID, launch: { outcome: "running" },
    status: statusOf(Date.now()) }, 202);
  api.routes["POST " + STATUS_PATH + "/chain/stop"] = () => {
    chain = { ...chain, step: "stopped", stop: "stopped_by_person" };
    return reply({ ...chain, stopped: true, running_elsewhere: false });
  };
  const plainPosts = () => calls.filter((call) => call.method === "POST" && call.path === TASK_PATH + "/review");
  const stopPosts = () => calls.filter((call) => call.method === "POST" && call.path.endsWith("/stop"));
  const key = (root, name, extra = {}) => box(root).emit("keydown", { key: name, ...extra });
  const ghost = (root) => box(root)?.getAttribute("placeholder") ?? null;
  const hint = (root) => byId(root, "ns-composer-suggestion")?.textContent ?? null;
  const waitGhost = (root, text) => waitUntil(() => ghost(root) === text && !box(root).disabled, 5000, "the suggestion «" + text + "»");
  const write = async (root, text) => {
    await waitUntil(() => box(root) && !box(root).disabled, 5000, "the open box");
    type(root, text);
    await pause(60);
  };
  const say = async (root, text) => { await write(root, text); enter(root); };
  const useGhost = async (root, name = "ArrowRight") => {
    const text = ghost(root);
    key(root, name);
    await waitUntil(() => box(root).value === text, 5000, "the suggestion written in the box");
    return text;
  };
  const plan = (root) => allElements(root).find((node) =>
    hasClass(node, "ns-chain-plan") && node.getAttribute?.("role") === "group") ?? null;
  const note = (root) => byClass(root, "ns-review-note");
  const chainRow = (root) => byClass(root, "ns-chain-line");
  const linksIn = (node) => (node ? allElements(node).filter((item) => item.localName === "a")
    .map((item) => ({ href: item.getAttribute("href"), text: item.textContent.trim() })) : []);
  const openPlus = async (root) => {
    if (byClass(root, "ns-plus").getAttribute("aria-expanded") !== "true") click(byClass(root, "ns-plus"));
    await waitUntil(() => Boolean(byClass(root, "ns-plus-menu")), 5000, "the + menu");
    return byClass(root, "ns-plus-menu");
  };
  const inBubble = (root, name) => allElements(byClass(root, "ns-executor-response")).some((node) => node.localName === "button"
    && node.textContent.trim() === name);
  const twoApps = () => { api.connections = [codexRow, copilotRow]; api.executors = options("codex_cli", "copilot_cli"); };
  const reviewBack = (verdict = "needs_changes") => {
    review = { task_id: REVIEWER, state: "submitted", executor_id: "copilot_cli", verdict };
    reviewerState = "submitted";
  };
"""


def scene(steps: str) -> dict:
    """As ``run_folder_scene``, with the script on the standard input: with this file's helpers it is longer than a
    Windows command line may be."""
    script = (FOLDER_SCENE + EXECUTOR + CLOCK + SCENE + steps) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-"], input=script, capture_output=True, text=True,
                            encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
@pytest.mark.parametrize("key", ["ArrowRight", "Tab"])
def test_a_short_read_only_result_asks_in_one_line_and_the_gray_yes_is_written_with_a_key_and_sent_once(key):
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      const first = { prompt: byClass(root, "ns-accept-offer").textContent, accept: inBubble(root, "Dar por bueno"),
        ask: inBubble(root, "Pedir revisión a otra app"), hint: hint(root), reason: Boolean(byClass(root, "ns-decision-reason")),
        described: (box(root).getAttribute("aria-describedby") || "").split(" ").includes("ns-composer-suggestion"),
        writes: writesOf().length };
      await write(root, "otra cosa");
      const typed = { hint: hint(root), described: (box(root).getAttribute("aria-describedby") || "").includes("ns-composer-suggestion") };
      await write(root, "");
      key(root, "ArrowLeft");
      key(root, "Tab", { shiftKey: true });
      await pause(60);
      const otherKeys = box(root).value;
      const written = await useGhost(root, __KEY__);
      const prevented = key(root, __KEY__).defaultPrevented;            // with text in the box the key is the box's own again
      author.revision = 9;
      enter(root);
      enter(root);
      await waitUntil(() => plainPosts().length > 0, 5000, "the acceptance");
      await waitUntil(() => byClass(root, "ns-accept-offer")?.textContent.includes("Dado por bueno"), 5000, "the accepted line");
      await pause(120);
      console.log(JSON.stringify({ first, typed, otherKeys, written, prevented, posts: plainPosts().map((call) => call.body),
        writes: writesOf().length, done: byClass(root, "ns-accept-offer").textContent, ghost: ghost(root), hint: hint(root) }));
      render(null, root);
    """.replace("__KEY__", json.dumps(key)))
    first = out["first"]
    assert first["prompt"].startswith("La app terminó. ¿Lo aceptas?") and first["accept"] is False and first["ask"] is False
    assert first["reason"] is False and first["writes"] == 0
    assert "«Sí, lo acepto»" in first["hint"] and "Tab" in first["hint"] and "Enter" in first["hint"] and first["described"] is True
    assert out["typed"] == {"hint": None, "described": False}               # other text: the suggestion is gone
    assert out["otherKeys"] == "" and out["written"] == "Sí, lo acepto" and out["prevented"] is False
    assert out["posts"] == [{"action": "accept", "expected_revision": 9}] and out["writes"] == 1
    assert "Dado por bueno" in out["done"]
    assert out["ghost"] != "Sí, lo acepto" and out["hint"] is None          # decided: nothing left to suggest


@needs_node
def test_typed_review_plan_selector_ignores_the_panel_plan():
    out = scene(r"""
      const root = document.createElement("div");
      const panelPlan = document.createElement("div");
      panelPlan.setAttribute("class", "ns-chain-plan");
      root.appendChild(panelPlan);
      const typedPlan = document.createElement("div");
      typedPlan.setAttribute("class", "ns-chain-plan");
      typedPlan.setAttribute("role", "group");
      root.appendChild(typedPlan);
      console.log(JSON.stringify({ selected: plan(root) === typedPlan }));
    """)
    assert out["selected"] is True


@needs_node
def test_a_long_edit_suggests_copilot_with_its_reason_and_one_confirmation_launches_the_read_only_review():
    out = scene(r"""
      twoApps();
      workSeconds = 660;
      workFolder = "f1";
      api.folders = [folder("f1", "site", { permission: "write" })];
      paths = ["pages/index.html", "pages/about.html"];
      const root = await open({ lang: "es" });
      await waitGhost(root, "Que lo revise Copilot");
      const first = { reason: byClass(root, "ns-decision-reason")?.textContent ?? null, hint: hint(root), writes: writesOf().length };
      await useGhost(root);
      enter(root);
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      await waitGhost(root, "Confirmar");
      const asked = { text: plan(root).textContent, posts: askPosts().length, writes: writesOf().length,
        confirm: Boolean(buttonNamed(root, "Confirmar")), cancel: Boolean(buttonNamed(root, "Cancelar")), box: box(root).value,
        hint: hint(root) };
      enter(root);                                            // Enter alone, on the empty box, is the one confirmation
      enter(root);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      await pause(120);
      console.log(JSON.stringify({ first, asked, posts: askPosts().map((call) => call.body), plan: Boolean(plan(root)),
        line: line(root).textContent, launches: launches().length, decisions: decisionPosts().length, plain: plainPosts().length }));
      render(null, root);
    """)
    assert out["first"]["reason"] == "Te sugiero que Copilot lo revise: cambió 2 archivos en 11 min."
    assert "«Que lo revise Copilot»" in out["first"]["hint"] and out["first"]["writes"] == 0
    asked = out["asked"]
    assert asked["posts"] == 0 and asked["writes"] == 0 and asked["confirm"] is True and asked["cancel"] is True and asked["box"] == ""
    assert "Copilot (gpt-6-luna) revisa en solo lectura." in asked["text"] and "hasta 2 turnos" in asked["text"]
    assert asked["hint"].startswith("Pulsa Enter para confirmar")
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}]
    assert out["plan"] is False and "está revisando…" in out["line"]
    assert out["launches"] == 0 and out["decisions"] == 0 and out["plain"] == 0


@needs_node
def test_an_app_that_is_off_or_unknown_launches_nothing_and_a_line_says_so_and_proposes_one():
    out = scene(r"""
      api.connections = [codexRow, copilotRow, { id: "antigravity_cli", enabled: false, available: false }];
      api.executors = options("codex_cli", "copilot_cli");
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise agy");
      await waitUntil(() => Boolean(note(root)), 5000, "the line");
      const off = { text: note(root).textContent, box: box(root).value, plan: Boolean(plan(root)) };
      await say(root, "que lo revise Pepito");
      await waitUntil(() => note(root)?.textContent.includes("pepito"), 5000, "the second line");
      const unknown = note(root).textContent;
      await say(root, "que lo revisen Copilot y Codex");
      await waitUntil(() => note(root)?.textContent.includes("Dos revisores"), 5000, "the third line");
      const two = note(root).textContent;
      await pause(120);
      console.log(JSON.stringify({ off, unknown, two, writes: writesOf().length }));
      render(null, root);
    """)
    assert "Antigravity (agy) no está disponible ahora." in out["off"]["text"]
    assert "Puedes escribir: «Que lo revise Copilot»." in out["off"]["text"]
    assert out["off"]["box"] == "" and out["off"]["plan"] is False
    assert "No conozco una app llamada «pepito»." in out["unknown"] and "«Que lo revise Copilot»" in out["unknown"]
    assert "Dos revisores a la vez todavía no se puede." in out["two"] and "«Que lo revise Copilot»" in out["two"]
    assert out["writes"] == 0


@needs_node
def test_any_other_text_is_still_a_message_for_the_app():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "arregla el título");
      await waitUntil(() => launches().length > 0, 5000, "the follow-up");
      await pause(120);
      console.log(JSON.stringify({ body: launches()[0].body, launches: launches().length, asks: askPosts().length,
        decisions: decisionPosts().length, plain: plainPosts().length }));
      render(null, root);
    """)
    assert out["body"]["task"] == "arregla el título" and out["body"]["follow_up_of"].startswith("gui-executor-")
    assert out["launches"] == 1 and out["asks"] == 0 and out["decisions"] == 0 and out["plain"] == 0


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_without_another_app_the_line_links_to_apps_and_models_and_there_is_no_empty_cancel(mode):
    out = scene(r"""
      api.connections = [codexRow, { id: "copilot_cli", enabled: false, available: false }];
      api.executors = [{ executor_id: "codex_cli", available: true, efforts: [], models: ["gpt-test"] }];
      const root = await open({ lang: "es", mode: __MODE__ });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(byClass(root, "ns-review-none")), 5000, "the line with the link");
      const typed = { text: byClass(root, "ns-review-none").textContent, links: linksIn(byClass(root, "ns-review-none")),
        cancel: Boolean(buttonNamed(root, "Cancelar")), panel: Boolean(panel(root)) };
      await write(root, "");                       // UX-T34: a text that was not sent would still be in the box
      render(null, root);
      api.connections = [codexRow];
      const other = await open({ lang: "es", mode: __MODE__ });
      await waitGhost(other, "Sí, lo acepto");
      if (__MODE__ === "simple") await openPlus(other);
      click(buttonNamed(other, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(byClass(other, "ns-review-none")), 5000, "the line with the link");
      await pause(60);
      console.log(JSON.stringify({ typed, button: { text: byClass(other, "ns-review-none").textContent,
        links: linksIn(byClass(other, "ns-review-none")), cancel: Boolean(buttonNamed(other, "Cancelar")), panel: Boolean(panel(other)),
        old: other.textContent.includes("No hay otra app ni otro modelo") }, writes: writesOf().length }));
      render(null, other);
    """.replace("__MODE__", json.dumps(mode)))
    assert out["typed"]["text"].startswith("Para pedir una revisión, activa Copilot (u otra app) en Apps y modelos")
    assert out["typed"]["links"] == [{"href": "#apps", "text": "Apps y modelos"}]
    assert out["typed"]["cancel"] is False and out["typed"]["panel"] is False
    assert out["button"]["text"].startswith("Para pedir una revisión, activa otra app en Apps y modelos")
    assert out["button"]["links"] == [{"href": "#apps", "text": "Apps y modelos"}]
    assert out["button"]["cancel"] is False and out["button"]["panel"] is False and out["button"]["old"] is False
    assert out["writes"] == 0


@needs_node
def test_advanced_mode_keeps_todays_buttons_and_simple_mode_keeps_them_in_the_plus_menu():
    out = scene(r"""
      twoApps();
      const advanced = await open({ lang: "es", mode: "advanced" });
      await waitGhost(advanced, "Sí, lo acepto");
      const shown = { accept: inBubble(advanced, "Dar por bueno"), ask: inBubble(advanced, "Pedir revisión a otra app") };
      click(buttonNamed(advanced, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(panel(advanced)), 5000, "the panel");
      shown.panel = true;
      render(null, advanced);
      const simple = await open({ lang: "es" });
      await waitGhost(simple, "Sí, lo acepto");
      const inside = { accept: inBubble(simple, "Dar por bueno"), ask: inBubble(simple, "Pedir revisión a otra app") };
      let menu = await openPlus(simple);
      const entries = allElements(menu).filter((node) => node.localName === "button" && !hasClass(node, "help-toggle"))
        .map((node) => ({ text: node.textContent.trim(), described: Boolean(node.getAttribute("aria-describedby")) }));
      click(buttonNamed(simple, "Dar por bueno"));
      await waitUntil(() => Boolean(byClass(simple, "ns-accept-confirm")), 5000, "the confirmation of today");
      const confirm = { text: byClass(simple, "ns-accept-confirm").textContent, posts: plainPosts().length,
        menu: Boolean(byClass(simple, "ns-plus-menu")) };
      click(buttonNamed(simple, "Cancelar"));
      await waitUntil(() => !byClass(simple, "ns-accept-confirm"), 5000, "closed");
      menu = await openPlus(simple);
      click(buttonNamed(simple, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(buttonNamed(simple, "Lanzar revisión")), 5000, "today's panel");
      console.log(JSON.stringify({ shown, inside, entries, confirm, panel: Boolean(panel(simple)), writes: writesOf().length }));
      render(null, simple);
    """)
    assert out["shown"] == {"accept": True, "ask": True, "panel": True}
    assert out["inside"] == {"accept": False, "ask": False}
    assert {"text": "Dar por bueno", "described": True} in out["entries"]
    assert {"text": "Pedir revisión a otra app", "described": True} in out["entries"]
    assert "No se puede deshacer" in out["confirm"]["text"] and out["confirm"]["posts"] == 0 and out["confirm"]["menu"] is False
    assert out["panel"] is True and out["writes"] == 0


@needs_node
def test_the_panel_offers_each_apps_models_except_the_authors_own_and_the_chosen_model_is_launched():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await openPlus(root);
      click(buttonNamed(root, "Pedir revisión a otra app"));
      await waitUntil(() => Boolean(radio(root, "review-app", "copilot_cli")), 5000, "the panel");
      const models = () => allElements(root).filter((n) => n.getAttribute?.("data-kind") === "review-model").map((n) => n.getAttribute("data-value"));
      const closed = models();
      click(buttonNamed(root, "Elegir el modelo"));
      await waitUntil(() => models().length > 0, 5000, "the models");
      const ofCopilot = models();
      click(radio(root, "review-app", "codex_cli"));
      await waitUntil(() => models().join() === "gpt-other", 5000, "the other model of the author's app");
      const ofCodex = models();
      click(radio(root, "review-app", "copilot_cli"));
      await waitUntil(() => Boolean(radio(root, "review-model", "gpt-6-mini")), 5000, "Copilot's models");
      click(radio(root, "review-model", "gpt-6-mini"));
      await waitUntil(() => radio(root, "review-model", "gpt-6-mini").checked, 5000, "the chosen model");
      const covers = { text: byClass(panel(root), "ns-chain-plan")?.textContent ?? null, posts: askPosts().length };
      const launch = buttonNamed(root, "Lanzar revisión");
      click(launch);
      click(launch);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(80);
      console.log(JSON.stringify({ closed, covers, copilot: ofCopilot, codex: ofCodex, posts: askPosts().map((call) => call.body) }));
      render(null, root);
    """)
    assert out["closed"] == [] and out["copilot"] == ["gpt-6-luna", "gpt-6-mini"]
    assert out["codex"] == ["gpt-other"]                                    # never the author's app with the author's model
    # The panel says what its one click covers before it is pressed, and asks for the author's analysis as the typed request does.
    assert "Copilot (gpt-6-mini) revisa en solo lectura." in out["covers"]["text"] and "Codex lee la revisión" in out["covers"]["text"]
    assert "hasta 2 turnos" in out["covers"]["text"] and out["covers"]["posts"] == 0
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-mini", "analyze": True, "rounds": 0}]


@needs_node
def test_a_named_model_is_launched_and_a_model_the_app_does_not_list_launches_nothing():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot con gpt-9");
      await waitUntil(() => Boolean(note(root)), 5000, "the line");
      const missing = { text: note(root).textContent, posts: askPosts().length, plan: Boolean(plan(root)) };
      await say(root, "que lo revise Copilot con gpt-6-mini");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      const asked = { text: plan(root).textContent, note: Boolean(note(root)), posts: askPosts().length };
      await waitGhost(root, "Confirmar");
      await useGhost(root, "Tab");
      enter(root);
      enter(root);
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(120);
      console.log(JSON.stringify({ missing, asked, posts: askPosts().map((call) => call.body) }));
      render(null, root);
    """)
    assert "no tiene el modelo «gpt-9»" in out["missing"]["text"] and out["missing"]["posts"] == 0 and out["missing"]["plan"] is False
    assert "Copilot (gpt-6-mini) revisa en solo lectura." in out["asked"]["text"]
    assert out["asked"]["note"] is False and out["asked"]["posts"] == 0
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-mini", "analyze": True, "rounds": 0}]


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_authors_analysis_is_a_message_with_its_recommendations_and_the_gray_text_applies_them_once(mode):
    out = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS,
        analysis_result: analysisOf("needs_changes", ["Fix the footer link: it is broken.", "Rename the page title: it is too long."]) });
      const root = await open({ lang: "es", mode: __MODE__ });
      await waitGhost(root, "Aplica lo recomendado");
      const reviewed = byClass(root, "ns-review-reviewed");
      const analysis = byClass(root, "ns-analysis");
      const shown = { reviewed: reviewed?.textContent ?? null, verdict: allElements(reviewed).find((n) => n.localName === "strong")?.textContent,
        links: linksIn(reviewed), summary: allElements(analysis).find((n) => n.localName === "p")?.textContent,
        decisions: allElements(analysis).filter((n) => n.localName === "li").map((n) => n.textContent),
        card: Boolean(byClass(analysis, "ns-executor-report")), prompt: byClass(root, "ns-decision-prompt")?.textContent ?? null,
        plainQuestion: root.textContent.includes("¿Lo aceptas?"),
        buttons: [inBubble(root, "Dar por bueno con esta revisión"), inBubble(root, "Pedir cambios con esto")], writes: writesOf().length };
      await useGhost(root);
      author.revision = 9;
      enter(root);
      enter(root);
      await waitUntil(() => decisionPosts().length > 0, 5000, "the decision");
      await pause(150);
      console.log(JSON.stringify({ shown, posts: decisionPosts().map((call) => call.body), writes: writesOf().length, state: author.state }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    shown = out["shown"]
    assert shown["reviewed"].startswith(("Copilot revisó: Necesita cambios" if mode == "simple"
                                          else "Copilot (gpt-6-luna) revisó: Necesita cambios")) and shown["verdict"] == "Necesita cambios"
    assert shown["links"] == [{"href": "#new/exec/gui-executor-0123456789abcdef0123456789abcdef-review-1", "text": "Ver la revisión completa"}]
    assert shown["summary"] == "The reviewer found two problems in the footer. I recommend fixing both."
    assert shown["decisions"] == ["Fix the footer link: it is broken.", "Rename the page title: it is too long."]
    assert shown["card"] is False                                           # a message of the chat, not a technical card
    assert shown["prompt"] == "¿Aceptas el trabajo de Codex?" and shown["plainQuestion"] is False and shown["writes"] == 0
    assert shown["buttons"] == ([True, True] if mode == "advanced" else [False, False])
    assert out["posts"] == [{"action": "request_changes", "expected_revision": 9, "cause": "Aplica lo que recomendaste."}]
    assert out["writes"] == 1 and out["state"] == "needs_changes"


@needs_node
@pytest.mark.parametrize("verdict,typed,expected", [
    ("needs_changes", "aplica la 1 y la 3", {"action": "request_changes", "expected_revision": 7, "cause": "aplica la 1 y la 3"}),
    ("ready", None, {"action": "accept", "expected_revision": 7}),
    ("ready", "sí", {"action": "accept", "expected_revision": 7}),
])
def test_after_the_analysis_a_typed_change_is_its_cause_and_a_ready_work_suggests_the_yes(verdict, typed, expected):
    out = scene(r"""
      twoApps();
      reviewBack(__VERDICT__);
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS, analysis_result: analysisOf(__VERDICT__, ["Nothing to change."]) });
      const root = await open({ lang: "es" });
      await waitGhost(root, __VERDICT__ === "ready" ? "Sí, lo acepto" : "Aplica lo recomendado");
      if (__TYPED__ === null) { await useGhost(root); enter(root); } else await say(root, __TYPED__);
      await waitUntil(() => decisionPosts().length > 0, 5000, "the decision");
      await pause(150);
      console.log(JSON.stringify({ posts: decisionPosts().map((call) => call.body), writes: writesOf().length }));
      render(null, root);
    """.replace("__VERDICT__", json.dumps(verdict)).replace("__TYPED__", json.dumps(typed)))
    assert out["posts"] == [expected] and out["writes"] == 1


@needs_node
def test_a_question_after_the_analysis_goes_to_the_app_and_decides_nothing():
    out = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", analysis_task_id: ANALYSIS, analysis_result: analysisOf("needs_changes", ["Fix the footer link."]) });
      const root = await open({ lang: "es" });
      await waitGhost(root, "Aplica lo recomendado");
      await say(root, "¿qué significa la 1?");
      await waitUntil(() => launches().length > 0, 5000, "the message");
      await pause(120);
      console.log(JSON.stringify({ sent: launches().map((call) => call.body.task), decisions: decisionPosts().length, plain: plainPosts().length }));
      render(null, root);
    """)
    assert out == {"sent": ["¿qué significa la 1?"], "decisions": 0, "plain": 0}


@needs_node
def test_apps_that_cannot_be_read_are_an_error_line_and_not_a_missing_app():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      api.routes["GET /gui/api/composer/executors"] = () => reply({ detail: { code: "internal_error", message: "The list could not be read" } }, 500);
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the error line");
      await pause(80);
      const failed = { error: byClass(root, "ns-review-error").textContent, none: Boolean(byClass(root, "ns-review-none")),
        plan: Boolean(plan(root)), note: Boolean(note(root)) };
      delete api.routes["GET /gui/api/composer/executors"];
      await say(root, "que lo revise Copilot");                 // asking again reads again
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      console.log(JSON.stringify({ failed, error: Boolean(byClass(root, "ns-review-error")), writes: writesOf().length }));
      render(null, root);
    """)
    assert out["failed"]["error"] and out["failed"] == {"error": out["failed"]["error"], "none": False, "plan": False, "note": False}
    assert out["error"] is False and out["writes"] == 0


@needs_node
def test_the_chat_of_a_review_has_no_accept_and_links_back_to_the_authors_chat():
    out = scene(r"""
      twoApps();
      const PARENT = "gui-executor-" + "f".repeat(32);
      api.routes["GET /gui/api/executors/launch/" + PARENT] = () => reply({ ...doneOf(T0, 250), request: { ...REQUEST, title: "Fix the page title" } });
      review = { reviews: PARENT };
      const root = await open({ lang: "es" });
      await waitUntil(() => byClass(root, "ns-review-parent")?.textContent.includes("Fix the page title"), 5000, "the line of the review's chat");
      await pause(120);
      const inside = { text: byClass(root, "ns-review-parent").textContent, links: linksIn(byClass(root, "ns-review-parent")),
        question: root.textContent.includes("¿Lo aceptas?"), ghost: ghost(root), hint: hint(root) };
      const plus = byClass(root, "ns-plus");
      if (plus && !byClass(root, "ns-plus-slot")?.hidden) click(plus);
      await pause(80);
      console.log(JSON.stringify({ inside, accept: Boolean(buttonNamed(root, "Dar por bueno")), ask: Boolean(ask(root)), writes: writesOf().length }));
      render(null, root);
    """)
    assert out["inside"]["text"].startswith("Esta revisión es para el chat de «Fix the page title».")
    assert out["inside"]["links"] == [{"href": "#new/exec/gui-executor-" + "f" * 32, "text": "Volver a ese chat para decidir"}]
    assert out["inside"]["question"] is False and out["inside"]["hint"] is None and out["inside"]["ghost"] != "Sí, lo acepto"
    assert out["accept"] is False and out["ask"] is False and out["writes"] == 0


@needs_node
@pytest.mark.parametrize("typed,rounds,said,turns", [
    ("revísenlo entre ustedes, máximo 2 veces", 2, "hasta 2 vueltas", "hasta 6 turnos"),
    ("revísenlo entre ustedes", 1, "No dijiste cuántas, así que es 1 vuelta.", "hasta 4 turnos"),
])
def test_rounds_exist_only_when_the_text_asks_for_them_and_the_chain_is_confirmed_once(typed, rounds, said, turns):
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, __TYPED__);
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      const asked = { text: plan(root).textContent, posts: askPosts().length };
      await say(root, "sí");
      await waitUntil(() => askPosts().length > 0, 5000, "the chain");
      await pause(120);
      console.log(JSON.stringify({ asked, posts: askPosts().map((call) => call.body), plain: plainPosts().length }));
      render(null, root);
    """.replace("__TYPED__", json.dumps(typed)))
    assert said in out["asked"]["text"] and turns in out["asked"]["text"] and out["asked"]["posts"] == 0
    assert "Codex los aplica con el permiso de la carpeta" in out["asked"]["text"]
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": rounds}]
    assert out["plain"] == 0                                                 # the «sí» confirmed the chain, not the result


@needs_node
def test_a_line_to_confirm_is_dropped_by_cancel_or_by_any_other_text_and_launches_nothing():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      click(buttonNamed(root, "Cancelar"));
      await waitUntil(() => !plan(root), 5000, "the dropped line");
      await waitGhost(root, "Sí, lo acepto");
      const cancelled = { posts: askPosts().length, writes: writesOf().length };
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line again");
      await say(root, "mejor arregla el título");
      await waitUntil(() => launches().length > 0, 5000, "the message");
      await pause(120);
      console.log(JSON.stringify({ cancelled, plan: Boolean(plan(root)), asks: askPosts().length, launches: launches().map((call) => call.body.task) }));
      render(null, root);
    """)
    assert out["cancelled"] == {"posts": 0, "writes": 0}
    assert out["plan"] is False and out["asks"] == 0 and out["launches"] == ["mejor arregla el título"]


@needs_node
def test_a_stop_for_a_sensitive_path_shows_the_path_and_launches_nothing():
    out = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      chain = chainOf({ step: "waiting_person", stop: "sensitive_path", detail: ".github/workflows/ci.yml", round: 1, rounds: 2,
        sensitive: [".github/workflows/ci.yml"] });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(chainRow(root)), 5000, "the stop line");
      await pause(250);
      console.log(JSON.stringify({ text: chainRow(root).textContent, stopped: hasClass(chainRow(root), "ns-chain-stopped"),
        clock: Boolean(byClass(chainRow(root), "ns-track-clock")), stop: Boolean(buttonNamed(root, "Detener")), writes: writesOf().length }));
      render(null, root);
    """)
    assert out["text"] == "Se detuvo: se tocó .github/workflows/ci.yml, que es configuración importante. Revísalo antes de seguir."
    assert out["stopped"] is True and out["clock"] is False and out["stop"] is False and out["writes"] == 0


@needs_node
def test_another_server_coordinating_is_said_in_one_line_and_never_retried():
    out = scene(r"""
      twoApps();
      const root = await open({ lang: "es" });
      await waitGhost(root, "Sí, lo acepto");
      await say(root, "que lo revise Copilot");
      await waitUntil(() => Boolean(plan(root)), 5000, "the line to confirm");
      askError = 409;
      askCode = "chain_coordinator_busy";
      click(buttonNamed(root, "Confirmar"));
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the line");
      await pause(300);
      console.log(JSON.stringify({ error: byClass(root, "ns-review-error").textContent, posts: askPosts().length, plan: Boolean(plan(root)),
        line: Boolean(line(root)) }));
      render(null, root);
    """)
    assert out["error"] == "Otra ventana de este programa está coordinando las revisiones. Aquí no se lanzó nada."
    assert out["posts"] == 1 and out["plan"] is False and out["line"] is False


@needs_node
@pytest.mark.parametrize("step,expected", [
    ("analyzing", "Codex está leyendo la revisión…"),
    ("reviewing", "Vuelta 1 de 2: Copilot revisa otra vez…"),
    ("applying", "Vuelta 1 de 2: Codex aplica lo que pidió Copilot…"),
    ("stopped", "Se detuvo. Nada más empieza solo. Si Codex estaba aplicando cambios, el trabajo de esa vuelta quedó cancelado."),
])
def test_a_reopened_chat_shows_the_step_of_its_chain_and_asks_nothing(step, expected):
    out = scene(r"""
      freeze();
      twoApps();
      const step = __STEP__;
      if (step === "analyzing") { reviewBack("needs_changes"); chain = chainOf({ step, analysis_task_id: ANALYSIS }); }
      if (step === "reviewing") {
        review = { task_id: REVIEWER, state: "running", executor_id: "copilot_cli", verdict: null };
        reviewerState = "running";
        chain = chainOf({ step, round: 1, rounds: 2 });
      }
      if (step === "applying") { reviewBack("needs_changes"); author = { ...author, state: "running" }; chain = chainOf({ step, round: 1, rounds: 2 }); }
      if (step === "stopped") { reviewBack("needs_changes"); chain = chainOf({ step, stop: "stopped_by_person", round: 1, rounds: 2 }); }
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(chainRow(root)), 5000, "the line of the chain");
      await pause(200);
      console.log(JSON.stringify({ text: chainRow(root).textContent, clock: Boolean(byClass(chainRow(root), "ns-track-clock")),
        prompt: Boolean(byClass(root, "ns-decision-prompt")), hint: hint(root), plan: Boolean(plan(root)),
        stop: Boolean(buttonNamed(root, "Detener")), writes: writesOf().length }));
      render(null, root);
    """.replace("__STEP__", json.dumps(step)))
    assert out["text"].startswith(expected)
    assert out["plan"] is False and out["writes"] == 0                       # the progress asks for nothing and launches nothing
    if step == "stopped":
        assert out["stop"] is False and out["clock"] is False
    else:
        assert out["stop"] is True and out["hint"] is None and out["prompt"] is False
        assert out["clock"] is (step == "analyzing")


@needs_node
@pytest.mark.parametrize("step", ["analyzing", "applying"])
def test_stop_of_a_running_chain_posts_the_chains_stop_once(step):
    out = scene(r"""
      twoApps();
      reviewBack("needs_changes");
      const step = __STEP__;
      if (step === "applying") author = { ...author, state: "running" };
      chain = chainOf({ step, round: step === "applying" ? 1 : 0, rounds: step === "applying" ? 2 : 0, analysis_task_id: step === "analyzing" ? ANALYSIS : null });
      const root = await open({ lang: "es" });
      await waitUntil(() => Boolean(buttonNamed(root, "Detener")), 5000, "Stop");
      click(buttonNamed(root, "Detener"));
      await waitUntil(() => Boolean(buttonNamed(root, "Sí, detener")), 5000, "the question");
      const question = byClass(root, "ns-stop-confirm").textContent;
      const yes = buttonNamed(root, "Sí, detener");
      click(yes);
      click(yes);
      await waitUntil(() => stopPosts().length > 0, 5000, "the stop");
      await waitUntil(() => chainRow(root)?.textContent.startsWith("Se detuvo."), 5000, "the stopped line");
      await pause(120);
      console.log(JSON.stringify({ question, posts: stopPosts().map((call) => call.path.split("/").slice(-2).join("/")),
        stop: Boolean(buttonNamed(root, "Detener")), text: chainRow(root).textContent }));
      render(null, root);
    """.replace("__STEP__", json.dumps(step)))
    assert "La revisión se detiene aquí. No se lanza ningún paso más." in out["question"]
    assert out["posts"] == ["chain/stop"] and out["stop"] is False
    assert "el trabajo de esa vuelta quedó cancelado" in out["text"]


# --- geometry --------------------------------------------------------------------------------------------------------

@needs_node
@needs_edge
def test_the_new_lines_and_their_controls_fit_at_390_pixels(tmp_path):
    markup = """<main class="content"><div class="ns"><div class="ns-thread"><div class="ns-msg ns-bot ns-executor-response">
      <p>Result</p><div class="ns-accept-offer"><p>La app terminó. ¿Lo aceptas?</p></div><div class="ns-review">
      <p class="ns-decision-reason">Te sugiero que Antigravity (agy) lo revise: cambió 12 archivos en 48 min.</p>
      <div class="ns-chain-plan" role="group"><p>Antigravity (agy) (gemini-pro-orchestrator-g1-pro-extra-long-model-name) revisa en solo lectura.
      Si pide cambios, Codex los aplica con el permiso de la carpeta y se vuelve a revisar, hasta 5 vueltas; para antes si queda lista.
      Al final, Codex te resume y tú decides. Puede gastar hasta 12 turnos, uno por paso.</p>
      <div class="ns-review-actions"><button class="btn">Confirmar</button><button class="btn secondary">Cancelar</button></div></div>
      <p class="ns-review-note">Antigravity (agy) no está disponible ahora. Puedes escribir: «Que lo revise Copilot».</p>
      <p class="ns-review-none">Para pedir una revisión, activa Antigravity (agy) (u otra app) en <a href="#apps">Apps y modelos</a></p>
      <p class="ns-review-reviewed">Copilot (gemini-pro-orchestrator-g1-pro-extra-long-model-name) revisó: <strong>Necesita cambios</strong>
      <span aria-hidden="true"> · </span><a class="ns-review-full" href="#new/exec/x">Ver la revisión completa</a></p>
      <div class="ns-analysis"><p>The reviewer found two problems in the footer of every page of the site. I recommend fixing both.</p>
      <ul class="ns-analysis-decisions"><li>Fix the footer link in every page: it is broken and it points to a page that does not exist.</li>
      <li>Rename_the_page_title_with_a_very_long_unbroken_word_that_has_to_wrap_inside_the_bubble_at_390_pixels.</li></ul></div>
      <p class="ns-chain-line ns-chain-stopped">Se detuvo: se tocó .github/workflows/a-very-long-workflow-file-name-that-must-wrap.yml, que es configuración importante.</p>
      <p class="ns-decision-prompt">¿Aceptas el trabajo de Codex?</p>
      <p class="ns-review-parent">Esta revisión es para el chat de «Fix the page title and check the footer of every page».
      <a href="#new/exec/y">Volver a ese chat para decidir</a></p>
      <div class="ns-review-actions"><button class="btn secondary ns-review-model-toggle">Elegir el modelo</button></div>
      </div></div></div>
      <form class="ns-composer"><textarea rows="2" placeholder="Que lo revise Antigravity (agy)"></textarea>
      <p id="ns-composer-suggestion" class="ns-suggestion-hint">Sugerencia: «Que lo revise Antigravity (agy)». Pulsa → o Tab para escribirla y Enter para enviarla.</p>
      </form></div></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, ".ns-review");
      cases.push(await evaluate(`(() => {{
        const review = document.querySelector('.ns-review');
        const composer = document.querySelector('.ns-composer');
        const targets = [...document.querySelectorAll('.ns-review button, .ns-review a')];
        const parts = [...review.querySelectorAll('p, div, ul, li'), ...composer.querySelectorAll('p')];
        return {{ pageOverflow: document.documentElement.scrollWidth - innerWidth,
          reviewOverflow: review.scrollWidth - review.clientWidth, composerOverflow: composer.scrollWidth - composer.clientWidth,
          partOverflow: Math.max(...parts.map(p => p.scrollWidth - p.clientWidth)),
          outside: Math.max(...parts.map(p => p.getBoundingClientRect().right - p.closest('.ns-review, .ns-composer').getBoundingClientRect().right)),
          minTarget: Math.min(...targets.map(b => b.getBoundingClientRect().height)),
          minWidth: Math.min(...targets.map(b => b.getBoundingClientRect().width)), targets: targets.length }};
      }})()`));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)[0]
    assert measured["pageOverflow"] <= 0 and measured["reviewOverflow"] <= 0 and measured["composerOverflow"] <= 0
    assert measured["partOverflow"] <= 0 and measured["outside"] <= 0.5
    assert measured["targets"] == 6 and measured["minTarget"] >= 44 and measured["minWidth"] >= 44

# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T19 (part A): two causes of a failed run reach the person as they are, on every screen that tells a failure.

«Update the app» (``app_outdated``, a kind of failure) and «It tried to open files outside the work folder and was not allowed
to» (still ``permission_denied``, told apart by the first note) are read in English and Spanish in the chat, in the line of a
review that failed, in a job of an office, when an office is created and in the opinion of another app. A code nobody knows keeps
the general sentence. The apps are doubles: nothing here starts a real app nor spends quota."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from multiagent.executors import contract
from multiagent.executors.contract import CommandRecord, ExecutorRunResult, FailureKind, RunStatus
from multiagent.gui import STATIC_DIR
from tests import test_gui5_t49, test_gui_executor_reopen, test_ofa_t12, test_ofa_t13, test_ofa_t15, test_ofa_t19a, test_ofa_t20
from tests.test_executor_services import NOW, attempt_events, never_a_real_cli  # noqa: F401  (an autouse guard)
from tests.test_executor_services import world as service_world  # noqa: F401
from tests.test_gui9_executor_states import node
from tests.test_ofa_t11 import needs_node
from tests.test_ofa_t12 import world as draft_world  # noqa: F401
from tests.test_ofa_t15 import world as step_world  # noqa: F401

PACKAGE = Path(contract.__file__).resolve().parents[1]
CODES = ("app_outdated", "outside_folder")
LANGUAGES = ("en", "es")
# What the person reads, word for word: the same words on every screen.
WORDS = {"app_outdated": {"en": "Update the app", "es": "Actualiza la app"},
         "outside_folder": {"en": "It tried to open files outside the work folder and was not allowed to",
                            "es": "Quiso abrir archivos fuera de la carpeta del trabajo y no se le permitió"}}
GENERAL = {"en": "The run failed.", "es": "La ejecución falló."}
DENIED = {"en": "Permission denied.", "es": "Permiso denegado."}
# How each cause leaves the executor service: the outcome it gives and the kind that it stores.
ENDS = {"app_outdated": ("failed", "app_outdated"), "outside_folder": ("permission_blocked", "permission_denied")}


def ended(code: str) -> dict:
    """What ``run_task`` returns for a run that ended so: the notes, and no kind of failure."""
    return {"outcome": ENDS[code][0], "run_status": "failed", "notes": [f"failure: {code}", "exit code 2"], "evidence": "stderr: x"}


def attempt(code: str, *, kind: str | None = None, outcome: str | None = None) -> dict:
    """The last attempt as the page reads it."""
    ends = ENDS.get(code, ("failed", code))
    return {"outcome": outcome or ends[0], "failure_kind": kind or ends[1], "notes": [f"failure: {code}", "exit code 2"],
            "created_at": "2026-12-30T12:00:00Z"}


def says(text: str, code: str, lang: str) -> None:
    other = next(name for name in CODES if name != code)
    assert WORDS[code][lang] in text and WORDS[other][lang] not in text, text
    assert not re.search(r"_|\{|\bapp_|outside_folder|new_session|thread\.office|ext\.offices", text), text


# --------------------------------------------------------------------------- the contract and the service

def test_the_contract_names_both_causes_and_only_one_is_a_new_kind():
    assert FailureKind("app_outdated") is FailureKind.APP_OUTDATED
    assert FailureKind.APP_OUTDATED not in contract.LIMIT_KINDS               # nothing was spent and nothing waits for a reset
    assert "outside_folder" not in {kind.value for kind in FailureKind}
    assert (contract.APP_OUTDATED_NOTE, contract.OUTSIDE_FOLDER_NOTE) == ("failure: app_outdated", "failure: outside_folder")


@pytest.mark.parametrize("code", CODES)
def test_each_code_is_written_once_in_python(code):
    written = {path.relative_to(PACKAGE).as_posix(): len(re.findall(rf"[\"' ]{code}[\"']", source))
               for path in PACKAGE.rglob("*.py") if code in (source := path.read_text(encoding="utf-8"))}
    assert {name: count for name, count in written.items() if count} == {"executors/contract.py": 1}


@pytest.mark.parametrize("code", CODES)
def test_the_service_keeps_the_cause_first_and_returns_its_note(service_world, monkeypatch, code):
    note = {"app_outdated": contract.APP_OUTDATED_NOTE, "outside_folder": contract.OUTSIDE_FOLDER_NOTE}[code]
    kind = {"app_outdated": FailureKind.APP_OUTDATED, "outside_folder": FailureKind.PERMISSION_DENIED}[code]

    def launch(request):
        command = CommandRecord(argv=(sys.executable,), cwd=str(request.workdir), started_at=NOW.isoformat(), exit_code=2)
        return ExecutorRunResult(status=RunStatus.FAILED, session_id=None, result_envelope=None, usage=None, command=command,
                                 notes=(note, *(f"note {index}" for index in range(8))), failure_kind=kind)

    monkeypatch.setattr(service_world.adapters["claude"], "launch", launch)
    out = service_world.services.executors.run_task("T1", "claude_cli")
    assert (out["outcome"], out["run_status"], out["hold"]) == (ENDS[code][0], "failed", None)
    assert out["notes"][0] == note and "failure_kind" not in out              # why offices and drafts read the note
    stored = attempt_events(service_world.services, "T1")[-1]
    assert stored["failure_kind"] == ENDS[code][1] and stored["notes"][0] == note


# --------------------------------------------------------------------------- drafts, opinions and the jobs of an office

def draft_reason(world, monkeypatch, outcome: dict) -> str:
    monkeypatch.setattr(world.services.executors, "run_task", lambda *_args, **_kwargs: dict(outcome))
    response, _click = test_ofa_t12.approved(world, {"text": "Prepare an office", "executor_id": "claude_cli"})
    assert response.status_code == 200, response.text
    return response.json()["reason"]


def opinion_reason(world, monkeypatch, outcome: dict) -> str:
    monkeypatch.setattr(world.services.executors, "run_task", lambda *_args, **_kwargs: dict(outcome))
    response = test_ofa_t20.approved(world, test_ofa_t20.BODY)
    assert response.status_code == 200, response.text
    return response.json()["reason"]


@pytest.mark.parametrize("ask", [draft_reason, opinion_reason])
def test_a_draft_and_an_opinion_answer_with_the_cause_of_the_note(draft_world, monkeypatch, ask):
    for code in CODES:
        assert ask(draft_world, monkeypatch, ended(code)) == code
    # A note nobody knows, a refusal with no note and an adapter's own words keep the general sentence, as before.
    for notes in (["failure: a_new_code"], [], ["failure: other (exit code 2)"], ["the app said failure: app_outdated"]):
        assert ask(draft_world, monkeypatch, {**ended("outside_folder"), "notes": notes}) == "app_unavailable", notes


@pytest.mark.parametrize("code", CODES)
def test_an_office_job_answers_with_the_cause_and_still_waits_for_the_person(step_world, code):
    run_id = test_ofa_t15.waiting(step_world)
    step_world.outcome.clear()
    step_world.outcome.update(ended(code))
    response, _click = test_ofa_t15.approved(step_world, run_id, {"executor_id": "claude_cli"})
    assert response.status_code == 200, response.text
    assert response.json()["reason"] == code
    assert step_world.services.runs.get(run_id)["waiting_reason"] == "execute_step"
    assert step_world.services.tasks.get_task(step_world.calls[0][0]["id"])["state"] == "cancelled"


@needs_node
def test_an_office_job_says_the_cause_with_a_way_out():
    out = test_ofa_t19a.run_node(r"""
      const { setLanguage } = await import(__I18N__); const m = await import(__MODEL__);
      const read = (language) => { setLanguage(language); return Object.fromEntries(__CODES__.map((reason) => [reason,
        m.reasonView(reason, { app: "Codex", area: "Menu", officeId: "bakery" })])); };
      console.log(JSON.stringify({ en: read("en"), es: read("es") }));
    """.replace("__CODES__", json.dumps([*CODES, "a_new_code", "other"])))
    for lang in LANGUAGES:
        for code in CODES:
            says(out[lang][code]["text"], code, lang)
            assert "Codex" in out[lang][code]["text"]
        assert out[lang]["app_outdated"]["link"]["href"] == "#apps" and out[lang]["outside_folder"]["link"] is None
        assert out[lang]["a_new_code"] == out[lang]["other"]


@needs_node
def test_creating_an_office_and_another_apps_opinion_say_the_cause_with_a_way_out():
    out = test_ofa_t13.rules(r"""
      const read = (language, reviewing) => { ui.setLanguage(language); return Object.fromEntries(__CODES__.map((reason) => [reason,
        m.noticeView({ reason, draft: null, executor_id: "claude_cli" }, reviewing)])); };
      console.log(JSON.stringify({ en: [read("en", false), read("en", true)], es: [read("es", false), read("es", true)] }));
    """, CODES=[*CODES, "a_new_code", "app_unavailable"])
    for lang in LANGUAGES:
        for seen in out[lang]:                                                   # the draft, and the opinion
            for code in CODES:
                says(seen[code]["text"], code, lang)
                assert "Claude" in seen[code]["text"]
                assert re.search({"en": "try again", "es": "prueba otra vez"}[lang], seen[code]["text"], re.I)
            assert seen["app_outdated"]["link"]["href"] == "#apps" and seen["outside_folder"]["link"] is None
            assert seen["a_new_code"]["text"] == seen["app_unavailable"]["text"]


# --------------------------------------------------------------------------- the chat

@needs_node
def test_the_code_of_an_attempt_is_read_from_its_notes_or_its_kind_and_any_other_is_general():
    out = node("""
const { setLanguage } = await import(new URL("js/i18n.js", "file:///" + process.cwd().replaceAll("\\\\", "/") + "/"));
const kind = (failure_kind) => text.errorText({ code: "executor_failure", details: { failure_kind } });
const read = (language) => { setLanguage(language); return { app_outdated: kind("app_outdated"), outside_folder: kind("outside_folder"),
  permission: kind("permission_denied"), other: kind("other"), unknown: kind("a_new_code") }; };
console.log(JSON.stringify({
  note: text.notedFailure({ failure_kind: "permission_denied", notes: ["failure: outside_folder", "exit code 2"] }),
  kind: text.notedFailure({ failure_kind: "app_outdated" }),
  launch: text.notedFailure({ outcome: "failed", notes: ["failure: app_outdated"] }),
  none: [null, undefined, {}, { notes: null }, { failure_kind: "permission_denied", notes: ["Permission denied"] },
    { failure_kind: "a_new_code", notes: ["failure: a_new_code", "failure: outside_folder of the task", 7] }].map(text.notedFailure),
  en: read("en"), es: read("es"),
}));
""")
    assert (out["note"], out["kind"], out["launch"]) == ("outside_folder", "app_outdated", "app_outdated")
    assert out["none"] == [""] * 6
    for lang in LANGUAGES:
        for code in CODES:
            says(out[lang][code], code, lang)
        assert out[lang]["permission"] == DENIED[lang]
        assert out[lang]["unknown"] == out[lang]["other"] == GENERAL[lang]


@needs_node
@pytest.mark.parametrize("lang", LANGUAGES)
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_a_failed_chat_says_the_cause_of_its_last_attempt(lang, mode):
    shown = {code: attempt(code) for code in CODES}
    shown["denied"] = {**attempt("outside_folder"), "notes": ["Command refused"]}
    shown["unknown"] = attempt("a_new_code")
    out = test_gui_executor_reopen.scene(r"""
      freeze();
      const T = Date.now() - 60000, shown = __SHOWN__, seen = {};
      for (const [name, last] of Object.entries(shown)) {
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf(T, { state: "paused", status: "paused",
          attempts: [{ outcome: "failed", failure_kind: "other", notes: [], created_at: iso(T + 1000) }, { ...last, created_at: iso(T + 3000) }] }));
        const root = await reopen("#new/exec/" + TASK_ID, { lang: __LANG__, mode: __MODE__ });
        await waitFor(() => Boolean(stateNode(root)) && Boolean(byClass(root, "ns-executor-details")), name + ": the failed chat");
        seen[name] = { state: stateText(root), failed: trackBubble(root).getAttribute("class").includes("ns-track-failed"),
          details: byClass(root, "ns-executor-details").textContent };
        render(null, root);
        location._hash = "#new";
      }
      console.log(JSON.stringify({ seen, console: consoleProblems }));
    """.replace("__SHOWN__", json.dumps(shown)).replace("__LANG__", json.dumps(lang)).replace("__MODE__", json.dumps(mode)))
    seen = out["seen"]
    assert out["console"] == [] and all(row["failed"] for row in seen.values())
    for code in CODES:
        says(seen[code]["state"], code, lang)
        assert WORDS[code][lang] in seen[code]["details"] and "failure:" not in seen[code]["details"]     # the note, translated
    assert seen["denied"]["state"] == DENIED[lang] and "Command refused" in seen["denied"]["details"]
    assert seen["unknown"]["state"] == GENERAL[lang]


# --------------------------------------------------------------------------- another app reviews a chat

@needs_node
def test_the_line_of_a_failed_review_adds_the_cause_between_what_happened_and_what_to_do():
    out = test_gui5_t49.run_model(r"""
      const m = await import(new URL("new-session.js", __MODEL__));
      const { setLanguage } = await import(__I18N__);
      const line = (stop, next, failure) => m.chainReachLine({ step: "waiting_person", stop, round: 0, rounds: 0 },
        { author: "Codex", reviewer: "Copilot", next, failure }).text;
      const read = (language) => { setLanguage(language); return ["", "ask", "decide", "apply", "none"].map((next) => ({
        plain: line("reviewer_failed", next), empty: line("reviewer_failed", next, ""), told: line("reviewer_failed", next, "THE CAUSE."),
        other: [line("permission", next), line("permission", next, "THE CAUSE.")] })); };
      console.log(JSON.stringify({ en: read("en"), es: read("es") }));
    """)
    for lang in LANGUAGES:
        cause = test_gui5_t49.texts(lang)["new_session.chain_cause.reviewer_failed"].replace("{reviewer}", "Copilot")
        for row in out[lang]:
            assert row["empty"] == row["plain"] and row["plain"].startswith(cause)
            assert row["told"] == cause + " THE CAUSE." + row["plain"][len(cause):]
            assert row["other"][0] == row["other"][1]                          # only the line of a review that failed


@needs_node
@pytest.mark.parametrize("lang", LANGUAGES)
def test_the_chat_reads_the_cause_from_the_last_attempt_of_who_reviews(lang):
    attempts = {code: [attempt("a_new_code"), attempt(code)] for code in CODES}
    attempts["unknown"] = [attempt("app_outdated"), attempt("a_new_code")]     # an older attempt is not the cause
    attempts["none"] = []
    out = test_gui5_t49.scene(r"""
      const seen = {};
      for (const [name, attempts] of Object.entries(__ATTEMPTS__)) {
        twoApps();
        review = { task_id: REVIEWER, state: "paused", executor_id: "copilot_cli", verdict: null };
        reviewerState = "paused";                                                // as the service leaves the task of a failed run
        api.routes["GET " + REVIEWER_PATH] = () => { const status = reviewerStatus(); return reply({ ...status, task: { ...status.task, attempts } }); };
        chain = chainOf({ step: "waiting_person", stop: "reviewer_failed" });
        const root = await open({ lang: __LANG__ });
        await waitUntil(() => Boolean(chainRow(root)), 5000, name + ": the line of the stop");
        const read = () => calls.some((call) => call.method === "GET" && call.path === REVIEWER_PATH);
        await waitUntil(read, 5000, name + ": the status of who reviews");
        await pause(150);
        seen[name] = { line: chainRow(root).textContent.trim(), posts: calls.filter((call) => call.method !== "GET").length };
        render(null, root);
        calls.length = 0;
      }
      console.log(JSON.stringify(seen));
    """.replace("__ATTEMPTS__", json.dumps(attempts)).replace("__LANG__", json.dumps(lang)))
    words = test_gui5_t49.texts(lang)
    cause = re.split(r"\{\w+\}", words["new_session.chain_cause.reviewer_failed"])
    for code in CODES:
        line = out[code]["line"]
        says(line, code, lang)
        assert line.startswith(cause[0]) and line.index(cause[1]) < line.index(WORDS[code][lang]), line
    for name in ("unknown", "none"):
        assert not any(WORDS[code][lang] in out[name]["line"] for code in CODES) and "a_new_code" not in out[name]["line"]
        assert out[name]["line"].startswith(cause[0])
    assert all(row["posts"] == 0 for row in out.values())


# --------------------------------------------------------------------------- the texts

@pytest.mark.parametrize("name, keys", [
    ("new-session.js", ["new_session.executor_failure_" + code for code in CODES]),
    ("thread.js", ["thread.office.reason." + code for code in CODES])])
def test_the_new_texts_are_in_both_languages_next_to_their_relatives(name, keys):
    for lang in LANGUAGES:
        source = (STATIC_DIR / "i18n" / lang / name).read_text(encoding="utf-8")
        found = dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', source, re.M))
        for code, key in zip(CODES, keys):
            assert WORDS[code][lang] in found[key], key
        order = list(found)
        assert order.index(keys[1]) == order.index(keys[0]) + 1
        assert order[order.index(keys[0]) - 1].startswith(keys[0].removesuffix("app_outdated"))

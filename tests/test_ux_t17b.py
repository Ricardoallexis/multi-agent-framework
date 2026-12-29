# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T17b: the chat says what the app is doing now («Working · Reading files · 12 k tokens · 3 min»).

The launch status brings ``progress`` (the last ``executor.progress`` of the running attempt, or ``null``); the bubble's
line adds the plain name of the step and the tokens while the event is fresh (under 60 s). Approval and stalled win over
the step. A screen reader hears the line again only when the step changes: the tokens and the clock are hidden from it.
The clock and the network are fakes here: no real time passes, no server runs, and no app is started."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from test_gui_executor_launch import GUI_LAUNCH, launch_body, post_launch, world  # noqa: F401  (the fixture is used by name)
from tests.test_gui_executor_chat_tracking import CLOCK
from tests.test_gui_executor_send_approves import EXECUTOR
from tests.test_gui_project_folders import run_folder_scene

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
STEPS = {
    "reading": ("Reading files", "Leyendo archivos"),
    "editing": ("Editing", "Editando"),
    "running_command": ("Running a command", "Ejecutando un comando"),
    "searching": ("Searching", "Buscando"),
    "thinking": ("Thinking", "Pensando"),
    "writing_answer": ("Writing the answer", "Escribiendo la respuesta"),
    "waiting_approval": ("Waiting for your approval", "Esperando tu aprobación"),
}
# Marks that must never reach the line: a path, a command and a word of the app's output.
MARKS = ("C:\\nowhere-qx7", "Remove-Item", "qx7output")


def run_model(body: str) -> dict:
    script = body.replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def keys(lang: str) -> dict[str, str]:
    source = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', source, flags=re.M))


# --- the pure model (criteria 1, 2, 3 and 6) ---------------------------------------------------------------------------

MODEL_SETUP = r"""
  const m = await import(__MODEL__);
  const { setLanguage } = await import(__I18N__);
  const T0 = Date.parse("2026-12-10T20:00:00.000000+00:00");
  const iso = (seconds) => new Date(T0 + seconds * 1000).toISOString().replace("Z", "000+00:00");
  const task = (extra = {}) => ({ task_id: "gui-executor-x", state: "running", status: "running", attempts: [],
    sessions: [], routings: [{ created_at: iso(2) }], continuity: null, ...extra });
  const attention = (kind, extra = {}) => ({ continuity: { mode: "manual", attention: { kind, since: iso(900), source: "stdout", ...extra } } });
  const progress = (step, at, extra = {}) => ({ step, tokens_in: 9000, tokens_out: 3000, at: iso(at), ...extra });
  const NOW = 194;                                                       // seconds after T0; the attempt began at 2
  setLanguage("en");
  const line = (extra, now = NOW) => m.executorTrackLine({ task: task(), clickedAt: T0, now: T0 + now * 1000, ...extra });
"""


@needs_node
def test_a_fresh_step_adds_its_plain_name_and_the_tokens_to_the_working_line_and_the_clock_stays_apart():
    out = run_model(MODEL_SETUP + r"""
      const out = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        out[lang] = {
          reading: line({ progress: progress("reading", NOW - 10) }),
          big: line({ progress: progress("editing", NOW - 1, { tokens_in: 1200000, tokens_out: 340000 }) }),
          noTokens: line({ progress: progress("thinking", NOW - 5, { tokens_in: null, tokens_out: null }) }),
          oneSide: line({ progress: progress("searching", NOW - 5, { tokens_in: 800, tokens_out: null }) }),
          zero: line({ progress: progress("writing_answer", NOW - 5, { tokens_in: 0, tokens_out: 0 }) }),
          edge: line({ progress: progress("reading", NOW - 59) }),
          all: Object.fromEntries(Object.keys(__STEPS__).map((step) => [step, line({ progress: progress(step, NOW - 3) }).text])),
        };
      }
      console.log(JSON.stringify(out));
    """.replace("__STEPS__", json.dumps(STEPS)))
    en, es = out["en"], out["es"]
    # Criterion 1: «Working · Reading files · 12 k tokens» with the clock beside it, the format of attemptTokensText.
    assert en["reading"] == {"phase": "working", "text": "Working · Reading files · 12 k tokens", "clock": "3 min 12 s",
                             "step": "reading", "announce": "Working · Reading files"}
    assert es["reading"]["text"] == "Trabajando · Leyendo archivos · 12 k tokens"
    assert es["reading"]["announce"] == "Trabajando · Leyendo archivos" and es["reading"]["clock"] == "3 min 12 s"
    assert en["big"]["text"] == "Working · Editing · 1.5 M tokens" and es["big"]["text"] == "Trabajando · Editando · 1,5 M tokens"
    # No figure is ever shown as 0 or as «unknown»: the line has only the step.
    for case in ("noTokens", "zero"):
        assert en[case]["text"] == en[case]["announce"], case
    assert en["noTokens"]["text"] == "Working · Thinking" and es["noTokens"]["text"] == "Trabajando · Pensando"
    assert en["oneSide"]["text"] == "Working · Searching · 800 tokens"
    assert en["edge"]["step"] == "reading"                                             # 59 s is still recent
    for code, (english, spanish) in STEPS.items():
        assert en["all"][code].startswith("Working · " + english), code
        assert es["all"][code].startswith("Trabajando · " + spanish), code


@needs_node
def test_an_old_progress_an_unknown_step_or_none_gives_todays_line():
    out = run_model(MODEL_SETUP + r"""
      const today = line({});
      const cases = {
        today, nullProgress: line({ progress: null }),
        old90: line({ progress: progress("reading", NOW - 90) }),
        edge60: line({ progress: progress("reading", NOW - 60) }),
        unknown: line({ progress: progress("unknown", NOW - 2) }),
        notAStep: line({ progress: progress("rm -rf C:\\nowhere-qx7", NOW - 2) }),
        noStep: line({ progress: { tokens_in: 1, tokens_out: 2, at: iso(NOW - 2) } }),
        noAt: line({ progress: { step: "reading", tokens_in: 1, tokens_out: 2 } }),
        badAt: line({ progress: progress("reading", NOW - 2, { at: "not a date" }) }),
        future: line({ progress: progress("reading", NOW + 500) }),
        junk: line({ progress: "reading" }),
        array: line({ progress: [] }),
      };
      console.log(JSON.stringify(cases));
    """)
    today = out["today"]
    assert today == {"phase": "working", "text": "Working", "clock": "3 min 12 s"}      # 17a not installed: unchanged
    for name in ("nullProgress", "old90", "edge60", "unknown", "notAStep", "noStep", "noAt", "badAt", "junk", "array"):
        assert out[name] == today, name                                                # criterion 2 and step «unknown»
    assert out["future"]["step"] == "reading"                                          # a clock behind the server's is not «old»


@needs_node
def test_approval_and_stalled_win_over_the_step_and_a_finished_run_ignores_it():
    out = run_model(MODEL_SETUP + r"""
      const fresh = progress("reading", NOW - 5);
      console.log(JSON.stringify({
        approval: line({ task: task(attention("approval_pending")), progress: fresh }),
        approvalPlain: line({ task: task(attention("approval_pending")) }),
        stalled: line({ task: task(attention("stalled", { last_output_at: iso(2) })), progress: fresh }, 1000),
        stalledPlain: line({ task: task(attention("stalled", { last_output_at: iso(2) })) }, 1000),
        done: line({ task: task({ state: "submitted", status: "submitted",
          attempts: [{ outcome: "submitted", created_at: iso(252), usage: { total_tokens: 18500 } }] }), progress: fresh }),
        failed: line({ failed: "The run failed.", progress: fresh }),
        paused: line({ task: task({ state: "paused", status: "paused" }), progress: fresh }),
        noTask: line({ task: null, progress: fresh }),
      }));
    """)
    assert out["approval"] == out["approvalPlain"] and out["approval"]["phase"] == "approval"     # criterion 3
    assert "step" not in out["approval"]
    assert out["stalled"] == out["stalledPlain"] and out["stalled"]["phase"] == "stalled"
    assert out["done"]["text"] == "Done · 4 min 10 s · 18.5 k tokens" and "step" not in out["done"]
    assert out["failed"] == {"phase": "failed", "text": "The run failed.", "clock": ""}
    assert out["paused"]["phase"] == "other" and "step" not in out["paused"]
    assert out["noTask"]["step"] == "reading"                       # before the task is read the progress cannot exist; harmless


@needs_node
def test_no_text_of_the_line_holds_a_path_a_command_or_a_word_of_the_output():
    out = run_model(MODEL_SETUP + r"""
      const forged = { step: "reading", tokens_in: 9000, tokens_out: 3000, at: iso(NOW - 4),
        path: "C:\\nowhere-qx7\\ledger.txt", command: "Remove-Item -Recurse qx7cmd", text: "qx7output", tool: "qx7tool" };
      const texts = [];
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const a = line({ progress: forged });
        const b = line({ progress: { ...forged, step: "qx7output C:\\nowhere-qx7" } });
        texts.push(JSON.stringify(a), JSON.stringify(b));
      }
      console.log(JSON.stringify({ texts }));
    """)
    blob = json.dumps(out)
    for mark in MARKS + ("qx7",):
        assert mark.replace("\\", "\\\\") not in blob and mark not in blob, mark


def test_the_names_exist_in_english_and_spanish_and_say_what_the_card_says():
    en, es = keys("en"), keys("es")
    assert set(en) == set(es)
    for code, (english, spanish) in STEPS.items():
        key = "new_session.step." + code
        assert en[key] == english and es[key] == spanish, key
    assert en["new_session.step.reading_message"] == "Reading your message" and es["new_session.step.reading_message"] == "Leyendo tu mensaje"
    assert not [key for key in en if key.startswith("new_session.step.") and key[len("new_session.step."):] not in {*STEPS, "reading_message"}]
    for lang in ("en", "es"):
        text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
        assert text.rstrip().endswith("};")
        assert not text.rstrip().splitlines()[-2].lstrip().startswith('"new_session.step')        # not at the end


# --- the screen in a fake DOM (criterion 5) ----------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_announced_text_changes_only_when_the_step_changes_and_the_tokens_and_the_clock_stay_hidden(lang):
    out = scene(r"""
      const run = await launchAndHold({ lang: __LANG__, appearsAt: 0 });
      const root = run.root;
      const withProgress = (step, tokens) => ({ task: run.running(), latest_result: null,
        progress: { step, tokens_in: tokens, tokens_out: 1000, at: iso(Date.now() - 2000) } });
      const heard = () => trackBubble(root).childNodes.filter((node) => node.nodeType === 1 && node.getAttribute("aria-hidden") !== "true" && node.getAttribute("class") !== "sr-only")
        .map((node) => node.textContent).join("|");
      const hiddenText = () => trackBubble(root).childNodes.filter((node) => node.nodeType === 1 && node.getAttribute("aria-hidden") === "true")
        .map((node) => node.textContent).join("|");
      const nodes = {};
      const snap = (name) => { nodes[name] = stateNode(root); return { shown: trackBubble(root).textContent, heard: heard(), hidden: hiddenText() }; };
      const seen = {};
      await advance(9000);
      seen.plain = snap("plain");
      run.status = withProgress("reading", 9000);
      await advance(9000);
      seen.reading = snap("reading");
      run.status = withProgress("reading", 15000);                 // the tokens move, the step stays
      await advance(9000);
      seen.moreTokens = snap("moreTokens");
      await advance(3000);                                         // the clock ticks
      seen.ticked = snap("ticked");
      run.status = withProgress("editing", 15000);                 // the step changes
      await advance(9000);
      seen.editing = snap("editing");
      seen.alerts = alerts(root);
      seen.words = { reading: t("new_session.step.reading_message"), editing: t("new_session.step.editing"), working: t("new_session.track_working") };
      const same = (a, b) => nodes[a] === nodes[b];
      console.log(JSON.stringify({ plain: seen.plain.heard, reading: seen.reading, moreTokens: seen.moreTokens, ticked: seen.ticked,
        editing: seen.editing, sameNode: { tokens: same("reading", "moreTokens"), tick: same("moreTokens", "ticked"),
        step: same("ticked", "editing"), plainToStep: same("plain", "reading") },
        alerts: seen.alerts, words: seen.words, ref: run.ref }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    words = out["words"]
    heard_reading = f"{words['working']} · {words['reading']}"
    assert out["plain"] == words["working"]
    assert out["reading"]["heard"] == heard_reading and "k tokens" in out["reading"]["hidden"]
    assert re.search(r"\d+ s$", out["reading"]["shown"]) is not None or " min " in out["reading"]["shown"]
    # More tokens and a tick of the clock: what is heard is the same text in the same node; the hidden part moved.
    for name in ("moreTokens", "ticked"):
        assert out[name]["heard"] == heard_reading, name
    assert out["moreTokens"]["hidden"] != out["reading"]["hidden"]
    assert out["sameNode"] == {"tokens": True, "tick": True, "step": False, "plainToStep": False}
    # A new step: a new node (so the log announces it) with the new name.
    assert out["editing"]["heard"] == f"{words['working']} · {words['editing']}"
    assert out["alerts"] == []
    assert not any(mark in out["editing"]["shown"] for mark in MARKS)


@needs_node
def test_an_old_progress_on_screen_is_todays_line_and_approval_still_wins():
    out = scene(r"""
      const run = await launchAndHold({ lang: "en", appearsAt: 0 });
      const root = run.root;
      run.status = { task: run.running(), latest_result: null,
        progress: { step: "reading", tokens_in: 9000, tokens_out: 3000, at: iso(Date.now() - 90000) } };
      await advance(9000);
      const old = stateText(root);
      run.status = { task: run.running({ continuity: { mode: "manual", attention: { kind: "approval_pending", since: iso(Date.now()),
        last_output_at: null, source: "stdout" } } }), latest_result: null,
        progress: { step: "reading", tokens_in: 9000, tokens_out: 3000, at: iso(Date.now() - 2000) } };
      await advance(9000);
      const approval = stateText(root);
      run.status = { task: run.running(), latest_result: null, progress: null };
      await advance(9000);
      console.log(JSON.stringify({ old, approval, none: stateText(root), words: t("new_session.track_approval") }));
      render(null, root);
    """)
    assert out["old"] == "Working" and out["none"] == "Working"
    assert out["approval"] == out["words"]


def scene(steps: str) -> dict:
    return run_folder_scene(EXECUTOR + CLOCK + steps)


# --- launch_status (criterion 4) ---------------------------------------------------------------------------------------

def add_progress(world, task_id: str, attempt: int, step: str, tokens_in=None, tokens_out=None, **extra) -> None:
    store = world.services.executors._store
    task = world.services.tasks.get_task(task_id)
    with store.transaction() as conn:
        store.append_event(conn, "executor.progress", actor="system:watcher", group_id=str(task["group_id"]), task_id=task_id,
                           cause="executor progress", ref="claude_cli",
                           payload={"attempt": attempt, "step": step, "tokens_in": tokens_in, "tokens_out": tokens_out,
                                    "elapsed_seconds": 12.0, **extra})


def launched(world) -> str:
    world.configure({"claude_cli"})
    response = post_launch(world, launch_body("claude_cli"))
    assert response.status_code == 200, response.text
    return response.json()["task_id"]


def status_of(world, task_id: str):
    response = world.client.get(GUI_LAUNCH + "/" + task_id, headers=world.auth)
    assert response.status_code == 200, response.text
    return response.json()


def test_the_status_says_progress_null_when_there_are_no_events_and_the_last_event_when_there_are(world):
    task_id = launched(world)
    assert status_of(world, task_id)["progress"] is None
    assert world.client.get(GUI_LAUNCH + "/" + task_id).status_code == 401              # the same token as before

    add_progress(world, task_id, 1, "reading", 9000, 3000)
    add_progress(world, task_id, 1, "editing", 12000, 4000)
    body = status_of(world, task_id)
    progress = body["progress"]
    assert set(progress) == {"step", "tokens_in", "tokens_out", "at"}
    assert (progress["step"], progress["tokens_in"], progress["tokens_out"]) == ("editing", 12000, 4000)
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d", progress["at"])
    assert body["task"]["task_id"] == task_id and body["latest_result"]["attempt"] == 1  # the rest of the status is as before


def test_the_status_progress_is_the_one_of_the_current_attempt_and_never_holds_more_than_its_four_fields(world):
    task_id = launched(world)
    attempt = world.services.tasks.get_task(task_id)["attempt"]
    add_progress(world, task_id, attempt + 1, "searching", 1, 2)                        # an attempt that is not the current one
    assert status_of(world, task_id)["progress"] is None
    add_progress(world, task_id, attempt, "thinking", None, None, path="C:\\nowhere-qx7", command="Remove-Item qx7")
    progress = status_of(world, task_id)["progress"]
    assert progress["step"] == "thinking" and progress["tokens_in"] is None and progress["tokens_out"] is None
    assert set(progress) == {"step", "tokens_in", "tokens_out", "at"}
    assert not any(mark in json.dumps(progress) for mark in MARKS)
    # A step or a figure outside the closed lists is never passed on as it came.
    add_progress(world, task_id, attempt, "qx7output C:\\nowhere-qx7", "9000", -5)
    progress = status_of(world, task_id)["progress"]
    assert progress["step"] == "unknown" and progress["tokens_in"] is None and progress["tokens_out"] is None


def test_reading_the_status_writes_nothing(world):
    task_id = launched(world)
    add_progress(world, task_id, 1, "reading", 5, 6)
    before = len(world.services.tasks.events(after=0, limit=1000))
    for _ in range(3):
        status_of(world, task_id)
    assert len(world.services.tasks.events(after=0, limit=1000)) == before


def test_launch_status_only_reads_the_progress_events_of_its_task(world):
    source = (STATIC_DIR.parent / "executor_launch_api.py").read_text(encoding="utf-8")
    body = source[source.index("def launch_status("):source.index("async def _folder_scope(")]
    assert "executor.progress" in body or "PROGRESS_EVENT" in source
    assert "INSERT" not in body and "UPDATE" not in body and "DELETE" not in body
    assert "append_event" not in body

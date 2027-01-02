# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T81: a late or failed answer never takes from the person what they chose or wrote.

Everything runs on the fake page with the real page code: the test holds each answer of the server and lets it go in the order
that used to lose something. Nothing here launches an app or reads a folder."""
from __future__ import annotations

import json

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_chat_switch import SEND_AND_HOLD, switch_scene
from tests.test_chat_switch_full import CUTS
from tests.test_gui5_t70 import FOCUS
from tests.test_gui5_t73 import APPROVING, CUT_CLOCK
from tests.test_gui5_t80 import asked
from tests.test_gui9_launch import needs_node
from tests.test_gui9_new_session_visual import FOLDER_OFFICE_ROUTES
from tests.test_gui_executor_chat_tracking import scene as chat_scene
from tests.test_gui_executor_reopen import scene as reopen_scene
from tests.test_gui_executor_send_approves import scene as send_scene
from tests.test_gui_project_folders import run_folder_scene
from tests.test_ux_t34 import STOPPED

JS = STATIC_DIR / "js"

# An answer that waits until the test lets it go, and «drawn»: the page took what it was given and drew it (two frames, which
# is a condition of the page and not a guess of time).
HELD = r"""
  const hold = (key) => {
    const held = { asked: 0, free: [] };
    api.routes[key] = () => { held.asked += 1; return new Promise((resolve) => { held.free.push(resolve); }); };
    return held;
  };
  const drawn = async () => { for (let i = 0; i < 2; i += 1) await new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0))); };
"""

# -------- P2: a late folder list --------

FOLDERS = HELD + r"""
  const LIST = "GET /gui/api/project-folders";
  const rowsOf = (root) => allByClass(root, "ns-folder-pick").map((node) => byClass(node, "ns-folder-name").textContent);
  const pickRow = (root, name) => click(allByClass(root, "ns-folder-pick").find((node) => node.textContent.includes(name)));
  const openHeld = async (root, held, asked) => {
    if (byClass(root, "ns-folder-menu")) {
      click(byClass(root, "ns-folder-btn"));
      await waitUntil(() => !byClass(root, "ns-folder-menu"), 5000, "the folder menu closed");
    }
    click(byClass(root, "ns-folder-btn"));
    await waitUntil(() => held.asked === asked, 5000, "the folder list asked " + asked + " times");
  };
"""


@needs_node
def test_a_late_folder_list_does_not_bring_back_the_folder_chosen_before():
    out = run_folder_scene(FOLDERS + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: "task-1", launch: { outcome: "started" },
        status: { task: { state: "submitted", status: "queued", sessions: [], attempts: [] } } });
      api.folders = [folder("fld-a", "first-site"), folder("fld-b", "second-site")];
      const root = await mount("en");
      await chooseRow(root, 2, "first-site");
      const held = hold(LIST);
      await openHeld(root, held, 1);                 // the list asks while the first folder is the chosen one…
      pickRow(root, "second-site");                  // …and the person chooses the other one before it answers
      await waitUntil(() => label(root).endsWith(": second-site"), 5000, "the second folder");
      held.free[0](reply({ folders: api.folders }));
      await drawn();
      const late = label(root);
      type(root, "Fix the page title");
      await drawn();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await waitUntil(() => byClass(root, "ns-confirm") || calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "the launch");
      if (byClass(root, "ns-confirm")) click(buttonNamed(byClass(root, "ns-confirm"), "Approve and launch"));
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "the launch");
      console.log(JSON.stringify({ late, sent: calls.find((call) => call.path === "/gui/api/executors/launch").body.folder_id }));
      render(null, root);
    """)
    assert out["late"].endswith(": second-site")
    assert out["sent"] == "fld-b"


@needs_node
def test_a_late_folder_list_does_not_undo_a_permission_just_confirmed():
    out = run_folder_scene(FOLDERS + r"""
      api.folders = [folder("fld-a", "first-site")];
      const root = await mount("en");
      await chooseRow(root, 1, "first-site");
      const held = hold(LIST);
      await openHeld(root, held, 1);
      const before = reply({ folders: [folder("fld-a", "first-site")] });   // read only, as it was when the list was read
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "the note");
      click(buttonNamed(root, "Let agents edit first-site"));
      await waitUntil(() => pill(root) === "Can edit", 5000, "can edit");
      held.free[0](before);
      await drawn();
      console.log(JSON.stringify({ pill: pill(root), rows: rowsOf(root) }));
      render(null, root);
    """)
    assert out == {"pill": "Can edit", "rows": ["first-site"]}


@needs_node
def test_only_the_last_folder_list_asked_for_is_shown():
    out = run_folder_scene(FOLDERS + r"""
      api.folders = [folder("fld-a", "first-site")];
      const root = await mount("en");
      await openMenu(root, 1);
      const held = hold(LIST);
      await openHeld(root, held, 1);
      await openHeld(root, held, 2);                 // closed and opened again: two lists are on their way
      held.free[1](reply({ folders: [folder("fld-a", "first-site"), folder("fld-b", "second-site")] }));
      await waitUntil(() => rowsOf(root).length === 2, 5000, "the last list");
      held.free[0](reply({ folders: [folder("fld-a", "first-site")] }));
      await drawn();
      console.log(JSON.stringify(rowsOf(root)));
      render(null, root);
    """)
    assert out == ["first-site", "second-site"]


@needs_node
def test_an_old_folder_list_that_fails_late_puts_no_error_over_the_last_one():
    out = run_folder_scene(FOLDERS + r"""
      api.folders = [folder("fld-a", "first-site")];
      const root = await mount("en");
      await openMenu(root, 1);
      const held = hold(LIST);
      await openHeld(root, held, 1);
      await openHeld(root, held, 2);
      held.free[1](reply({ folders: [folder("fld-a", "first-site"), folder("fld-b", "second-site")] }));
      await waitUntil(() => rowsOf(root).length === 2, 5000, "the last list");
      held.free[0](reply({ detail: { code: "database_busy", message: "Server message" } }, 503));
      await drawn();
      console.log(JSON.stringify({ rows: rowsOf(root), error: byClass(root, "ns-folder-error")?.textContent || "" }));
      render(null, root);
    """)
    assert out == {"rows": ["first-site", "second-site"], "error": ""}


@needs_node
def test_a_late_folder_list_does_not_bring_back_a_removed_row():
    out = run_folder_scene(FOLDERS + r"""
      api.folders = [folder("fld-a", "first-site"), folder("fld-b", "second-site")];
      const root = await mount("en");
      await openMenu(root, 2);
      const held = hold(LIST);
      await openHeld(root, held, 1);
      const before = reply({ folders: [...api.folders] });
      click(buttonNamed(allByClass(root, "ns-folder-row").find((node) => node.textContent.includes("second-site")), "Remove"));
      await waitUntil(() => rowsOf(root).length === 1, 5000, "the row removed");
      held.free[0](before);
      await drawn();
      console.log(JSON.stringify(rowsOf(root)));
      render(null, root);
    """)
    assert out == ["first-site"]


@needs_node
def test_the_folder_list_still_refreshes_the_folder_that_stays_chosen():
    out = run_folder_scene(FOLDERS + r"""
      api.folders = [folder("fld-a", "first-site")];
      const root = await mount("en");
      await chooseRow(root, 1, "first-site");
      const held = hold(LIST);
      await openHeld(root, held, 1);
      held.free[0](reply({ folders: [folder("fld-a", "first-site", { available: false, unavailable_reason: "folder_unavailable" })] }));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-unavailable")), 5000, "the folder is unavailable now");
      await openHeld(root, held, 2);
      held.free[1](reply({ folders: [] }));
      await waitUntil(() => !label(root).includes("first-site"), 5000, "the folder is no longer in the list");
      console.log(JSON.stringify({ label: label(root) }));
      render(null, root);
    """)
    assert "first-site" not in out["label"]


# -------- P4: a recent folder whose office could not be read --------

OFFICE = HELD + FOLDER_OFFICE_ROUTES + r"""
      const DETAIL = "GET /gui/api/offices/bakery-01";
      const office = api.routes[DETAIL];
      const where = (root) => byClass(root, "ns-where")?.textContent || "";
      const alerts = (root) => allElements(root).filter((node) => node.getAttribute("role") === "alert").map((node) => node.textContent.trim()).filter(Boolean);
      const resume = async () => {
        const root = await mount("en");
        await waitUntil(() => cards(root).length === 4, 5000, "four recent folders");
        click(card(root, "site-web"));
        await waitUntil(() => location.hash.startsWith("#new/office/bakery-01"), 5000, "the office of the folder");
        return root;
      };
"""


@needs_node
def test_a_recent_folder_keeps_its_area_when_the_office_could_not_be_read_and_says_so():
    out = run_folder_scene(OFFICE + r"""
      api.routes[DETAIL] = () => reply({ detail: { code: "database_busy", message: "Server message" } }, 503);
      const root = await resume();
      await waitUntil(() => alerts(root).some((text) => text.startsWith("Could not read the office:")), 5000, "why it was not read");
      const failed = { hash: location.hash, retry: Boolean(buttonNamed(root, "Retry")) };
      api.routes[DETAIL] = office;
      click(buttonNamed(root, "Retry"));
      await waitUntil(() => where(root).includes("Front desk") && !alerts(root).length, 5000, "the office read at last");
      console.log(JSON.stringify({ failed, hash: location.hash, where: where(root) }));
      render(null, root);
    """)
    assert out["failed"] == {"hash": "#new/office/bakery-01/front-desk", "retry": True}
    assert out["hash"] == "#new/office/bakery-01/front-desk" and "Front desk" in out["where"]


@needs_node
def test_a_recent_folder_keeps_its_area_when_only_the_first_read_of_the_office_failed():
    out = run_folder_scene(OFFICE + r"""
      let reads = 0;
      api.routes[DETAIL] = () => { reads += 1; if (reads === 1) throw new Error("offline"); return office(); };
      const root = await resume();
      const hash = location.hash;
      await waitUntil(() => reads === 2 && Boolean(byClass(root, "ns-office-chat")), 5000, "the office read by its page");
      await drawn();
      console.log(JSON.stringify({ hash, where: where(root), alerts: alerts(root) }));
      render(null, root);
    """)
    assert out["hash"] == "#new/office/bakery-01/front-desk"
    assert "Front desk" in out["where"] and out["alerts"] == []


@needs_node
def test_a_recent_folder_still_drops_an_area_that_its_office_no_longer_has():
    out = run_folder_scene(OFFICE + r"""
      api.routes[DETAIL] = () => reply({ id: "bakery-01", name: "Bakery", areas: [{ id: "kitchen", name: "Kitchen" }] });
      const root = await resume();
      console.log(JSON.stringify({ hash: location.hash }));
      render(null, root);
    """)
    assert out["hash"] == "#new/office/bakery-01"


# -------- P5: what is written for one wait --------

# The real form of the actions of a run, drawn again with each view as the page does after a poll or an answer.
REVIEW = HELD + r"""
  const { HumanActions } = await import(__HUMAN__);
  const sent = [];
  const askFor = (waiting, extra = {}) => ({ id: "run-1", status: waiting ? "waiting_human" : "running", terminal: false, cancel_requested: false,
    waiting, tool_approval: null, pending_human: null, corrections_allowed: true, counters: { budget_exhausted: false },
    artifacts: [], steps: [], ...extra });
  const review = (step, attempt = 1, extra = {}) => askFor({ reason: "review", step_id: step, attempt }, extra);
  const toolCall = (id) => askFor({ reason: "tool_approval", step_id: "write", attempt: 1 }, { tool_approval: {
    permission_request_id: id, step_id: "write", tool_id: "shell.run", summary: "Call " + id, impacts: [], actions: [], actions_omitted: "" } });
  const start = (mode = "advanced") => {
    setLanguage("en");
    setCurrentMode(mode);
    const root = document.createElement("div");
    const show = async (view) => {
      render(html`<${HumanActions} token="fake" view=${view} onUpdate=${() => {}} onStale=${() => {}} />`, root);
      await drawn();
    };
    return { root, show };
  };
  const put = async (root, id, text) => {
    const box = allElements(root).find((node) => node.id === id || node.getAttribute("aria-label") === id);
    box.value = text;
    box.emit("input", { target: box, currentTarget: box });
    await drawn();
  };
  const valueOf = (root, id) => allElements(root).find((node) => node.id === id || node.getAttribute("aria-label") === id)?.value ?? null;
  const press = async (root, text) => { click(buttonNamed(root, text)); await drawn(); };
  for (const action of ["changes", "reject"]) api.routes["POST /gui/api/runs/run-1/" + action] = (body) => { sent.push([action, body]); return reply(askFor(null)); };
  const written = (root) => ({ text: valueOf(root, "changes-feedback"), comment: valueOf(root, "Comment text 1") });
"""


def review_scene(scene: str) -> dict:
    return run_folder_scene((REVIEW + scene).replace("__HUMAN__", json.dumps((JS / "human-actions.js").as_uri())))


@needs_node
def test_what_was_written_for_one_review_does_not_stay_for_the_next():
    out = review_scene(r"""
      const { root, show } = start();
      const write = async (view) => {
        await show(view);
        await put(root, "changes-feedback", "Shorten the intro");
        await press(root, "Add comment");
        await put(root, "Comment text 1", "Name the source");
        return written(root);
      };
      const typed = await write(review("outline"));
      const after = {};
      await show(review("draft"));
      after.step = written(root);
      await write(review("draft"));
      await show(review("draft", 2));
      after.attempt = written(root);
      await write(review("draft", 2));
      await show(askFor({ reason: "budget_exhausted", step_id: "draft", attempt: 2 }));
      after.reason = written(root);
      allElements(root).find((node) => node.localName === "form").emit("submit");
      await drawn();
      console.log(JSON.stringify({ typed, after, sent }));
      render(null, root);
    """)
    assert out["typed"] == {"text": "Shorten the intro", "comment": "Name the source"}
    empty = {"text": "", "comment": None}
    assert out["after"] == {"step": empty, "attempt": empty, "reason": empty}
    assert out["sent"] == []                          # the words of the step before are never sent as a correction of this one


@needs_node
def test_the_same_wait_seen_again_keeps_what_is_being_written():
    out = review_scene(r"""
      const { root, show } = start();
      await show(review("outline"));
      await put(root, "changes-feedback", "Shorten the intro");
      await press(root, "Add comment");
      await put(root, "Comment text 1", "Name the source");
      await show(review("outline", 1, { updated_at: 2, artifacts: [{ data: { intro: "More" } }] }));   // a poll: same wait, new view
      await show(review("outline", 1, { cancel_requested: true }));
      console.log(JSON.stringify(written(root)));
      render(null, root);
    """)
    assert out == {"text": "Shorten the intro", "comment": "Name the source"}


@needs_node
def test_the_reason_to_reject_one_tool_call_does_not_stay_for_the_next():
    out = review_scene(r"""
      const { root, show } = start();
      await show(toolCall("call-1"));
      await press(root, "Reject");
      await put(root, "reject-reason", "It writes outside the folder");
      await show(toolCall("call-1"));
      const same = valueOf(root, "reject-reason");
      await show(toolCall("call-2"));                // the same step and attempt ask for another call
      const open = valueOf(root, "reject-reason");
      if (open === null) await press(root, "Reject");
      const next = valueOf(root, "reject-reason");
      console.log(JSON.stringify({ same, open, next }));
      render(null, root);
    """)
    assert out == {"same": "It writes outside the folder", "open": None, "next": ""}


@needs_node
@pytest.mark.parametrize("lang,words", [("en", "may have been done already"), ("es", "ya se haya hecho")])
def test_the_person_is_told_when_the_call_to_approve_may_be_done_already(lang, words):
    out = review_scene(r"""
      const { root, show } = start();
      setLanguage(__LANG__);
      const call = (maybe_done) => { const view = toolCall("call-1"); view.tool_approval.maybe_done = maybe_done; return view; };
      await show(call(false));
      const plain = root.textContent;
      await show(call(true));
      console.log(JSON.stringify({ plain, told: root.textContent }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert words in out["told"] and words not in out["plain"]


@needs_node
def test_the_word_that_an_action_was_done_stays_when_its_answer_brings_the_next_wait():
    out = review_scene(r"""
      const { root, show } = start("simple");
      let current = review("outline");
      const draw = () => render(html`<${HumanActions} token="fake" view=${current} onUpdate=${(next) => { current = next; draw(); }} onStale=${() => {}} />`, root);
      setCurrentMode("simple");
      api.routes["POST /gui/api/runs/run-1/changes"] = () => reply(review("outline", 2));
      draw();
      await drawn();
      await put(root, "changes-feedback", "Shorten the intro");
      allElements(root).find((node) => node.localName === "form").emit("submit");
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "message") && hasClass(node, "ok")), 5000, "the word that it was done");
      await drawn();
      console.log(JSON.stringify({ text: valueOf(root, "changes-feedback"), said: allElements(root).filter((node) => hasClass(node, "message")).length }));
      render(null, root);
    """)
    assert out == {"text": "", "said": 1}


@needs_node
@pytest.mark.parametrize("fails", ["offline", "refused"])
def test_a_correction_that_fails_when_the_run_moved_on_does_not_say_that_the_text_is_still_there(fails):
    out = review_scene(r"""
      const { root, show } = start();
      const held = hold("POST /gui/api/runs/run-1/changes");
      await show(review("outline"));
      await put(root, "changes-feedback", "A long correction");
      allElements(root).find((node) => node.localName === "form").emit("submit");
      await waitUntil(() => held.asked === 1, 5000, "the correction sent");
      await show(review("outline", 2));                 // another window tried again meanwhile
      const during = valueOf(root, "changes-feedback");
      held.free[0](__FAILS__ === "offline" ? Promise.reject(new TypeError("Failed to fetch"))
        : reply({ detail: { code: "invalid_state", message: "Server message" } }, 409));
      const said = () => allElements(root).filter((node) => hasClass(node, "message")).map((node) => node.textContent.trim());
      await waitUntil(() => said().length && !said()[0].startsWith("Sending"), 5000, "how it ended");
      await drawn();
      console.log(JSON.stringify({ during, after: valueOf(root, "changes-feedback"), said: said() }));
      render(null, root);
    """.replace("__FAILS__", json.dumps(fails)))
    assert out["during"] == "A long correction" and out["after"] == ""
    assert out["said"] == ["The run moved on, so what you wrote here was cleared. Look at how it is now."]


@needs_node
@pytest.mark.parametrize("lang,words", [("en", "The run moved on, so what you wrote here was cleared."),
                                        ("es", "La ejecución avanzó y se borró lo que habías escrito aquí.")])
def test_words_cleared_because_the_run_moved_on_are_not_cleared_in_silence(lang, words):
    out = review_scene(r"""
      const { root, show } = start();
      setLanguage(__LANG__);
      const said = () => allElements(root).filter((node) => hasClass(node, "message")).map((node) => node.textContent.trim());
      await show(review("outline"));
      await show(review("outline", 2));                 // nothing was written: there is nothing to say
      const quiet = said();
      await put(root, "changes-feedback", "Half a thought");
      await show(review("draft"));
      console.log(JSON.stringify({ quiet, said: said() }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert out["quiet"] == [] and len(out["said"]) == 1 and out["said"][0].startswith(words)


# The form of an answer by hand, over a run whose step another window may answer first.
BY_HAND = r"""
  const step = (name, attempt = 1) => askFor({ reason: "execute_step", step_id: name, attempt },
    { pending_human: { step_id: name, attempt, expected_contract: "Draft" } });
  const prompted = (name, attempt = 1) => ({ step_id: name, attempt, prompt: "Write the " + name, prompt_id: "p", prompt_version: "1", expected_contract: "Draft" });
  const NEXT = "GET /gui/api/runs/run-1/human-next", SUBMIT = "POST /gui/api/runs/run-1/human-submit";
  const form = (root) => allElements(root).find((node) => node.id === "human-response") || null;
  const write = async (root, text) => {
    await waitUntil(() => form(root), 5000, "the form");
    await put(root, "human-response", text);
  };
  const late = (root) => allByClass(root, "late-answer").map((node) => node.textContent.replace(/\s+/g, " ").trim());
"""


@needs_node
@pytest.mark.parametrize("sent", [True, False], ids=["sent", "being-written"])
@pytest.mark.parametrize("lang,words,discard", [("en", "This answer was not saved", "Discard this answer"), ("es", "Esta respuesta no se guardó", "Descartar esta respuesta")])
def test_an_answer_that_another_window_made_late_stays_until_it_is_discarded(sent, lang, words, discard):
    out = review_scene(BY_HAND + r"""
      const { root, show } = start("simple");
      setLanguage(__LANG__);
      api.routes[NEXT] = () => reply(prompted("draft"));
      await show(step("draft"));
      await write(root, "An answer that took an hour");
      if (__SENT__) {
        let refused = 0;
        api.routes[SUBMIT] = () => { refused += 1; return reply({ detail: { code: "invalid_state", message: "x", details: { reason: "not_waiting" } } }, 409); };
        allElements(root).find((node) => node.localName === "form").emit("submit");
        await waitUntil(() => refused === 1, 5000, "the answer refused");
        await drawn();
      }
      const before = late(root);                       // the form is still there with the text in it
      await show(review("draft"));
      const shown = late(root);
      api.routes[NEXT] = () => reply(prompted("summary"));
      await show(step("summary"));                     // the next step has a form of its own: empty, and the text beside it
      const next = { late: late(root).length, form: (await waitUntil(() => form(root), 5000, "the next form"), form(root).value) };
      await press(root, __DISCARD__);
      console.log(JSON.stringify({ before, shown, next, left: late(root) }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)).replace("__SENT__", json.dumps(sent)).replace("__DISCARD__", json.dumps(discard)))
    assert out["before"] == [] and out["left"] == []
    assert len(out["shown"]) == 1 and words in out["shown"][0] and "An answer that took an hour" in out["shown"][0]
    assert out["next"] == {"late": 1, "form": ""}


@needs_node
def test_an_answer_that_was_saved_or_erased_or_belongs_to_another_run_is_not_told_as_late():
    out = review_scene(BY_HAND + r"""
      const { root } = start("simple");
      let current = step("draft");
      const seen = [];
      const draw = () => { render(html`<${HumanActions} token="fake" view=${current} onUpdate=${(next) => { current = next; draw(); }} onStale=${() => {}} />`, root); };
      api.routes[NEXT] = () => reply(prompted("draft"));
      api.routes[SUBMIT] = () => reply(review("draft"));
      draw(); await drawn();
      await write(root, "The answer that was saved");
      allElements(root).find((node) => node.localName === "form").emit("submit");
      await waitUntil(() => current.waiting.reason === "review", 5000, "the answer saved");
      await drawn();
      const saved = late(root);
      api.routes[NEXT] = () => reply(prompted("draft", 2));
      current = step("draft", 2); draw(); await drawn();
      await write(root, "Half an answer");
      current = { ...review("draft"), id: "run-2" }; draw(); await drawn();
      const other = late(root);
      current = step("draft", 2); draw(); await drawn();
      await write(root, " ");                          // the person erased it
      current = review("draft", 2); draw(); await drawn();
      console.log(JSON.stringify({ saved, other, erased: late(root) }));
      render(null, root);
    """)
    assert out == {"saved": [], "other": [], "erased": []}


@needs_node
def test_the_form_never_shows_the_prompt_of_a_step_that_is_not_the_one_on_the_screen():
    """The run moved on between the view and its prompt: an answer written there would carry the name of the next step."""
    out = review_scene(BY_HAND + r"""
      const { root } = start("simple");
      let current = step("draft"), stale = 0;
      const draw = () => { render(html`<${HumanActions} token="fake" view=${current} onUpdate=${() => {}} onStale=${() => { stale += 1; }} />`, root); };
      const held = hold(NEXT);
      draw();
      await waitUntil(() => held.asked === 1, 5000, "the prompt asked");
      held.free[0](reply(prompted("summary")));
      await drawn();
      const first = { form: Boolean(form(root)), other: root.textContent.includes("Write the summary"), stale };
      current = step("summary"); draw();
      await waitUntil(() => held.asked === 2, 5000, "the prompt asked again");
      held.free[1](reply(prompted("summary")));
      await drawn();
      console.log(JSON.stringify({ first, then: { form: Boolean(form(root)), stale } }));
      render(null, root);
    """)
    assert out == {"first": {"form": False, "other": False, "stale": 1}, "then": {"form": True, "stale": 1}}


@needs_node
def test_every_decision_says_which_wait_was_on_the_screen():
    """ORQ-T83: another window may have moved the run on; a decision of this one never falls on the wait of now."""
    out = review_scene(r"""
      const { root, show } = start();
      for (const action of ["approve", "regenerate", "cancel"]) api.routes["POST /gui/api/runs/run-1/" + action] = (body) => { sent.push([action, body]); return reply(askFor(null)); };
      await show(review("draft", 2));
      await put(root, "changes-feedback", "Shorter");
      allElements(root).find((node) => node.localName === "form").emit("submit"); await drawn();
      for (const names of [["Approve"], ["Regenerate"], ["Reject", "Reject run"], ["Cancel run", "Cancel run"]]) {
        await show(review("draft", 2));
        for (const name of names) await press(root, name);
      }
      await show(toolCall("call-1"));
      await press(root, "Approve this call");
      console.log(JSON.stringify(sent));
      render(null, root);
    """)
    shown = {"waiting_reason": "review", "step_id": "draft", "attempt": 2}
    assert out == [["changes", {"feedback": "Shorter", **shown}], ["approve", shown], ["regenerate", shown], ["reject", {"feedback": "", **shown}], ["cancel", {}],
                   ["approve", {"permission_request_id": "call-1", "waiting_reason": "tool_approval", "step_id": "write", "attempt": 1}]]


# -------- P1: a send that fails after «Fresh chat» --------

# «soon»: as soon as it is so; at its limit the test goes on, and its assertions say what is missing.
RETURNED = r"""
  const soon = async (ready) => { for (const end = performance.now() + 20000; performance.now() < end && !ready(); ) await pause(10); await pause(50); };
  const back = (root) => byClass(root, "ns-returned");
  const back_ = (root) => ({ text: back(root)?.textContent || "", role: back(root)?.getAttribute("role") || "",
    edit: back(root) ? buttonNamed(back(root), t("new_session.edit_message"))?.disabled ?? null : null,
    link: back(root) ? allElements(back(root)).find((node) => node.localName === "a")?.getAttribute("href") || "" : "" });
  const freshChat = async (root) => {
    await waitFor(() => Boolean(buttonNamed(root, t("chat_switch.plus_clear"))), "«Fresh chat»");
    click(buttonNamed(root, t("chat_switch.plus_clear")));
    await waitFor(() => location.hash === "#new" && !byClass(root, "ns-track") && box(root) && !box(root).disabled, "the new chat");
    await waitFor(() => byId(root, "ns-executor-trigger")?.textContent.includes("gpt-test"), "the same model");
  };
  const hold = () => {                                  // the next launch POST waits
    const held = { free: null };
    api.routes["POST /gui/api/executors/launch"] = () => new Promise((resolve) => { held.free = resolve; });
    return held;
  };
  const last = () => launches().at(-1).body;
"""


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_a_send_refused_after_fresh_chat_gives_its_text_back_to_the_empty_box(lang):
    out = chat_scene(RETURNED + r"""
      const run = await launchAndHold({ appearsAt: 0, lang: __LANG__ });
      await advance(5000);
      const root = run.root;
      await freshChat(root);
      const before = { box: box(root).value, alerts: alerts(root), notice: Boolean(byClass(root, "ns-cleared-notice")) };
      run.release(refuse(409, "executor_busy"));
      await soon(() => box(root).value);
      const after = { box: box(root).value, alerts: alerts(root).length, notice: Boolean(byClass(root, "ns-cleared-notice")), twice: Boolean(back(root)) };
      const again = hold();
      submit(root);
      await soon(() => launches().length === 2 && Boolean(again.free));
      console.log(JSON.stringify({ before, after, sent: last(), first: launches()[0].body, posts: launches().length }));
      render(null, root);
    """.replace("__LANG__", json.dumps(lang)))
    assert out["before"] == {"box": "", "alerts": [], "notice": True}
    # As any refused send: the text in the box and why. «The app is still working in the previous chat» is not true any more.
    assert out["after"] == {"box": "Fix the page title", "alerts": 1, "notice": False, "twice": False}
    assert out["posts"] == 2 and {**out["sent"], "launch_ref": ""} == {**out["first"], "launch_ref": ""}


WITH_FOLDERS = RETURNED + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.folders = [folder("fld-1", "site-web"), folder("fld-2", "notes")];
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await chooseRow(root, 2, "site-web");
      await ready(root, "Fix the page title\nand the footer");
      const first = hold();
      submit(root);
      await waitFor(() => Boolean(first.free), "the launch");
      await freshChat(root);
"""


@needs_node
def test_a_send_refused_after_fresh_chat_never_mixes_with_what_is_being_written():
    out = chat_scene(WITH_FOLDERS + r"""
      await waitFor(() => label(root).includes("site-web"), "the same folder");
      await chooseRow(root, 2, "notes");
      type(root, "Being written now");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const seen = { box: box(root).value, folder: label(root), alerts: alerts(root), ...back_(root) };
      type(root, "");
      await soon(() => back_(root).edit === false);
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value && label(root).includes("site-web") && !byClass(root, "ns-send").disabled);
      const taken = { box: box(root).value, folder: label(root), left: Boolean(back(root)) };
      const again = hold();
      submit(root);
      await soon(() => launches().length === 2 && Boolean(again.free));
      console.log(JSON.stringify({ seen, taken, sent: last(), words: { not: t("chat_questions.not_sent", { app: "Codex" }),
        wait: t("new_session.blocker_unsent_text") } }));
      render(null, root);
    """)
    seen = out["seen"]
    assert seen["box"] == "Being written now" and seen["folder"].endswith(": notes") and seen["alerts"] == []
    assert seen["role"] == "status" and out["words"]["not"] in seen["text"] and "Fix the page title\nand the footer" in seen["text"]
    assert "Codex · gpt-test · Folder: site-web" in seen["text"]          # what was chosen for it
    assert seen["edit"] is True and out["words"]["wait"] in seen["text"]   # disabled while the box has other words, and it says why
    assert out["taken"] == {"box": "Fix the page title\nand the footer", "folder": "Folder: site-web", "left": False}
    assert out["sent"]["task"] == "Fix the page title\nand the footer" and out["sent"]["folder_id"] == "fld-1"
    assert out["sent"]["executor_id"] == "codex_cli" and out["sent"]["model"] == "gpt-test"


@needs_node
def test_other_choices_in_the_new_chat_keep_the_text_out_of_its_empty_box_until_the_person_takes_or_discards_it():
    out = chat_scene(WITH_FOLDERS + r"""
      await chooseRow(root, 2, "notes");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const seen = { box: box(root).value, folder: label(root), ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("thread.office.discard")));
      await soon(() => !back(root));
      console.log(JSON.stringify({ seen, left: Boolean(back(root)), box: box(root).value }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "" and out["seen"]["folder"].endswith(": notes")
    assert "Fix the page title" in out["seen"]["text"] and out["seen"]["edit"] is False
    assert out["left"] is False and out["box"] == ""


@needs_node
def test_a_send_that_failed_while_another_section_was_open_is_shown_on_the_way_back():
    out = chat_scene(RETURNED + r"""
      const run = await launchAndHold({ appearsAt: 0 });
      await advance(5000);
      render(null, run.root);                            // Tasks, for example
      run.release(refuse(409, "executor_busy"));
      await pause(50);
      thaw();
      const root = await mount("en");
      await soon(() => back(root));
      const seen = { box: box(root).value, ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, box: box(root).value, left: Boolean(back(root)) }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "" and "Fix the page title" in out["seen"]["text"]
    assert out["box"] == "Fix the page title" and out["left"] is False


@needs_node
@pytest.mark.parametrize("mode", ["single", "orchestrator"])
def test_the_screens_without_an_app_show_it_too(mode):
    out = chat_scene(RETURNED + r"""
      const run = await launchAndHold({ appearsAt: 0, mode: "advanced" });
      await advance(5000);
      const root = run.root;
      await freshChat(root);
      await chooseMode(root, __MODE__);
      await waitFor(() => !byId(root, "ns-executor-trigger"), "the screen without an app");
      run.release(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const seen = back_(root);
      type(root, "Other words");
      await soon(() => back_(root).edit === true);
      seen.over = back_(root).edit;
      type(root, "");
      await soon(() => back_(root).edit === false);
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => byId(root, "ns-executor-trigger") && box(root).value);
      console.log(JSON.stringify({ seen, box: box(root).value, app: byId(root, "ns-executor-trigger")?.getAttribute("title") || "" }));
      render(null, root);
    """.replace("__MODE__", json.dumps(mode)))
    assert "Fix the page title" in out["seen"]["text"] and out["seen"]["edit"] is False
    assert out["seen"]["over"] is True                                     # never over what is being written
    assert out["box"] == "Fix the page title" and out["app"].startswith("Codex · gpt-test")


FOLLOW = RETURNED + r"""
      api.connections = [codex(50)];
      api.executors = codexOptions();
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5, { turns: [
        { by: "person", text: "Fix the page title" }, { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." }] }));
      api.routes["GET /gui/api/tasks/" + TASK_ID] = () => reply({ task_id: TASK_ID, attempt: 1, state: "submitted", result: { attempt: 1 } });
      const CHAT = "#new/exec/" + TASK_ID;
      const root = await reopen(CHAT);
      await waitFor(() => box(root) && !box(root).disabled, "the finished chat");
      await ready(root, "Now check the links");
      const first = hold();
      submit(root);
      await waitFor(() => Boolean(first.free), "the follow-up");
"""


@needs_node
def test_a_follow_up_refused_after_fresh_chat_says_so_and_waits_in_its_own_chat():
    out = reopen_scene(FOLLOW + r"""
      await freshChat(root);
      type(root, "Being written now");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const seen = { box: box(root).value, alerts: alerts(root), ...back_(root) };
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat of the follow-up");
      await soon(() => box(root).value);
      const own = { box: box(root).value, alerts: alerts(root).length, left: Boolean(back(root)) };
      location.hash = "#new";
      await waitFor(() => !byClass(root, "ns-executor-response"), "the new chat again");
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, own, fresh: { box: box(root).value, left: Boolean(back(root)) }, chat: CHAT }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "Being written now" and out["seen"]["alerts"] == []
    assert "Now check the links" in out["seen"]["text"] and out["seen"]["link"] == out["chat"]
    assert out["seen"]["edit"] is None                                     # its place is the chat it was written for
    assert out["own"] == {"box": "Now check the links", "alerts": 1, "left": False}
    assert out["fresh"] == {"box": "Being written now", "left": False}


@needs_node
def test_a_follow_up_that_the_server_kept_but_the_app_cannot_go_on_with_is_told_and_not_put_twice():
    out = reopen_scene(FOLLOW + r"""
      await freshChat(root);
      const waiting = doneOf(Date.now() - 10000, 5, { turns: [{ by: "person", text: "Fix the page title" },
        { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." }, { by: "person", text: "Now check the links" }] });
      waiting.task.state = waiting.task.status = "needs_changes";        // the server saved it before it asked the app
      api.routes["GET " + STATUS_PATH] = () => reply(waiting);
      first.free(reply({ detail: { code: "resume_unavailable", message: "", details: { reason: "no_stored_session" } } }, 409));
      await soon(() => back(root));
      const seen = { box: box(root).value, ...back_(root) };
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-follow-resume")) && !back(root), "the offer of its chat");
      console.log(JSON.stringify({ seen, box: box(root).value, offer: byClass(root, "ns-follow-resume").textContent,
        go: t("new_session.follow_up_new_session"), chat: CHAT }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "" and "Now check the links" in out["seen"]["text"] and out["seen"]["link"] == out["chat"]
    assert out["go"] in out["offer"] and out["box"] == ""


@needs_node
def test_a_message_written_in_the_card_of_another_app_comes_back_when_its_send_fails_after_fresh_chat():
    out = switch_scene(RETURNED + SEND_AND_HOLD + r"""
      const chat = location.hash;
      await freshChat(root);
      release(refuse(409, "executor_paused"));
      await soon(() => back(root));
      const seen = { box: box(root).value, ...back_(root) };
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-executor-response")), 5000, "the chat it was written in");
      await pause(150);
      const own = { box: box(root).value, ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, chat, own, taken: { box: box(root).value, alerts: alerts(root).length, left: Boolean(back(root)) },
        words: t("chat_questions.not_sent", { app: "Copilot" }) }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "" and out["words"] in out["seen"]["text"] and "Finish the footer" in out["seen"]["text"]
    assert out["seen"]["link"] == out["chat"]
    # It was for Copilot and this is the chat of Codex: it says so and waits for the person, who decides to write it here.
    assert out["own"]["box"] == "" and out["words"] in out["own"]["text"] and out["own"]["edit"] is False
    assert out["taken"] == {"box": "Finish the footer", "alerts": 0, "left": False}


@needs_node
def test_a_follow_up_that_waits_is_not_lost_when_its_chat_cannot_be_opened():
    out = reopen_scene(FOLLOW + r"""
      await freshChat(root);
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const status = api.routes["GET " + STATUS_PATH];
      api.routes["GET " + STATUS_PATH] = () => refuse(500, "broken");
      location.hash = CHAT;
      await waitFor(() => !box(root) && !buttonNamed(root, t("chat_switch.plus_clear")), "the chat that cannot be read");
      await pause(100);
      location.hash = "#new";
      await waitFor(() => Boolean(box(root)), "the new chat again");
      await soon(() => back(root));
      const still = back_(root).text;
      api.routes["GET " + STATUS_PATH] = status;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat of the follow-up");
      await soon(() => box(root).value);
      console.log(JSON.stringify({ still, box: box(root).value, left: Boolean(back(root)) }));
      render(null, root);
    """)
    assert "Now check the links" in out["still"]
    assert out["box"] == "Now check the links" and out["left"] is False


@needs_node
def test_a_follow_up_refused_while_its_chat_was_opened_again_goes_back_to_its_box():
    out = reopen_scene(FOLLOW + r"""
      await freshChat(root);
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat of the follow-up");
      first.free(refuse(409, "executor_busy"));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ box: box(root).value, alerts: alerts(root).length, left: Boolean(back(root)) }));
      render(null, root);
    """)
    assert out == {"box": "Now check the links", "alerts": 1, "left": False}


@needs_node
@pytest.mark.parametrize("found", ["nothing", "the task", "unreadable"])
def test_a_connection_cut_after_fresh_chat_gives_back_only_what_did_not_arrive(found):
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      const FOUND = __FOUND__;
      let cut = null;
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => {
          if (FOUND === "unreadable") throw new TypeError("Failed to fetch");
          return FOUND === "nothing" ? refuse(404, "not_found") : reply(status(body));
        };
        return new Promise((_resolve, reject) => { cut = () => reject(new TypeError("Failed to fetch")); });
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => Boolean(cut), "the approved launch");
      await freshChat(root);
      const before = reads().length;
      cut();
      await soon(() => reads().length >= before + (FOUND === "nothing" ? 2 : 1));
      if (FOUND === "the task") await pause(100);        // nothing is to come
      else await soon(() => box(root).value || back(root));
      const seen = { box: box(root).value, alerts: alerts(root).length, ...back_(root) };
      let ref = "";
      if (back(root)) {
        click(buttonNamed(back(root), t("new_session.edit_message")));
        await soon(() => box(root).value);
      }
      if (box(root).value) {
        await waitFor(() => !byClass(root, "ns-send").disabled, "ready to send");
        const count = launches().length;
        submit(root);
        await waitFor(() => launches().length > count, "the message sent again");
        ref = last().launch_ref;
      }
      console.log(JSON.stringify({ seen, sameName: ref === launches()[0].body.launch_ref, ref, name: launches()[0].body.launch_ref,
        words: { unknown: t("new_session.cut_unknown") } }));
      render(null, root);
      process.exit(0);
    """.replace("__FOUND__", json.dumps(found)))
    seen = out["seen"]
    if found == "the task":                                                # it arrived: there is nothing to give back
        assert seen["box"] == "" and seen["text"] == "" and out["ref"] == ""
    elif found == "nothing":
        assert seen["box"] == "Fix the page title" and seen["alerts"] == 1 and seen["text"] == ""
        assert out["sameName"] is True                                     # the same name: it can never start twice
    else:
        assert seen["box"] == "" and out["words"]["unknown"] in seen["text"] and "Fix the page title" in seen["text"]
        assert seen["link"] == "#new/exec/gui-executor-" + out["name"] and out["sameName"] is True


@needs_node
@pytest.mark.parametrize("arrived", [False, True])
def test_a_follow_up_cut_after_fresh_chat_comes_back_only_if_its_chat_does_not_have_it(arrived):
    approved = "const first = {}; approving(() => new Promise((resolve) => { first.free = resolve; }));"   # only an approved send can be cut
    out = reopen_scene(FOLLOW.replace("const first = hold();", approved) + r"""
      await freshChat(root);
      const found = doneOf(Date.now() - 10000, 5, { turns: [{ by: "person", text: "Fix the page title" },
        { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." },
        ...(__ARRIVED__ ? [{ by: "person", text: "Now check the links" }] : [])] });
      let seen = 0;
      api.routes["GET " + STATUS_PATH] = () => { seen += 1; return reply(found); };
      first.free(Promise.reject(new TypeError("Failed to fetch")));
      await soon(() => seen >= (__ARRIVED__ ? 1 : 2));
      if (__ARRIVED__) await pause(100);
      else await soon(() => back(root));
      console.log(JSON.stringify({ box: box(root).value, ...back_(root), chat: CHAT, unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """.replace("__ARRIVED__", json.dumps(arrived)), clock=CUT_CLOCK)
    assert out["box"] == ""
    if arrived:
        assert out["text"] == ""
    else:
        assert "Now check the links" in out["text"] and out["unknown"] not in out["text"] and out["link"] == out["chat"]


@needs_node
def test_a_corrected_message_left_while_it_was_sent_is_not_lost_when_the_first_one_had_arrived():
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      let first = null;
      approving((body) => {
        first = body;
        api.routes["GET " + statusPath(body)] = () => refuse(404, "not_found");
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => alerts(root).length === 1 && box(root).value === "Fix the page title", "the text back after the cut");
      const again = hold();
      await ready(root, "Fix the page title and the footer");
      submit(root);
      await waitFor(() => Boolean(again.free), "the corrected message");
      await freshChat(root);
      api.routes["GET " + statusPath(first)] = () => reply(status(first, "submitted"));
      again.free(reply({ detail: { code: "launch_ref_used", message: "Server message", details: {} } }, 409));
      await soon(() => back(root));
      const seen = { box: box(root).value, ...back_(root) };
      location.hash = "#new/exec/gui-executor-" + first.launch_ref;
      await waitFor(() => !byClass(root, "ns-welcome") && box(root), "the chat of the first message");
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, chat: location.hash, own: box(root).value, left: Boolean(back(root)) }));
      render(null, root);
      process.exit(0);
    """)
    assert out["seen"]["box"] == "" and "Fix the page title and the footer" in out["seen"]["text"]
    assert out["seen"]["link"] == out["chat"]
    assert out["own"] == "Fix the page title and the footer" and out["left"] is False


@needs_node
def test_fresh_chat_while_it_is_not_known_whether_a_message_arrived_keeps_the_message():
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => { throw new TypeError("Failed to fetch"); };
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => byClass(root, "ns-cut-status")?.textContent.includes(t("new_session.cut_unknown")), "nobody knows");
      await freshChat(root);
      await soon(() => back(root));
      console.log(JSON.stringify({ box: box(root).value, ...back_(root), unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """)
    assert out["box"] == "" and out["unknown"] in out["text"] and "Fix the page title" in out["text"]


@needs_node
@pytest.mark.parametrize("leaves", [False, True])
def test_a_server_that_hangs_while_a_message_is_looked_for_does_not_keep_the_message(leaves):
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      const limit = globalThis.setTimeout;
      globalThis.setTimeout = (fn, ms, ...args) => limit(fn, ms === 20000 ? 300 : ms, ...args);   // the time one read may take
      let asked = 0;
      approving((body) => {
        api.routes["GET " + statusPath(body)] = () => { asked += 1; return new Promise(() => {}); };   // never answers
        throw new TypeError("Failed to fetch");
      });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => asked > 0, "the message looked for");
      if (__LEAVES__) await freshChat(root);
      const again = () => buttonNamed(root, t("new_session.cut_check_again"));
      await soon(() => (__LEAVES__ ? back(root) : again() && !again().disabled));
      console.log(JSON.stringify({ text: (__LEAVES__ ? back_(root).text : byClass(root, "ns-cut-status")?.textContent) || "",
        free: __LEAVES__ || Boolean(again() && !again().disabled), unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """.replace("__LEAVES__", json.dumps(leaves)))
    assert out["free"] is True and out["unknown"] in out["text"]
    if leaves:
        assert "Fix the page title" in out["text"]


# -------- P1: what comes back is what was sent, once, and never over other words --------

# Only an approved send can be cut: this is the follow-up of FOLLOW with the person's click.
APPROVED_FOLLOW = FOLLOW.replace("const first = hold();",
                                 "const first = {}; const gates = []; approving(() => new Promise((resolve) => { first.free ||= resolve; gates.push(resolve); }));")
OFFLINE = "Promise.reject(new TypeError('Failed to fetch'))"


@needs_node
@pytest.mark.parametrize("how", ["left", "checked"])
def test_a_message_comes_back_with_the_choices_it_was_sent_with_and_not_with_those_of_now(how):
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      let found = () => { throw new TypeError("Failed to fetch"); };
      approving((body) => { api.routes["GET " + statusPath(body)] = () => found(); throw new TypeError("Failed to fetch"); });
      api.folders = [folder("fld-1", "site-web"), folder("fld-2", "notes")];
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await chooseRow(root, 2, "site-web");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => byClass(root, "ns-cut-status")?.textContent.includes(t("new_session.cut_unknown")), "nobody knows");
      await chooseRow(root, 2, "notes");                 // the folder can still be changed here
      if (__HOW__ === "checked") {
        let free = null;
        found = () => new Promise((resolve) => { free = resolve; });
        click(buttonNamed(root, t("new_session.cut_check_again")));
        await waitFor(() => Boolean(free), "the new read");
        found = () => refuse(404, "not_found");
        await freshChat(root);
        free(refuse(404, "not_found"));
      } else await freshChat(root);
      await soon(() => back(root) || box(root).value);
      const seen = { box: box(root).value, folder: label(root), ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value && label(root).includes("site-web") && !byClass(root, "ns-send").disabled);
      const count = sent().length;
      submit(root);
      await soon(() => sent().length > count);
      console.log(JSON.stringify({ seen, folders: [sent()[0].body.folder_id, sent().at(-1).body.folder_id], posts: sent().length }));
      render(null, root);
      process.exit(0);
    """.replace("__HOW__", json.dumps(how)))
    assert out["seen"]["box"] == "" and out["seen"]["folder"].endswith(": notes")
    assert "Codex · gpt-test · Folder: site-web" in out["seen"]["text"]
    assert out["folders"] == ["fld-1", "fld-1"] and out["posts"] == 2


@needs_node
def test_the_notice_does_not_promise_the_level_which_is_one_choice_for_every_app():
    out = chat_scene(WITH_FOLDERS.replace("codexOptions()", 'codexOptions(["low", "high"])').replace('"gpt-test");', '"gpt-test", "high");', 1) + r"""
      type(root, "Being written now");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      console.log(JSON.stringify({ effort: launches()[0].body.effort, ...back_(root) }));
      render(null, root);
    """)
    assert out["effort"] == "high" and "Codex · gpt-test · Folder: site-web" in out["text"] and "High" not in out["text"]


@needs_node
@pytest.mark.parametrize("arrived", [False, True])
def test_the_notice_of_a_follow_up_nobody_knew_about_goes_when_its_chat_shows_it(arrived):
    out = reopen_scene(APPROVED_FOLLOW + r"""
      await freshChat(root);
      const chat = api.routes["GET " + STATUS_PATH];
      api.routes["GET " + STATUS_PATH] = () => { throw new TypeError("Failed to fetch"); };
      first.free(__OFFLINE__);
      await soon(() => back(root));
      const seen = back_(root).text;
      const turns = [{ by: "person", text: "Fix the page title" }, { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." },
        { by: "person", text: "Now check the links" }, { by: "app", attempt: 2, outcome: "submitted", summary: "Links checked." }];
      api.routes["GET " + STATUS_PATH] = __ARRIVED__ ? () => reply(doneOf(Date.now() - 10000, 5, { turns })) : chat;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat of the follow-up");
      if (__ARRIVED__) await soon(() => !back(root));
      else await pause(150);
      const own = { box: box(root).value, left: Boolean(back(root)) };
      location.hash = "#new";
      await waitFor(() => !byClass(root, "ns-executor-response") && box(root), "the new chat again");
      await pause(100);
      console.log(JSON.stringify({ seen, own, fresh: Boolean(back(root)), unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """.replace("__ARRIVED__", json.dumps(arrived)).replace("__OFFLINE__", OFFLINE), clock=CUT_CLOCK)
    assert out["unknown"] in out["seen"] and "Now check the links" in out["seen"]
    assert out["own"] == {"box": "", "left": not arrived} and out["fresh"] is (not arrived)


@needs_node
@pytest.mark.parametrize("turns", ["read", "not read"])            # «not read»: the page did not know what had been said before
def test_the_same_words_said_before_are_not_taken_for_a_follow_up_nobody_knew_about(turns):
    source = APPROVED_FOLLOW.replace('"Now check the links"', '"Fix the page title"')
    if turns == "not read":
        source = source.replace("      const CHAT = ", """      const full = api.routes["GET " + STATUS_PATH];
      api.routes["GET " + STATUS_PATH] = () => reply(doneOf(Date.now() - 10000, 5));
      const CHAT = """)
    out = reopen_scene(source + r"""
      await freshChat(root);
      const chat = __CHAT__;
      api.routes["GET " + STATUS_PATH] = () => { throw new TypeError("Failed to fetch"); };
      first.free(__OFFLINE__);
      await soon(() => back(root));
      api.routes["GET " + STATUS_PATH] = chat;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat of the follow-up");
      await pause(150);
      console.log(JSON.stringify({ left: Boolean(back(root)) }));
      render(null, root);
      process.exit(0);
    """.replace("__OFFLINE__", OFFLINE).replace("__CHAT__", "full" if turns == "not read" else 'api.routes["GET " + STATUS_PATH]'), clock=CUT_CLOCK)
    assert out == {"left": True}


@needs_node
def test_a_refused_follow_up_with_the_same_words_as_before_waits_while_its_chat_has_other_words_in_the_box():
    out = reopen_scene(FOLLOW.replace('"Now check the links"', '"Fix the page title"') + r"""
      await freshChat(root);
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the chat of the follow-up");
      type(root, "Other words");
      await pause(50);
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const seen = { box: box(root).value, alerts: alerts(root), ...back_(root) };
      location.hash = "#new";
      await waitFor(() => !byClass(root, "ns-executor-response") && box(root), "the new chat again");
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat once more");
      await pause(150);
      console.log(JSON.stringify({ ...seen, again: { box: box(root).value, left: Boolean(back(root)) } }));
      render(null, root);
    """)
    assert out["box"] == "Other words" and out["alerts"] == [] and "Fix the page title" in out["text"] and out["edit"] is True
    assert out["again"] == {"box": "Other words", "left": True}            # the old words of the chat are not this message


@needs_node
@pytest.mark.parametrize("arrived", [True, False])
def test_the_notice_of_answers_nobody_knew_about_goes_when_their_chat_shows_them(arrived):
    out = asked(APPROVING + RETURNED.split("  const hold = ")[0] + r"""
      const plain = globalThis.setTimeout;
      globalThis.setTimeout = (fn, ms, ...args) => plain(fn, ms === 4000 ? 5 : ms, ...args);
      const root = await asks({ mode: "advanced" });
      await pick(root);
      const first = {};
      approving(() => new Promise((resolve) => { first.release = resolve; }));
      sendCards(root);
      await waitFor(() => Boolean(first.release), "the answers sent");
      await freshChat(root);
      api.routes["GET " + STATUS_PATH] = () => { throw new TypeError("Failed to fetch"); };
      first.release(Promise.reject(new TypeError("Failed to fetch")));
      await soon(() => back(root));
      const seen = back_(root).text;
      if (__ARRIVED__) taskView = taskOf("submitted", 2);
      api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", __ARRIVED__ ? [...FIRST, { ...SECOND[2], text: SAVED }, SECOND[3]] : FIRST));
      location.hash = "#new/exec/" + TID;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "its chat");
      if (__ARRIVED__) await soon(() => !back(root));
      else await pause(150);
      console.log(JSON.stringify({ seen, left: Boolean(back(root)), saved: SAVED, unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """.replace("__ARRIVED__", json.dumps(arrived)))
    assert out["unknown"] in out["seen"] and out["saved"] in out["seen"]
    assert out["left"] is (not arrived)


@needs_node
@pytest.mark.parametrize("shows", ["it", "other words", "the same words in another chat"])
def test_the_notice_of_a_launch_nobody_knew_about_goes_when_its_chat_shows_it(shows):
    same = shows == "it"
    out = send_scene(CUT_CLOCK + RETURNED + r"""
      let found = () => { throw new TypeError("Failed to fetch"); };
      let first = null;
      approving((body) => { first = body; api.routes["GET " + statusPath(body)] = () => found(); throw new TypeError("Failed to fetch"); });
      const root = await mount("en");
      await openExecutor(root, "codex_cli", "gpt-test");
      await ready(root, "Fix the page title");
      submit(root);
      await waitFor(() => byClass(root, "ns-cut-status")?.textContent.includes(t("new_session.cut_unknown")), "nobody knows");
      await freshChat(root);
      await soon(() => back(root));
      const seen = back_(root).text;
      found = () => reply(status({ ...first, task: __SHOWS__ === "other words" ? "An earlier text with the same name" : first.task }, "submitted"));
      if (__SHOWS__ === "the same words in another chat") {
        first = { ...first, launch_ref: first.launch_ref.replace(/.$/, (end) => (end === "0" ? "1" : "0")) };
        api.routes["GET " + statusPath(first)] = () => found();
      }
      location.hash = "#new/exec/gui-executor-" + first.launch_ref;
      await waitFor(() => !byClass(root, "ns-welcome") && box(root), "the chat of the message");
      if (__SAME__) await soon(() => !back(root));
      else await pause(150);
      const own = Boolean(back(root));
      location.hash = "#new";
      await waitFor(() => Boolean(byClass(root, "ns-welcome")), "the new chat again");
      await pause(100);
      console.log(JSON.stringify({ seen, own, fresh: Boolean(back(root)) }));
      render(null, root);
      process.exit(0);
    """.replace("__SAME__", json.dumps(same)).replace("__SHOWS__", json.dumps(shows)))
    assert "Fix the page title" in out["seen"]
    assert out["own"] is (not same) and out["fresh"] is (not same)


@needs_node
def test_a_message_that_went_from_the_box_to_the_card_of_another_app_comes_back_too():
    out = switch_scene(RETURNED + SEND_AND_HOLD.replace("await openCard(root);", 'type(root, "Finish the footer"); await pause(60); await openCard(root);')
                       .replace('await put(root, "ns-switch-message", "Finish the footer");', "const taken = message(root);") + r"""
      const chat = location.hash;
      await freshChat(root);
      const clean = box(root).value;
      type(root, "Another thing");
      release(refuse(409, "executor_paused"));
      await soon(() => back(root));
      const told = byClass(root, "ns-cleared-notice")?.textContent || "";
      console.log(JSON.stringify({ taken, clean, chat, box: box(root).value, working: told.includes(t("chat_switch.cleared_running_note")), ...back_(root),
        words: t("chat_questions.not_sent", { app: "Copilot" }) }));
      render(null, root);
    """)
    assert out["taken"] == "Finish the footer" and out["clean"] == ""      # it is being sent: «Fresh chat» does not take it along
    assert out["box"] == "Another thing" and out["words"] in out["text"] and "Finish the footer" in out["text"]
    assert out["link"] == out["chat"] and out["working"] is False


@needs_node
def test_a_message_of_the_card_of_another_app_waits_in_one_place_when_the_person_went_to_another_section():
    # It was written in the box of the chat, which keeps it for the way back.
    out = switch_scene(RETURNED + SEND_AND_HOLD.replace("await openCard(root);", 'type(root, "Finish the footer"); await pause(60); await openCard(root);') + r"""
      const chat = location.hash;
      location.hash = "#new";
      await waitUntil(() => !byClass(root, "ns-executor-response") && Boolean(box(root)), 5000, "another screen");
      release(refuse(409, "executor_paused"));
      await soon(() => back(root));
      const seen = back_(root).text;
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-executor-response")), 5000, "the chat it was written in");
      await pause(150);
      console.log(JSON.stringify({ seen, box: box(root).value, ...back_(root) }));
      render(null, root);
    """)
    assert "Finish the footer" in out["seen"] and "Finish the footer" in out["text"]
    assert out["box"] == "" and out["edit"] is False


@needs_node
@pytest.mark.parametrize("when", ["known", "looking"])
def test_fresh_chat_while_it_is_not_known_whether_another_app_took_the_message_keeps_the_message(when):
    out = switch_scene(CUTS + RETURNED + r"""
      const looks = [];
      approving((body) => {
        api.routes["GET " + newPath(body)] = __WHEN__ === "known" ? cutNow : () => new Promise((resolve, reject) => { looks.push(reject); });
        cutNow();
      });
      const root = await open({ lang: "en", mode: "simple" });
      const chat = location.hash;
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      if (__WHEN__ === "known") await waitUntil(() => cutLine(root)?.textContent.includes(t("new_session.cut_unknown")), 5000, "nobody knows");
      else await waitUntil(() => looks.length > 0, 5000, "the first look");
      await freshChat(root);
      await soon(() => { looks.splice(0).forEach((reject) => reject(new TypeError("Failed to fetch"))); return back(root); });
      const seen = { box: box(root).value, ...back_(root) };
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-executor-response")), 5000, "the chat it was written in");
      await pause(100);
      const own = { box: box(root).value, left: Boolean(back(root)) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, chat, own, box: box(root).value, left: Boolean(back(root)), unknown: t("new_session.cut_unknown") }));
      render(null, root);
    """.replace("__WHEN__", json.dumps(when)))
    assert out["seen"]["box"] == "" and out["unknown"] in out["seen"]["text"] and "Finish the footer" in out["seen"]["text"]
    assert out["seen"]["link"] == out["chat"] and out["own"] == {"box": "", "left": True}
    assert out["box"] == "Finish the footer" and out["left"] is False


@needs_node
def test_answers_to_the_questions_of_an_app_come_back_when_their_send_fails_after_fresh_chat():
    out = asked(RETURNED.split("  const hold = ")[0] + r"""
      const root = await asks({ mode: "advanced" });
      await pick(root);
      const first = hold();
      sendCards(root);
      await waitFor(() => Boolean(first.release), "the answers sent");
      await freshChat(root);
      first.release(refused(409, "executor_busy"));
      await soon(() => back(root));
      const told = byClass(root, "ns-cleared-notice")?.textContent || "";
      const seen = { box: box(root).value, working: told.includes(t("chat_switch.cleared_running_note")), ...back_(root) };
      location.hash = "#new/exec/" + TID;
      await waitFor(() => Boolean(cards(root)), "its chat and its questions");
      await pause(100);
      const own = { box: box(root).value, locked: box(root).disabled, left: Boolean(back(root)) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ seen, own, taken: { box: box(root).value, locked: box(root).disabled, left: Boolean(back(root)), cards: Boolean(cards(root)) },
        saved: SAVED, chat: "#new/exec/" + TID, words: t("chat_questions.not_sent", { app: "Codex" }) }));
      render(null, root);
    """)
    assert out["seen"]["box"] == "" and out["seen"]["working"] is False and out["seen"]["link"] == out["chat"]
    assert out["words"] in out["seen"]["text"] and out["saved"] in out["seen"]["text"]
    assert out["own"] == {"box": "", "locked": True, "left": True}         # the questions are still there to be answered
    assert out["taken"] == {"box": out["saved"], "locked": False, "left": False, "cards": False}


@needs_node
@pytest.mark.parametrize("folder", ["notes", "site-web"])
def test_other_words_in_the_new_chat_stay_whatever_its_folder(folder):
    out = chat_scene(WITH_FOLDERS + r"""
      if (__FOLDER__ !== "site-web") await chooseRow(root, 2, __FOLDER__);
      type(root, "Ten minutes of other words");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      console.log(JSON.stringify({ box: box(root).value, alerts: alerts(root), ...back_(root) }));
      render(null, root);
    """.replace("__FOLDER__", json.dumps(folder)))
    assert out["box"] == "Ten minutes of other words" and out["alerts"] == [] and "Fix the page title" in out["text"] and out["edit"] is True


@needs_node
def test_another_model_in_the_new_chat_keeps_the_text_out_of_its_box():
    out = chat_scene(WITH_FOLDERS.replace("codexOptions()", '[{ executor_id: "codex_cli", available: true, models: ["gpt-test", "gpt-other"], efforts: [] }]') + r"""
      await openExecutor(root, "codex_cli", "gpt-other");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      console.log(JSON.stringify({ box: box(root).value, pill: byId(root, "ns-executor-trigger").getAttribute("title"), ...back_(root) }));
      render(null, root);
    """)
    assert out["box"] == "" and "gpt-other" in out["pill"] and "Codex · gpt-test" in out["text"] and out["edit"] is False


@needs_node
def test_a_message_refused_when_the_new_chat_is_already_a_conversation_waits():
    out = chat_scene(WITH_FOLDERS + r"""
      await ready(root, "Second message");
      const second = hold();
      submit(root);
      await waitFor(() => Boolean(second.free), "the second launch");
      const id = "gui-executor-" + last().launch_ref;
      const working = { executors: [], task: { task_id: id, state: "running", status: "running", attempt: 1, sessions: [], attempts: [], routings: [] },
        request: { objective: "Second message", executor_id: "codex_cli", model: "gpt-test" } };
      api.routes["GET /gui/api/executors/launch/" + id] = () => reply(working);
      second.free(reply({ task_id: id, launch: { outcome: "running" }, status: working }));
      await waitFor(() => location.hash.endsWith(id) || byClass(root, "ns-track"), "the second chat");
      await pause(50);
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      console.log(JSON.stringify({ you: bubble(root), box: box(root)?.value, alerts: alerts(root), ...back_(root) }));
      render(null, root);
    """)
    assert "Second message" in out["you"] and not out["box"] and out["alerts"] == [] and "Fix the page title" in out["text"]


@needs_node
def test_a_message_refused_while_the_new_chat_works_waits_and_taking_it_says_where_the_other_one_goes_on():
    out = chat_scene(WITH_FOLDERS + r"""
      await ready(root, "Second message");
      const second = hold();
      submit(root);
      await waitFor(() => Boolean(second.free), "the second launch");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const during = { you: bubble(root), box: box(root).value, alerts: alerts(root), ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      const line = byClass(root, "ns-cleared-notice");
      console.log(JSON.stringify({ during, box: box(root).value, left: Boolean(back(root)), line: line?.textContent.trim() || "",
        link: line ? allElements(line).find((node) => node.localName === "a")?.getAttribute("href") : "", second: last().launch_ref,
        words: [t("chat_switch.cleared_running_note"), t("chat_switch.cleared_open_old")].join(" ") }));
      render(null, root);
    """)
    assert "Second message" in out["during"]["you"] and out["during"]["box"] == "" and out["during"]["alerts"] == []
    assert "Fix the page title" in out["during"]["text"] and out["during"]["edit"] is False
    assert out["box"] == "Fix the page title\nand the footer" and out["left"] is False
    assert out["line"] == out["words"]                                     # not «the same app and folder»: they are those of the message
    assert out["link"] == "#new/exec/gui-executor-" + out["second"]


@needs_node
@pytest.mark.parametrize("second", ["open", "unknown"])
def test_a_refused_follow_up_waits_while_the_next_one_of_its_chat_is_sent(second):
    out = reopen_scene(APPROVED_FOLLOW + r"""
      await freshChat(root);
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the chat of the follow-up");
      await ready(root, "Second message");
      submit(root);
      await waitFor(() => gates.length === 2, "the second follow-up");
      const chat = api.routes["GET " + STATUS_PATH];
      const again = () => buttonNamed(root, t("new_session.cut_check_again"));
      if (__SECOND__ === "unknown") {
        api.routes["GET " + STATUS_PATH] = () => { throw new TypeError("Failed to fetch"); };
        gates[1](__OFFLINE__);
        await waitFor(() => again() && !again().disabled, "nobody knows");
      }
      gates[0](refuse(409, "executor_busy"));
      await soon(() => back(root));
      const during = { box: box(root).value, ...back_(root) };
      if (__SECOND__ === "unknown") { api.routes["GET " + STATUS_PATH] = chat; click(again()); }
      else gates[1](refuse(409, "executor_busy"));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ during, box: box(root).value, text: back_(root).text }));
      render(null, root);
      process.exit(0);
    """.replace("__SECOND__", json.dumps(second)).replace("__OFFLINE__", OFFLINE), clock=CUT_CLOCK)
    assert out["during"]["box"] == "" and "Now check the links" in out["during"]["text"]
    assert out["during"]["edit"] is True                                   # the box is not free yet
    assert out["box"] == "Second message" and "Now check the links" in out["text"]


@needs_node
def test_a_refused_follow_up_never_takes_the_place_of_other_words_of_its_chat_nor_goes_behind_a_card():
    out = switch_scene(RETURNED + r"""
      const root = await open({ lang: "en", mode: "simple" });
      const chat = location.hash;
      await ready(root, "Now check the links");
      const first = hold();
      submit(root);
      await waitUntil(() => Boolean(first.free), 5000, "the follow-up");
      await freshChat(root);
      location.hash = chat;
      await waitUntil(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, 5000, "its chat");
      await openCard(root);
      await put(root, "ns-switch-message", "For the other app");
      first.free(refuse(409, "executor_busy"));
      await soon(() => back(root));
      const over = { message: message(root), ...back_(root) };
      await escape(root);
      const closed = { box: box(root).value, edit: back_(root).edit };
      type(root, "");
      await soon(() => back_(root).edit === false);
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ card: over, closed, box: box(root).value, left: Boolean(back(root)) }));
      render(null, root);
    """)
    assert out["card"]["message"] == "For the other app" and "Now check the links" in out["card"]["text"] and out["card"]["edit"] is True
    assert out["closed"] == {"box": "For the other app", "edit": True}
    assert out["box"] == "Now check the links" and out["left"] is False


@needs_node
@pytest.mark.parametrize("button", ["new_session.edit_message", "thread.office.discard"])
def test_the_focus_goes_to_the_box_when_the_notice_goes(button):
    out = reopen_scene(FOCUS + APPROVED_FOLLOW + r"""
      shownRoot = root;
      await freshChat(root);
      const chat = api.routes["GET " + STATUS_PATH];
      api.routes["GET " + STATUS_PATH] = () => { throw new TypeError("Failed to fetch"); };
      first.free(__OFFLINE__);
      await soon(() => back(root));
      api.routes["GET " + STATUS_PATH] = chat;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the chat of the follow-up");
      await pause(100);
      const node = buttonNamed(back(root), t(__BUTTON__));
      node.focus();
      const before = at().tag;
      click(node);
      await soon(() => !back(root) && at().id);
      console.log(JSON.stringify({ before, after: at().id }));
      render(null, root);
      process.exit(0);
    """.replace("__BUTTON__", json.dumps(button)).replace("__OFFLINE__", OFFLINE), clock=CUT_CLOCK)
    assert out == {"before": "button", "after": "ns-composer-input"}


# -------- P1: a notice says only what is still true --------

@needs_node
@pytest.mark.parametrize("opened", ["after", "before"])
def test_the_notice_of_a_refused_launch_stays_when_its_own_cancelled_chat_is_opened(opened):
    """The server leaves the refused task cancelled, with the text in it: that is no sign that the app got the message."""
    out = chat_scene(WITH_FOLDERS + r"""
      const id = "gui-executor-" + launches()[0].body.launch_ref;
      let state = "open";
      api.routes["GET /gui/api/executors/launch/" + id] = () => reply({ executors: [], latest_result: null,
        task: { task_id: id, state, status: state, attempt: 0, sessions: [], attempts: [], routings: [] },
        turns: [{ by: "person", text: "Fix the page title\nand the footer" }],
        request: { title: "Fix the page title", objective: "Fix the page title\nand the footer", executor_id: null, model: null, effort: null, folder_id: "fld-1", executor_label: null } });
      type(root, "Being written now");
      const openIt = async () => { location.hash = "#new/exec/" + id; await waitFor(() => Boolean(byClass(root, "ns-track")) && !byClass(root, "ns-welcome"), "its chat"); await pause(150); };
      if (__OPENED__ === "before") await openIt();
      state = "cancelled";
      first.free(refuse(409, "limit_reached"));
      await soon(() => back(root));
      if (__OPENED__ === "before") { await advance(9000); await pause(150); }
      else await openIt();
      const own = back_(root).text;
      location.hash = "#new";
      await waitFor(() => Boolean(byClass(root, "ns-welcome")), "the new chat again");
      await pause(150);
      console.log(JSON.stringify({ own, fresh: back_(root).text, words: t("chat_questions.not_sent", { app: "Codex" }) }));
      render(null, root);
      process.exit(0);
    """.replace("__OPENED__", json.dumps(opened)))
    for shown in (out["own"], out["fresh"]):
        assert out["words"] in shown and "Fix the page title\nand the footer" in shown


@needs_node
@pytest.mark.parametrize("arrived", [True, False])
def test_the_notice_of_a_switch_nobody_knew_about_goes_when_the_new_chat_shows_it(arrived):
    out = switch_scene(CUTS + RETURNED + r"""
      let sentTo = null;
      approving((body) => { sentTo = body; api.routes["GET " + newPath(body)] = cutNow; cutNow(); });
      const root = await open({ lang: "en", mode: "simple" });
      const chat = location.hash;
      await openCard(root);
      await put(root, "ns-switch-message", "Finish the footer");
      click(sendCard(root));
      await waitUntil(() => cutLine(root)?.textContent.includes(t("new_session.cut_unknown")), 5000, "nobody knows");
      await freshChat(root);
      await soon(() => back(root));
      const seen = back_(root).text, newId = "gui-executor-" + sentTo.launch_ref;
      api.routes["GET " + newPath(sentTo)] = () => taskOf(__ARRIVED__ ? sentTo : { ...sentTo, task: "Other words" }, "running");
      location.hash = "#new/exec/" + newId;
      await waitUntil(() => location.hash.endsWith(newId) && Boolean(byClass(root, "ns-track")), 5000, "the chat of the other app");
      if (__ARRIVED__) await soon(() => !back(root));
      else await pause(150);
      const own = Boolean(back(root));
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-executor-response")), 5000, "the old chat");
      await pause(150);
      console.log(JSON.stringify({ seen, own, old: Boolean(back(root)), added: sentTo.task !== "Finish the footer", unknown: t("new_session.cut_unknown") }));
      render(null, root);
      process.exit(0);
    """.replace("__ARRIVED__", json.dumps(arrived)))
    assert out["unknown"] in out["seen"] and "Finish the footer" in out["seen"]
    assert out["added"] is True                                            # what is sent carries the summary behind the words
    assert out["own"] is (not arrived) and out["old"] is (not arrived)


@needs_node
def test_answers_refused_once_and_sent_again_with_the_cards_leave_no_notice():
    out = asked(RETURNED.split("  const hold = ")[0] + r"""
      const root = await asks({ mode: "advanced" });
      await pick(root);
      const first = hold();
      sendCards(root);
      await waitFor(() => Boolean(first.release), "the answers sent");
      await freshChat(root);
      first.release(refused(409, "executor_busy"));
      await soon(() => back(root));
      const seen = Boolean(back(root));
      location.hash = "#new/exec/" + TID;
      await waitFor(() => Boolean(cards(root)), "its chat and its questions");
      await pause(100);
      const before = Boolean(back(root));
      await pick(root);
      api.routes["POST /gui/api/executors/launch"] = () => { const sent = [...FIRST, { ...SECOND[2], text: SAVED }, SECOND[3]]; taskView = taskOf("submitted", 2);
        api.routes["GET " + STATUS_PATH] = () => reply(statusOf("submitted", sent));
        return reply({ task_id: TID, launch: { outcome: "submitted" }, status: statusOf("submitted", sent) }); };
      sendCards(root);
      await waitFor(() => words(root).includes("Added a test."), "the next answer");
      await soon(() => !back(root));
      console.log(JSON.stringify({ seen, before, after: Boolean(back(root)), box: box(root).value }));
      render(null, root);
      process.exit(0);
    """)
    assert out == {"seen": True, "before": True, "after": False, "box": ""}


LATE_TURNS = r"""
      const turns = [{ by: "person", text: "Fix the page title" }, { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." },
        { by: "person", text: "Now check the links" }, { by: "app", attempt: 2, outcome: "submitted", summary: "Links checked." }];
      const arrived = () => reply(doneOf(Date.now() - 10000, 5, { turns }));
"""


@needs_node
def test_a_follow_up_that_arrived_after_all_is_not_put_in_the_box_again():
    out = reopen_scene(APPROVED_FOLLOW + LATE_TURNS + r"""
      await freshChat(root);
      type(root, "Being written now");
      first.free(__OFFLINE__);                                           // two reads say that it is not there; the server takes it later
      await soon(() => back(root));
      const seen = back_(root).text;
      api.routes["GET " + STATUS_PATH] = arrived;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat");
      await pause(250);
      console.log(JSON.stringify({ seen, box: box(root).value, alerts: alerts(root), left: Boolean(back(root)) }));
      render(null, root);
      process.exit(0);
    """.replace("__OFFLINE__", OFFLINE), clock=CUT_CLOCK)
    assert "Now check the links" in out["seen"]
    assert out["box"] == "" and out["alerts"] == [] and out["left"] is False


@needs_node
def test_a_last_look_that_gives_up_says_nothing_where_the_message_is_already_on_the_screen():
    out = reopen_scene(APPROVED_FOLLOW + LATE_TURNS + r"""
      await freshChat(root);
      const held = [];
      api.routes["GET " + STATUS_PATH] = () => new Promise((resolve, reject) => { held.push(reject); });
      first.free(__OFFLINE__);
      await waitFor(() => held.length > 0, "the look of the screen that was left");
      api.routes["GET " + STATUS_PATH] = arrived;
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat");
      await pause(150);
      held.splice(0).forEach((reject) => reject(new TypeError("Failed to fetch")));
      await pause(1500);
      console.log(JSON.stringify({ shown: root.textContent.includes("Now check the links"), notice: back_(root).text, box: box(root).value }));
      render(null, root);
      process.exit(0);
    """.replace("__OFFLINE__", OFFLINE), clock=CUT_CLOCK)
    assert out["shown"] is True and out["notice"] == "" and out["box"] == ""


@needs_node
def test_a_message_that_comes_back_does_not_close_the_questions_that_are_being_answered():
    out = asked(RETURNED.split("  const hold = ")[0] + r"""
      const root = await asks({ mode: "advanced" });
      click(named(root, "chat_questions.write"));
      await waitFor(() => !cards(root), "the cards closed");
      const first = hold();
      sendFollow(root, "Plain and short");
      await waitFor(() => Boolean(first.release), "the message sent");
      await freshChat(root);
      location.hash = "#new/exec/" + TID;
      await waitFor(() => Boolean(cards(root)), "its chat and its questions");
      await pause(100);
      await pick(root, 1);
      first.release(refused(409, "executor_busy"));
      await soon(() => back(root));
      const after = { cards: Boolean(cards(root)), box: box(root).value, picked: picked(root), alerts: alerts(root), ...back_(root) };
      if (back(root)) click(buttonNamed(back(root), t("new_session.edit_message")));
      await soon(() => box(root).value);
      console.log(JSON.stringify({ after, taken: { box: box(root).value, left: Boolean(back(root)) } }));
      render(null, root);
      process.exit(0);
    """)
    after = out["after"]
    assert after["cards"] is True and after["picked"] == 1 and after["box"] == "" and after["alerts"] == []
    assert "Plain and short" in after["text"] and after["edit"] is False
    assert out["taken"] == {"box": "Plain and short", "left": False}       # the person asked for it


@needs_node
@pytest.mark.parametrize("how", ["refused", "cut"])
def test_a_message_with_a_space_at_the_end_waits_in_one_place(how):
    out = switch_scene(CUTS + RETURNED + r"""
      onContext(() => reply(contextOf({ state: "paused", previous_chat_max: 24000 })), "codex_cli", "gpt-test");
      let release = null;
      if (__HOW__ === "cut") approving((body) => { api.routes["GET " + newPath(body)] = cutNow; cutNow(); });
      else api.routes["POST /gui/api/executors/launch"] = (body) => { api.routes["GET " + newPath(body)] = () => refuse(404, "not_found"); return new Promise((resolve) => { release = resolve; }); };
      const root = await stoppedChat();
      const chat = location.hash;
      await sendNext(root, "Now go on \n");
      if (__HOW__ === "cut") {
        await waitUntil(() => cutLine(root)?.textContent.includes(t("new_session.cut_unknown")), 5000, "nobody knows");
        await pause(50);
        await freshChat(root);
      } else {
        await waitUntil(() => Boolean(release), 5000, "the POST");
        location.hash = "#new";
        await waitUntil(() => Boolean(byClass(root, "ns-welcome")) && Boolean(box(root)), 5000, "another screen");
        release(refuse(409, "executor_busy"));
      }
      await soon(() => back(root));
      const fresh = { box: box(root).value, text: back_(root).text };
      location.hash = chat;
      await waitUntil(() => location.hash === chat && Boolean(byClass(root, "ns-track")) && Boolean(box(root)), 5000, "its chat");
      await pause(150);
      console.log(JSON.stringify({ fresh, own: { box: box(root).value, left: Boolean(back(root)), edit: back_(root).edit } }));
      render(null, root);
      process.exit(0);
    """.replace("__HOW__", json.dumps(how)), before=STOPPED)
    assert out["fresh"]["box"] == "" and "Now go on" in out["fresh"]["text"]
    assert out["own"] == {"box": "", "left": True, "edit": False}


@needs_node
@pytest.mark.parametrize("taken", [True, False])
def test_a_long_message_of_the_card_opened_twice_does_not_go_along_while_it_is_sent(taken):
    """Over the 500 characters of a follow-up, the card keeps its text when it is closed."""
    out = switch_scene(RETURNED + r"""
      const long = "Write the whole help page for the shop. ".repeat(15).trim();
      let release = null, body = null;
      api.routes["POST /gui/api/executors/launch"] = (sent) => { body = sent; api.routes["GET /gui/api/executors/launch/gui-executor-" + sent.launch_ref] = () => reply({ task: { state: "open" } });
        return new Promise((resolve) => { release = resolve; }); };
      const root = await open({ lang: "en", mode: "simple" });
      await openCard(root);
      await put(root, "ns-switch-message", long);
      await escape(root); await openCard(root);
      const kept = message(root) === long;
      await waitUntil(() => !sendCard(root).disabled, 5000, "the card can send");
      click(sendCard(root));
      await waitUntil(() => Boolean(release), 5000, "the POST");
      await freshChat(root);
      const clean = box(root).value;
      release(__TAKEN__ ? reply({ task_id: "gui-executor-" + body.launch_ref, status: { task: { state: "submitted" } } }) : refuse(409, "executor_paused"));
      if (__TAKEN__) await pause(200); else await soon(() => back(root));
      console.log(JSON.stringify({ kept, clean, box: box(root).value, notice: back_(root).text.includes(long) }));
      render(null, root);
      process.exit(0);
    """.replace("__TAKEN__", json.dumps(taken)))
    assert out == {"kept": True, "clean": "", "box": "", "notice": not taken}


@needs_node
def test_the_button_of_the_notice_is_off_while_its_chat_works_and_the_box_has_other_words():
    out = reopen_scene(FOLLOW + r"""
      await freshChat(root);
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")) && !box(root).disabled, "the chat");
      type(root, "Other words");
      await pause(50);
      first.free(refuse(409, "follow_up_busy"));
      await soon(() => back(root));
      location.hash = "#new";
      await waitFor(() => !byClass(root, "ns-executor-response") && box(root), "another screen");
      const busy = doneOf(Date.now() - 10000, 5, { turns: [{ by: "person", text: "Fix the page title" },
        { by: "app", attempt: 1, outcome: "submitted", summary: "Checked 28 pages." }, { by: "person", text: "From the other window" }] });
      busy.task.state = busy.task.status = "running";
      api.routes["GET " + STATUS_PATH] = () => reply(busy);
      location.hash = CHAT;
      await waitFor(() => Boolean(byClass(root, "ns-executor-response")), "the chat at work");
      await pause(150);
      console.log(JSON.stringify({ box: box(root).value, off: box(root).disabled, why: t("new_session.blocker_unsent_text"), ...back_(root) }));
      render(null, root);
      process.exit(0);
    """)
    assert out["box"] == "Other words" and out["off"] is True
    assert out["edit"] is True and out["why"] in out["text"]

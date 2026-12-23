# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T57: the reads behind the chat's confirmation do not overwrite each other, and its reason always names a folder.

Two reads of the same facts (a double click on «Read again», or the page's own read next to it) may answer in any order:
only the newest one is shown, so an older answer changes nothing, not even when it failed. A folder that could not be read
has no name, so the reason to confirm says that instead of ending in an empty name; it still asks. The last tests cover the
person's click (SEC-T09) inside the chat: the 409 is answered with one challenge and the same body once more, and a click
that fails keeps the review that waited to be confirmed. The network and the clock are fakes; no real app runs."""
from __future__ import annotations

import json
import re
import shutil

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui5_t49 import run_model, scene, texts
from tests.test_gui5_t56 import CONFIRM


NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
UNREAD = {"en": "The task can edit files in its folder, which could not be read.",
          "es": "La tarea puede editar archivos en su carpeta, que no se pudo leer."}


# --- the reason ------------------------------------------------------------------------------------------------------

@needs_node
def test_the_edit_reason_names_the_folder_or_says_it_could_not_be_read_and_always_asks():
    out = run_model(r"""
      const m = await import(__MODEL__);
      const { setLanguage } = await import(__I18N__);
      const cases = {
        named: { id: "f1", name: "site", path: "D:\\Projects\\site", permission: "write", available: true },
        pathOnly: { id: "f1", name: "", path: "D:\\Projects\\site", permission: "write", available: true },
        unread: { id: "f1", name: "", path: "", permission: "write", available: true, unknown: true },
        blank: { id: "f1", name: "  ", permission: "write", available: true },
      };
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = Object.fromEntries(Object.entries(cases).map(([name, folder]) => {
          const reasons = m.launchConfirmReasons({ folder });
          return [name, { reasons, lines: m.launchConfirmLines(reasons, { folder }), asks: m.needsLaunchConfirm({ folder }) }];
        }));
        result[lang].none = m.launchConfirmLines(["folder_write"], {});
      }
      console.log(JSON.stringify(result));
    """)
    sentence = {"en": "The task can edit files in {}.", "es": "La tarea puede editar archivos en {}."}
    for lang in ("en", "es"):
        found = out[lang]
        assert found["named"]["lines"] == [sentence[lang].format("site")]                    # with a name, today's text
        assert found["pathOnly"]["lines"] == [sentence[lang].format("D:\\Projects\\site")]
        assert found["unread"]["lines"] == [UNREAD[lang]] and found["blank"]["lines"] == [UNREAD[lang]]
        assert found["none"] == [UNREAD[lang]]
        for name in ("named", "pathOnly", "unread", "blank"):                                # nothing asks less than before
            assert found[name]["reasons"] == ["folder_write"] and found[name]["asks"] is True, name


def test_the_new_text_sits_next_to_the_reason_it_replaces_in_both_languages():
    for lang in ("en", "es"):
        found = texts(lang)
        keys = list(found)
        assert found["new_session.confirm_reason_write_unread"] == UNREAD[lang]
        assert keys.index("new_session.confirm_reason_write_unread") == keys.index("new_session.confirm_reason_write") + 1
    for name in ("new-session.js", "new-session-model.js"):
        source = (JS / name).read_text(encoding="utf-8")
        assert "innerHTML" not in source and " style=" not in source, name


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_follow_ups_card_says_the_folder_could_not_be_read_and_still_waits_for_the_person(lang):
    words = {"en": {"yes": "Yes, I accept it", "text": "fix the title", "approve": "Approve and launch"},
             "es": {"yes": "Sí, lo acepto", "text": "arregla el título", "approve": "Aprobar y lanzar"}}[lang]
    out = scene(CONFIRM + r"""
      chainApps();
      workFolder = "f1";
      api.routes["GET /gui/api/project-folders"] = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      const W = __WORDS__;
      const root = await open({ lang: __LANG__, mode: "simple" });
      await waitGhost(root, W.yes);
      await say(root, W.text);
      await waitUntil(() => Boolean(byClass(root, "ns-confirm-reasons")), 5000, "the reasons of the follow-up");
      await pause(60);
      console.log(JSON.stringify({ reasons: allElements(byClass(root, "ns-confirm-reasons")).filter((node) => node.localName === "li")
        .map((node) => node.textContent), approve: Boolean(buttonNamed(root, W.approve)), launches: launches().length }));
      render(null, root);
    """.replace("__WORDS__", json.dumps(words, ensure_ascii=False)).replace("__LANG__", json.dumps(lang)))
    assert out["reasons"] == [UNREAD[lang]]
    assert out["approve"] is True and out["launches"] == 0


# --- reads that overlap ----------------------------------------------------------------------------------------------

READS = CONFIRM + r"""
  // GUI5-T57: the first read of the folder fails; from then on each read waits in `reads` until the test answers it, in any order.
  chainApps();
  workFolder = "f1";
  const boom = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
  const site = (permission) => reply({ folders: [folder("f1", "site", { permission })] });
  const reads = [];
  let first = true;
  api.routes["GET /gui/api/project-folders"] = () => {
    if (first) { first = false; return boom(); }
    return new Promise((resolve) => reads.push(resolve));
  };
  const folderRow = (root) => (facts(root) || []).filter((row) => row[0] === "Carpeta y permiso").map((row) => row[1]);
  const seen = (root) => ({ folder: folderRow(root), disabled: confirmButton(root).disabled, statuses: statusesIn(block(root)) });
  const held = async () => {                              // the line to confirm, held by a folder that could not be read
    const root = await open({ lang: "es", mode: "simple" });
    await waitGhost(root, "Sí, lo acepto");
    await say(root, "que lo revise Copilot");
    await waitUntil(() => Boolean(rereadButton(root)), 5000, "the line, held");
    return root;
  };
  const waitReads = (count) => waitUntil(() => reads.length === count, 5000, count + " reads on their way");
  const answerRead = async (read, response) => { read(response); await pause(80); };
  // The page reads the same facts again by itself (here, because its token changed).
  const pageReads = (root) => render(html`<${NewSession} token="another" mock=${false} />`, root);
  const tryToConfirm = async (root) => {
    click(confirmButton(root));
    type(root, "sí");                                     // the box is closed while the folder is read: nothing waits for it here
    await pause(60);
    enter(root);
    type(root, "");
    await pause(60);
    enter(root);
    await pause(80);
    return askPosts().length;
  };
"""
READING = "Leyendo la carpeta y la cuota…"


@needs_node
@pytest.mark.parametrize("old", ["boom()", 'site("read")'], ids=["failed", "older-permission"])
@pytest.mark.parametrize("order", ["newest-first", "oldest-first"])
def test_of_two_read_again_clicks_only_the_newest_answer_is_shown(old, order):
    out = scene(READS + r"""
      const root = await held();
      const button = rereadButton(root);
      click(button);
      click(button);
      await waitReads(2);
      const [older, newer] = reads;
      let between;
      if (__ORDER__ === "newest-first") {
        await answerRead(newer, site("write"));
        between = seen(root);
        await answerRead(older, __OLD__);
      } else {
        await answerRead(older, __OLD__);
        between = { ...seen(root), posts: await tryToConfirm(root) };
        await answerRead(newer, site("write"));
      }
      console.log(JSON.stringify({ between, after: seen(root), reread: Boolean(rereadButton(root)), reads: reads.length,
        writes: writesOf().length }));
      render(null, root);
    """.replace("__ORDER__", json.dumps(order)).replace("__OLD__", old))
    newest = {"folder": ["site (Puede editar)"], "disabled": False, "statuses": []}
    if order == "newest-first":
        assert out["between"] == newest
    else:                                                        # the older answer is no answer: the folder is still being read
        assert out["between"] == {"folder": [], "disabled": True, "statuses": [READING], "posts": 0}
    assert out["after"] == newest and out["reread"] is False
    assert out["reads"] == 2 and out["writes"] == 0


@needs_node
def test_a_newest_read_that_failed_keeps_the_chain_blocked_when_an_older_answer_comes_late():
    out = scene(READS + r"""
      const root = await held();
      const before = { ...seen(root), posts: await tryToConfirm(root) };
      const button = rereadButton(root);
      click(button);
      click(button);
      await waitReads(2);
      await answerRead(reads[1], boom());
      await answerRead(reads[0], site("write"));
      const after = { ...seen(root), posts: await tryToConfirm(root) };
      click(rereadButton(root));
      await waitReads(3);
      await answerRead(reads[2], site("read"));
      const read = seen(root);
      click(confirmButton(root));
      await waitUntil(() => askPosts().length > 0, 5000, "the review");
      await pause(80);
      console.log(JSON.stringify({ before, after, read, posts: askPosts().map((call) => call.body) }));
      render(null, root);
    """)
    for held in (out["before"], out["after"]):
        assert held["folder"] == ["No disponible"] and held["disabled"] is True and held["posts"] == 0
        assert len(held["statuses"]) == 1 and held["statuses"][0] != READING
    assert out["read"] == {"folder": ["site (Solo lectura)"], "disabled": False, "statuses": []}
    assert out["posts"] == [{"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 0}]


@needs_node
@pytest.mark.parametrize("newest", ["page", "button"])
def test_the_pages_own_read_and_read_again_do_not_overwrite_each_other(newest):
    out = scene(READS + r"""
      const root = await held();
      if (__NEWEST__ === "page") { click(rereadButton(root)); await waitReads(1); pageReads(root); }
      else { pageReads(root); await waitReads(1); click(rereadButton(root)); }
      await waitReads(2);
      await answerRead(reads[1], site("write"));
      const shown = seen(root);
      await answerRead(reads[0], boom());
      console.log(JSON.stringify({ shown, after: seen(root), reads: reads.length }));
      render(null, root);
    """.replace("__NEWEST__", json.dumps(newest)))
    assert out["shown"] == {"folder": ["site (Puede editar)"], "disabled": False, "statuses": []}
    assert out["after"] == out["shown"] and out["reads"] == 2


# --- the person's click, in the chat (SEC-T09) -----------------------------------------------------------------------

CLICKS = CONFIRM + r"""
  // SEC-T09: a launch without its approval is answered 409 with the challenge to begin; with it, as before.
  const asksClick = (id) => reply({ detail: { code: "invalid_state", message: "Confirm this launch in the chat", details: {
    reason: "user_click_required", cause: "executor_launch_click", approval_id: id, sha256: "same" } } }, 409);
  const needClick = (path, id) => {
    const launch = api.routes["POST " + path];
    api.routes["POST " + path] = (body) => (body.approval_id === id ? launch(body) : asksClick(id));
  };
  const clicksSent = () => calls.filter((call) => /^\/gui\/api\/approvals\//.test(call.path))
    .map((call) => [call.path.split("/").slice(-2).join("/"), call.body]);
  const REVIEW = STATUS_PATH + "/review";
  const CHALLENGE = "POST /gui/api/approvals/apr-review-1/challenge";
  const DECISION = "POST /gui/api/approvals/apr-review-1/decision";
  const asked = async (text) => {
    const root = await open({ lang: "es", mode: "simple" });
    await waitGhost(root, "Sí, lo acepto");
    await say(root, text);
    return root;
  };
"""
REVIEW_BODY = {"confirmed": True, "executor_id": "copilot_cli", "model": "gpt-6-luna", "analyze": True, "rounds": 2}
APPROVED = [["apr-review-1/challenge", {}], ["apr-review-1/decision", {"code": "one-use-code", "decision": "approve"}]]


@needs_node
def test_a_review_asked_to_confirm_the_click_sends_one_challenge_and_the_same_body_once_more():
    out = scene(CLICKS + r"""
      chainApps();
      needClick(REVIEW, "apr-review-1");
      const root = await asked("que lo revise Copilot hasta 2 vueltas");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      const button = confirmButton(root);
      click(button);
      click(button);
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      await pause(120);
      console.log(JSON.stringify({ posts: askPosts().map((call) => call.body), clicks: clicksSent(), writes: writesOf().length,
        plan: Boolean(plan(root)), error: byClass(root, "ns-review-error")?.textContent ?? null }));
      render(null, root);
    """)
    assert out["posts"] == [REVIEW_BODY, {**REVIEW_BODY, "approval_id": "apr-review-1"}]
    assert out["clicks"] == APPROVED and out["writes"] == 4
    assert out["plan"] is False and out["error"] is None


@needs_node
def test_a_follow_up_asked_to_confirm_the_click_sends_one_challenge_and_the_same_body_once_more():
    out = scene(CLICKS + r"""
      chainApps();
      needClick("/gui/api/executors/launch", "apr-follow-1");
      const root = await asked("arregla el título");
      await waitUntil(() => launches().length === 2, 5000, "the follow-up, sent again");
      await pause(120);
      console.log(JSON.stringify({ posts: launches().map((call) => call.body), clicks: clicksSent(), writes: writesOf().length,
        box: box(root)?.value ?? "" }));
      render(null, root);
    """)
    sent, again = out["posts"]
    assert "approval_id" not in sent and "arregla el título" in json.dumps(sent, ensure_ascii=False)
    assert again == {**sent, "approval_id": "apr-follow-1"}
    assert [name for name, _ in out["clicks"]] == ["apr-follow-1/challenge", "apr-follow-1/decision"]
    assert out["writes"] == 4 and out["box"] == ""


FAILED_CLICKS = {
    # what fails: (its fake, the review posts, the clicks sent, the words of the error)
    "expired": ('api.routes[CHALLENGE] = () => refuse(409, "user_click_required", { cause: "invalid_or_expired_code" });',
                1, 1, "tardó demasiado"),
    "no-session": ('api.routes[CHALLENGE] = () => refuse(403, "user_click_required", { cause: "missing_or_invalid_session" });',
                   1, 1, "enlace de inicio"),
    "network": ('api.routes[CHALLENGE] = () => { throw new TypeError("offline"); };', 1, 1, "servidor local"),
    "other-request": ('api.routes[CHALLENGE] = () => reply({ code: "one-use-code", expires_in: 60, sha256: "other" });',
                      1, 1, "cambió antes"),
    "decision": ('api.routes[DECISION] = () => refuse(409, "user_click_required", { cause: "invalid_or_expired_code" });',
                 1, 2, "tardó demasiado"),
    "asked-again": ('api.routes["POST " + REVIEW] = () => asksClick("apr-review-1");', 2, 2, "ya no está disponible"),
}


@needs_node
@pytest.mark.parametrize("case", list(FAILED_CLICKS))
def test_a_click_that_fails_keeps_the_review_that_waits_and_a_new_confirmation_sends_it(case):
    fake, posts, clicks, words = FAILED_CLICKS[case]
    out = scene(CLICKS + r"""
      chainApps();
      needClick(REVIEW, "apr-review-1");
      const good = { ...api.routes };
      const root = await asked("que lo revise Copilot hasta 2 vueltas");
      await waitUntil(() => Boolean(confirmButton(root)) && !confirmButton(root).disabled, 5000, "the line to confirm");
      const before = facts(root);
      __FAKE__
      click(confirmButton(root));
      await waitUntil(() => Boolean(byClass(root, "ns-review-error")), 5000, "the error");
      await pause(150);
      const failed = { posts: askPosts().length, clicks: clicksSent().length, plan: plan(root)?.textContent ?? "",
        same: JSON.stringify(facts(root)) === JSON.stringify(before), disabled: confirmButton(root)?.disabled ?? null,
        error: byClass(root, "ns-review-error").textContent, line: Boolean(line(root)) };
      for (const name of [CHALLENGE, DECISION]) delete api.routes[name];
      Object.assign(api.routes, good);
      const from = calls.length;
      click(confirmButton(root));
      await waitUntil(() => Boolean(line(root)), 5000, "the review line");
      await pause(120);
      console.log(JSON.stringify({ failed, again: calls.slice(from).filter((call) => call.method === "POST" && call.path === REVIEW)
        .map((call) => call.body), plan: Boolean(plan(root)), error: byClass(root, "ns-review-error")?.textContent ?? null }));
      render(null, root);
    """.replace("__FAKE__", fake))
    failed = out["failed"]
    assert failed["posts"] == posts and failed["clicks"] == clicks               # never a third try by itself
    assert "hasta 2 vueltas" in failed["plan"] and failed["same"] is True and failed["disabled"] is False
    assert failed["error"].strip() and words in failed["error"] and failed["line"] is False
    assert not re.search(r"user_click_required|apr-review|_code|sha256", failed["error"])
    assert out["again"] == [REVIEW_BODY, {**REVIEW_BODY, "approval_id": "apr-review-1"}]
    assert out["plan"] is False and out["error"] is None

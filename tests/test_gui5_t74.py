# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T74: a notice says the real cause, and the notices of a chat have no huge gap around them.

«Apply the changes now» launches nothing when the app could change no file: the folder is read-only now, or the work started
read-only, which stays so when the folder opens later. «Tasks» and a project say that another app is reviewing the work,
with a link to its chat, instead of «not now» or «it changed». And what the person writes as soon as the emptied chat is on
the screen stays in the box. The apps are fakes: no real CLI is started and no quota is spent."""
from __future__ import annotations

import base64
import json
import re

import pytest

import tests.test_gui5_t68 as t68
from edge_gate import needs_edge
from test_gui_executor_launch import allow_write, register_folder
from test_gui_project import env, make_project, submit  # noqa: F401  (the fixtures are used by name)
from test_orq_t71b import world  # noqa: F401
from test_orq_t72a import wait_chain
from test_orq_t73a_backend import agy  # noqa: F401
from tests.test_chat_switch_flow import Page, edge, person  # noqa: F401
from tests.test_gui5_t49 import run_model, texts
from tests.test_gui5_t68 import STATIC_DIR, live, live_chat, needs_node, slow_chat  # noqa: F401
from tests.test_gui5_t71 import chain_at
from tests.test_gui5_t72 import AUTHOR, ROUND, SEE, say_, stop_in_round, when_released
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_gui_tasks import run_node, url

EXTENSIONS = STATIC_DIR / "extensions"
JS = STATIC_DIR / "js"
IN_REVIEW = {"en": "another app is reviewing this work", "es": "otra app está revisando este trabajo"}
OPEN_CHAT = {"en": "Open its chat", "es": "Abrir su chat"}
MIN_GAP, MAX_GAP = 8, 24                   # pixels between a notice of the chat and what is above and below it


def words(name: str, lang: str) -> dict:
    """The own texts of an extension, in one language."""
    return run_node(f"""
      const dict = (await import({url(EXTENSIONS / name / "i18n.js")})).default;
      console.log(JSON.stringify(dict[{json.dumps(lang)}]));
    """)


def folder_chat(world, monkeypatch, tmp_path, started: str) -> str:  # noqa: F811
    """The next author's chat is launched in a project folder with that permission. Returns the folder."""
    folder_id = register_folder(world, tmp_path / "workspace")
    if started == "write":
        allow_write(world, folder_id)
    real = t68.launch_body
    monkeypatch.setattr(t68, "launch_body", lambda app, **values: real(app, folder_id=folder_id, **values))
    return folder_id


# --------------------------------------------------------------------------- 1 to 4: a round that could change no file

PRESS = SEE + r"""
  const newChat = (root) => allElements(byClass(root, "ns-apply") ?? { childNodes: [] }).find((node) => node.localName === "a") ?? null;
  const appChecks = () => calls.filter((call) => call.method === "POST" && call.path.endsWith("/check")).length;
  const refused = (root) => ({ issue: issue(root), card: Boolean(card(root)), posts: launchPosts().length, checks: appChecks(),
    link: newChat(root)?.getAttribute("href") ?? null, value: box(root).value });
"""


@needs_node
def test_1_on_the_real_server_a_folder_now_read_only_starts_nothing_and_the_button_serves_again(agy, live, monkeypatch, tmp_path):  # noqa: F811
    folder_id = folder_chat(agy, monkeypatch, tmp_path, "write")
    server = live()
    script, clear = stop_in_round(agy, monkeypatch, "no_place")
    clear()
    agy.services.project_folders.set_permission(folder_id, "read")
    before = len(script.calls)
    assert agy.services.tasks.get_task(AUTHOR)["file_scope"]
    done = when_released(tmp_path, lambda: allow_write(agy, folder_id))
    out = live_chat(server, PRESS + r"""
      const { existsSync } = await import("node:fs");
      const root = await open({ lang: "es" });
      await waitPage(() => applyButton(root)?.disabled === false, "the button of the round");
      click(applyButton(root));
      click(applyButton(root));
      await waitPage(() => (Boolean(issue(root)) && applyButton(root)?.disabled === false) || launchPosts().length > 0, "the answer");
      const closed = { ...refused(root), state: (await serverStatus()).task.state };
      unlinkSync(__HOLD__);
      await waitPage(() => existsSync(__DONE__), "the permission, back");
      click(applyButton(root));
      await waitPage(() => Boolean(card(root)), "the card of a folder that can be edited");
      const asked = { issue: issue(root), link: newChat(root) };
      click(approveIt(root));
      await waitServer((now) => now.task.state === "submitted" && now.task.attempt === 2, "the changes");
      console.log(JSON.stringify({ closed, asked, posts: launchPosts().map((call) => call.status) }));
      render(null, root);
    """.replace("__DONE__", json.dumps(str(done))), tmp_path)
    wait_chain()
    assert out["closed"] == {"issue": say_("es", "apply_changes_read_only", app="Codex"), "card": False, "posts": 0, "checks": 0,
                             "link": "#new", "value": "", "state": "needs_changes"}
    assert out["asked"] == {"issue": None, "link": None}
    assert len(out["posts"]) == 2 and [task for task, _kwargs in script.calls[before:]] == [AUTHOR]


@needs_node
def test_1b_on_the_real_server_a_work_that_started_read_only_asks_for_a_new_chat(agy, live, monkeypatch, tmp_path):  # noqa: F811
    folder_id = folder_chat(agy, monkeypatch, tmp_path, "read")
    server = live()
    script, clear = stop_in_round(agy, monkeypatch, "no_place")
    clear()
    allow_write(agy, folder_id)
    before = len(script.calls)
    assert agy.services.tasks.get_task(AUTHOR)["file_scope"] == []
    out = live_chat(server, PRESS + r"""
      const root = await open({ lang: "en" });
      await waitPage(() => applyButton(root)?.disabled === false, "the button of the round");
      click(applyButton(root));
      await waitPage(() => Boolean(issue(root)) || Boolean(card(root)) || launchPosts().length > 0, "the answer");
      const seen = { ...refused(root), state: (await serverStatus()).task.state };
      click(newChat(root));                                  // the link opens a new chat; nothing is written or sent
      await waitPage(() => location.hash === "#new", "the new chat");
      console.log(JSON.stringify({ seen, posts: launchPosts().length }));
      render(null, root);
    """, tmp_path)
    assert out["seen"] == {"issue": say_("en", "apply_changes_started_read", app="Codex"), "card": False, "posts": 0, "checks": 0,
                           "link": "#new", "value": "", "state": "needs_changes"}
    assert out["posts"] == 0 and len(script.calls) == before


# What the page reads of the folder and of the work, and what the click does then: "card" (it asks first), "launch" or a sentence.
FACTS = {
    "both_read_only": ('api.folders = [folder("f1", "site", { permission: "read" })]; author.file_scope = [];', "apply_changes_started_read"),
    "write": ('api.folders = [folder("f1", "site", { permission: "write" })]; author.file_scope = ["."];', "card"),
    "write_task_unread": ('api.folders = [folder("f1", "site", { permission: "write" })]; noTask();', "card"),
    "read_task_unread": ('api.folders = [folder("f1", "site", { permission: "read" })]; noTask();', "apply_changes_read_only"),
    "folder_unread": ('noFolders(); author.file_scope = [];', "card"),
    "folder_removed": ('api.folders = []; author.file_scope = [];', "card"),
    "folder_away": ('api.folders = [folder("f1", "site", { permission: "read", available: false })]; author.file_scope = [];', "launch"),
    "no_permission_told": ('api.folders = [folder("f1", "site", { permission: undefined })]; author.file_scope = ["."];', "launch"),
    "no_folder": ('workFolder = null; author.file_scope = [];', "launch"),
}


@needs_node
@pytest.mark.parametrize("name", list(FACTS))
def test_2_to_4_only_a_folder_and_a_work_known_to_be_read_only_stop_the_click(name):
    setup, wanted = FACTS[name]
    out = slow_chat(ROUND + PRESS.removeprefix(SEE) + r"""
      twoApps();
      const broken = () => reply({ detail: { code: "internal", message: "Boom", details: {} } }, 500);
      const noTask = () => { api.routes["GET " + TASK_PATH] = broken; };
      const noFolders = () => { api.routes["GET /gui/api/project-folders"] = broken; };
      workFolder = "f1";
      __SETUP__
      inRound();
      api.routes["POST /gui/api/executors/launch"] = runsAgain;
      const root = await open({ lang: "es" });
      await waitUntil(() => applyButton(root)?.disabled === false, 5000, "the button");
      click(applyButton(root));
      await waitUntil(() => Boolean(card(root)) || Boolean(issue(root)) || launchPosts().length > 0, 5000, "the answer");
      console.log(JSON.stringify(refused(root)));
      render(null, root);
    """.replace("__SETUP__", setup))
    said = say_("es", wanted, app="Codex") if wanted.startswith("apply_") else None
    assert (out["issue"], out["card"], out["posts"]) == (said, wanted == "card", int(wanted == "launch"))
    assert out["link"] == ("#new" if said else None) and out["checks"] == (0 if said else 1)


# --------------------------------------------------------------------------- 5: «Tasks» and a project say it is being reviewed

@needs_node
def test_5_tasks_tells_a_review_from_a_change_and_links_only_the_chat_of_a_launch():
    out = run_model(r"""
      const { setLanguage } = await import(__I18N__);
      const { ApiError } = await import(new URL("api.js", __MODEL__));
      await import(new URL("../extensions/tasks/i18n.js", __MODEL__));
      const m = await import(new URL("../extensions/tasks/model.js", __MODEL__));
      const refusal = (code, details) => new ApiError({ status: 409, code, message: "Raw server words", details });
      const review = refusal("review_in_progress", { task_id: "t", step: "reviewing", stop: null });
      const old = refusal("revision_conflict", { revision: 4 });
      const result = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        result[lang] = [review, old, refusal("invalid_transition", {})].map((error) => m.failureText(error, "ext.tasks.error.save"));
      }
      result.links = [m.reviewChatHref(review, "gui-executor-ab12"), m.reviewChatHref(review, "CLI-1"), m.reviewChatHref(old, "gui-executor-ab12"),
        m.reviewChatHref(null, "gui-executor-ab12"), m.reviewChatHref(review, undefined)];
      console.log(JSON.stringify(result));
    """)
    for lang in ("en", "es"):
        own = words("tasks", lang)
        assert out[lang] == [own["ext.tasks.error.in_review"], own["ext.tasks.error.changed"], own["ext.tasks.error.not_now"]]
        assert IN_REVIEW[lang] in out[lang][0]
    assert out["links"] == ["#new/exec/gui-executor-ab12", "", "", "", ""]


PROJECT = r"""
  const { setLanguage } = await import(__I18N__);
  const { render, html } = await import(__PREACT__);
  const { ProjectView } = await import(__INDEX__);
  const answers = __ANSWERS__;
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body });
  let refusal = null;
  const posts = [];
  globalThis.fetch = async (path, options = {}) => {
    if ((options.method || "GET") === "POST") { posts.push(path); return reply(409, { detail: refusal }); }
    if (!(path in answers)) return new Promise(() => {});              // the stream of changes stays open and says nothing
    return reply(200, answers[path]);
  };
  const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
  const named = (root, text) => allElements(root).find((node) => ["button", "a"].includes(node.localName) && node.textContent.trim() === text);
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const found = [];
  for (const [code, details] of [["review_in_progress", { task_id: "t", step: "reviewing", stop: null }], ["revision_conflict", { revision: 9 }]]) {
    setLanguage(__LANG__);
    refusal = { code, message: "Raw server words", details };
    const root = document.createElement("div");
    render(html`<${ProjectView} token="fake" route=${{ section: "project", id: "snt" }} />`, root);
    await waitUntil(() => Boolean(named(root, __STAGES__)), 5000, "the tabs");
    click(named(root, __STAGES__));
    await waitUntil(() => Boolean(allElements(root).find((node) => node.localName === "button" && node.textContent.includes("Estudio de audiencia"))), 5000, "the task");
    click(allElements(root).find((node) => node.localName === "button" && node.textContent.includes("Estudio de audiencia")));
    await waitUntil(() => Boolean(named(root, __APPROVE__)), 5000, "approve");
    click(named(root, __APPROVE__));
    await waitUntil(() => Boolean(byClass(root, "project-error")), 5000, "why it was refused");
    const error = byClass(root, "project-error");
    const link = allElements(error).find((node) => node.localName === "a");
    found.push({ text: error.textContent.trim(), link: link ? [link.textContent.trim(), link.getAttribute("href")] : null });
    render(null, root);
  }
  console.log(JSON.stringify({ found, posts: posts.length }));
"""


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("task_id", ["snt-INV-T01", AUTHOR])
def test_5_a_project_tells_a_review_from_a_change_and_links_only_the_chat_of_a_launch(env, lang, task_id):  # noqa: F811
    make_project(env)
    base, headers = "/gui/api/projects", {"Authorization": f"Bearer {env.token}"}
    answers = {path: env.client.get(path, headers=headers).json()
               for path in (base, base + "/snt", base + "/snt/costs", base + "/snt/tasks/snt-INV-T01")}
    own = words("project", lang)
    script = DOM_PRELUDE + PROJECT
    for name, value in (("__ANSWERS__", json.loads(json.dumps(answers).replace("snt-INV-T01", task_id))), ("__LANG__", lang),
                        ("__STAGES__", own["ext.project.tab.stages"]), ("__APPROVE__", own["ext.project.approve"])):
        script = script.replace(name, json.dumps(value))
    out = run_node(script.replace("__I18N__", url(JS / "i18n.js")).replace("__INDEX__", url(EXTENSIONS / "project" / "index.js"))
                   .replace("__PREACT__", url(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js")))
    review, old = out["found"]
    linked = task_id == AUTHOR
    assert own["ext.project.error.in_review"] in review["text"] and IN_REVIEW[lang] in review["text"]
    assert review["link"] == ([OPEN_CHAT[lang], "#new/exec/" + AUTHOR] if linked else None)
    assert old == {"text": own["ext.project.error.changed"], "link": None} and out["posts"] == 2


# --------------------------------------------------------------------------- 6: the texts

def test_6_the_new_sentences_are_in_both_languages_and_name_nothing_internal():
    en = {**texts("en"), **words("tasks", "en"), **words("project", "en")}
    es = {**texts("es"), **words("tasks", "es"), **words("project", "es")}
    for key in ("new_session.apply_changes_read_only", "new_session.apply_changes_started_read", "ext.tasks.error.in_review",
                "ext.tasks.error.open_chat", "ext.project.error.in_review", "ext.project.error.open_chat"):
        assert en[key] and es[key] and en[key] != es[key], key
        assert sorted(re.findall(r"\{(\w+)\}", en[key])) == sorted(re.findall(r"\{(\w+)\}", es[key])), key
        for text in (en[key], es[key]):
            assert not re.search(r"\bchains?\b|\bcadenas?\b|executor|ejecutor|\bcupo|_|\b409\b", text, re.I), text


# --------------------------------------------------------------------------- 6 to 8: on the real page, in Edge

SIZES = [(390, 844), (1280, 800)]
# The free space between a notice and what is drawn right above and below it (the screen may order its parts by style), with the
# page at its end: the box of the chat stays at the bottom of the window, so it is measured where it belongs.
GAPS = r"""(() => {
  scrollTo(0, document.documentElement.scrollHeight);
  const drawn = (node) => { const box = node.getBoundingClientRect(); return person.shown(node) && box.height > 1 && getComputedStyle(node).position !== "absolute"; };
  const notice = [...document.querySelectorAll(__SELECTOR__)].find(person.shown);
  const box = notice.getBoundingClientRect();
  const others = [...notice.parentElement.children].filter((node) => node !== notice && drawn(node)).map((node) => node.getBoundingClientRect());
  const above = others.filter((other) => other.top < box.top).map((other) => box.top - other.bottom);
  const below = others.filter((other) => other.top >= box.top).map((other) => other.top - box.bottom);
  return { above: above.length ? Math.min(...above) : 0, below: below.length ? Math.min(...below) : 0,
    around: [above.length > 0, below.length > 0], overflow: document.documentElement.scrollWidth - innerWidth, left: box.left, right: innerWidth - box.right };
})()"""


def photo(page: Page, folder, name: str):  # noqa: F811
    (folder / f"{name}.png").write_bytes(base64.b64decode(page.cdp("Page.captureScreenshot", format="png")["data"]))


def fits(page: Page, folder, name: str, selector: str, links: str = "", around=(True, True)):  # noqa: F811
    """At both widths: 8 to 24 px above and below the notice, nothing out of the page, and 44 px for each link that is an action.
    ``around`` says if something is drawn above and below it."""
    for width, height in SIZES:
        page.look(width, height, "light")
        page.until(f"innerWidth === {width} && !document.getAnimations().some((item) => item instanceof CSSTransition)")
        seen = page.get(GAPS.replace("__SELECTOR__", json.dumps(selector)))
        photo(page, folder, f"{name}-{width}")
        assert seen["around"] == list(around), (name, width, seen)
        assert all(MIN_GAP <= gap <= MAX_GAP for gap, there in zip((seen["above"], seen["below"]), around) if there), (name, width, seen)
        assert seen["overflow"] <= 0 and seen["left"] >= 0 and seen["right"] >= 0, (name, width, seen)
        if links:
            sizes = page.get(f"[...document.querySelectorAll({json.dumps(links)})].filter(person.shown).map((node) => "
                             "{ const box = node.getBoundingClientRect(); return [box.width, box.height, box.left, innerWidth - box.right]; })")
            assert sizes and all(wide >= 44 and high >= 44 and left >= 0 and right >= 0 for wide, high, left, right in sizes), (name, width, sizes)


@needs_node
@needs_edge
def test_7_the_notice_to_apply_the_changes_sits_in_the_chat(agy, live, person, monkeypatch, tmp_path):  # noqa: F811
    folder_id = folder_chat(agy, monkeypatch, tmp_path, "write")
    server = live()
    _script, clear = stop_in_round(agy, monkeypatch, "no_place")
    clear()
    agy.services.project_folders.set_permission(folder_id, "read")
    page = person(server, "es")
    page.chat(AUTHOR)
    page.until("person.shown(document.querySelector('.ns-apply'))")
    fits(page, tmp_path, "apply", ".ns-apply", ".ns-apply button.btn")
    page.press(".ns-apply button.btn")
    page.until("person.text('.ns-apply-issue')")
    assert page.get("person.text('.ns-apply-issue')") == say_("es", "apply_changes_read_only", app="Codex")
    fits(page, tmp_path, "apply-read-only", ".ns-apply", ".ns-apply a")
    page.press(".ns-apply a")
    page.until("location.hash === '#new' && person.shown(document.querySelector('#ns-composer-input'))")
    assert page.get("document.querySelector('#ns-composer-input').value") == ""
    assert agy.services.tasks.get_task(AUTHOR)["state"] == "needs_changes" and page.problems() == []


@needs_node
@needs_edge
def test_7_the_notices_of_a_limit_and_of_a_missing_chat_sit_in_the_chat(agy, live, person, monkeypatch, tmp_path):  # noqa: F811
    page = person(live(), "es")
    page.chat(AUTHOR)
    monkeypatch.setattr(agy.services.executors, "resume_task", lambda *_args, **_kwargs: {"outcome": "quota_exhausted", "hold": {}})
    page.write("#ns-composer-input", "Ahora el pie")
    page.enter()
    limit = f'.ns-msg.notice[aria-label="{texts("es")["new_session.limit_reached"]}"]'
    page.until(f"person.shown(document.querySelector({json.dumps(limit)}))")
    fits(page, tmp_path, "limit", limit)
    page.get("location.hash = '#new/exec/gui-executor-" + "0" * 32 + "'")
    page.until("person.shown(document.querySelector('.ns-exec-missing'))")
    fits(page, tmp_path, "missing", ".ns-exec-missing", around=(True, False))


# The connection drops when the approved message is sent, and again when the page reads the chat to know if it arrived.
CUT = r"""(() => {
  const real = window.fetch.bind(window), launch = "/gui/api/executors/launch";
  window.fetch = (path, options = {}) => (options.method === "POST" ? String(path).endsWith(launch) && "approval_id" in JSON.parse(options.body)
    : String(path).includes(launch + "/gui-executor-")) ? Promise.reject(new TypeError("Connection lost")) : real(path, options);
  return true;
})()"""


@needs_node
@needs_edge
def test_7_the_notice_of_a_lost_connection_sits_in_the_chat(agy, live, person, tmp_path):  # noqa: F811
    page = person(live(), "es")
    page.chat(AUTHOR)
    page.get(CUT)
    page.write("#ns-composer-input", "Ahora el pie")
    page.enter()
    page.until("person.shown(document.querySelector('.ns-cut-status button:not(:disabled)'))")
    fits(page, tmp_path, "cut", ".ns-cut-status", ".ns-cut-status button.btn")


# Writes in the box at the very moment the notice of the emptied chat is drawn, before anything else of the page runs.
QUICK = r"""(() => {
  window.quick = 0;
  const watch = new MutationObserver(() => {
    const box = document.querySelector("#ns-composer-input");
    if (window.quick || !document.querySelector(".ns-cleared-notice") || !box || box.disabled) return;
    window.quick = 1;
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, __TEXT__);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    const frames = (left) => { if (left) requestAnimationFrame(() => setTimeout(() => frames(left - 1))); else { window.quick = 2; watch.disconnect(); } };
    frames(10);                                              // every effect of the new screen has run by then
  });
  watch.observe(document.body, { childList: true, subtree: true });
  return true;
})()"""


@needs_node
@needs_edge
def test_8_what_is_written_as_soon_as_the_chat_is_emptied_stays(agy, live, person, tmp_path):  # noqa: F811
    page = person(live(), "es")
    kept = []
    for turn in range(4):
        page.chat(AUTHOR)
        page.write("#ns-composer-input", "/clear")
        page.get(QUICK.replace("__TEXT__", json.dumps(f"Empieza por el pie {turn}")))
        page.enter()
        page.until("window.quick === 2")
        kept.append(page.get("document.querySelector('#ns-composer-input').value"))
        assert page.get("location.hash === '#new' && person.shown(document.querySelector('.ns-cleared-notice'))")
    assert kept == [f"Empieza por el pie {turn}" for turn in range(4)]
    fits(page, tmp_path, "cleared", ".ns-cleared-notice")
    # What was not sent still travels with «Empty this chat», which goes the same way.
    page.chat(AUTHOR)
    page.write("#ns-composer-input", "Todavía no lo mando")
    page.press(".ns-plus")
    page.until(f"person.press([...document.querySelectorAll('button')].find((node) => person.shown(node) && node.textContent.trim() === "
               f"{json.dumps(clear_entry('es'))}))")
    page.until("location.hash === '#new' && document.querySelector('#ns-composer-input')?.value === 'Todavía no lo mando'")
    assert page.problems() == []


def clear_entry(lang: str) -> str:
    text = (JS.parent / "i18n" / lang / "chat-switch.js").read_text(encoding="utf-8")
    return json.loads(re.search(r'"chat_switch\.plus_clear": ("(?:[^"\\]|\\.)*")', text)[1])


@needs_node
@needs_edge
@pytest.mark.parametrize("lang", ["en", "es"])
def test_5_on_the_real_page_tasks_and_a_project_link_to_the_chat_under_review(agy, live, person, tmp_path, lang):  # noqa: F811
    tasks, project = words("tasks", lang), words("project", lang)
    server = live()
    services = agy.services
    make_project(agy)
    in_project = "gui-executor-" + "5" * 32                  # a launch that belongs to a stage of a project
    services.tasks.create_task("snt-INV", in_project, "Pie de la página", actor="user:ana",
                               objective="Cambiar el pie.")
    submit(agy, in_project, "El pie está listo.", with_patch=False)
    page = person(server, lang)
    page.get("location.hash = '#tasks'")
    page.until("person.shown(document.querySelector('.tasks-group-toggle'))")
    title = services.tasks.get_task(AUTHOR)["title"]
    page.until("(() => { const closed = [...document.querySelectorAll('.tasks-group-toggle')].filter((node) => node.getAttribute('aria-expanded') !== 'true');"
               " closed.forEach((node) => node.click()); return !closed.length; })()")
    page.until(f"person.press([...document.querySelectorAll('.tasks-task')].find((node) => node.textContent.includes({json.dumps(title)})))")
    page.press(".tasks-approve")
    chain_at(services, AUTHOR, "reviewing", None)            # the review starts while the page shows the result
    page.press(".tasks-confirm-yes")
    page.until("person.shown(document.querySelector('.tasks-detail .tasks-error a'))")
    assert page.get("person.text('.tasks-detail .tasks-error')").startswith(tasks["ext.tasks.error.in_review"])
    look(page, tmp_path, f"tasks-{lang}", ".tasks-detail .tasks-error")
    page.press(".tasks-detail .tasks-error a")
    page.until(f"location.hash === {json.dumps('#new/exec/' + AUTHOR)} && person.shown(document.querySelector('.ns-executor-response'))")
    assert services.tasks.get_task(AUTHOR)["state"] == "submitted"

    page.get("location.hash = '#project/snt'")
    page.button(".project-view, main", project["ext.project.tab.stages"])
    page.until("person.press([...document.querySelectorAll('.project-items button')].find((node) => node.textContent.includes('Pie de la página')))")
    chain_at(services, in_project, "reviewing", None)
    page.button(".project-review", project["ext.project.approve"])
    page.until("person.shown(document.querySelector('.project-detail .project-error a'))")
    assert page.get("person.text('.project-detail .project-error')").startswith(project["ext.project.error.in_review"])
    look(page, tmp_path, f"project-{lang}", ".project-detail .project-error")
    assert page.get("document.querySelector('.project-detail .project-error a').getAttribute('href')") == "#new/exec/" + in_project
    assert services.tasks.get_task(in_project)["state"] == "submitted"


def look(page: Page, folder, name: str, selector: str):  # noqa: F811
    """At both widths the refusal is whole inside the page and its link is 44 px high."""
    for width, height in SIZES:
        page.look(width, height, "light")
        page.until(f"innerWidth === {width} && !document.getAnimations().some((item) => item instanceof CSSTransition)")
        seen = page.get(f"""(() => {{ const node = document.querySelector({json.dumps(selector)}), link = node.querySelector("a");
          node.scrollIntoView({{ block: "center", behavior: "instant" }});
          const box = node.getBoundingClientRect(), target = link.getBoundingClientRect();
          return {{ overflow: document.documentElement.scrollWidth - innerWidth, left: box.left, right: innerWidth - box.right,
            link: [target.width, target.height], name: link.innerText.trim() }}; }})()""")
        photo(page, folder, f"{name}-{width}")
        assert seen["overflow"] <= 0 and seen["left"] >= 0 and seen["right"] >= 0 and min(seen["link"]) >= 44, (name, width, seen)
        assert seen["name"] == OPEN_CHAT[name.rsplit("-", 1)[1]], seen

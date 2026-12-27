# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T51: approvals a non-technical person understands (Back, the whole card, plain risk, the last decided ones)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from edge_gate import EDGE, needs_edge
from tests.gui_text import ui_text

EXT = STATIC_DIR / "extensions" / "approvals"
JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
DIGEST = hashlib.sha256(b"synthetic").hexdigest()
TARGET = {"model_id": "executor:copilot_cli", "tier": "executor", "model": "gemini-3.8-flash"}


# --------------------------------------------------------------------------------------------- server: recent + hint

@pytest.fixture
def env(tmp_path):
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield services, client, {"Authorization": f"Bearer {token}"}, tmp_path
    services.runs.close()


def ask(services, *, sample="long_token: SIT…dex", task_id="t-synthetic", kind="secret_send"):
    location = {"source": "task", "task_id": task_id} if task_id else {"source": "run", "run_id": "synthetic"}
    return services.user_approvals.request(kind=kind, destination=TARGET, location=location,
                                           secret_types=["long_token"], masked_sample=sample, sha256=DIGEST)


def event_count(services) -> int:
    with services.tasks.store.db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM team_events").fetchone()[0]


def test_recent_needs_the_token(env):
    _, client, _, _ = env
    assert client.get("/gui/api/approvals/recent").status_code == 401


def test_recent_lists_decided_ones_newest_first_without_pending_or_values(env):
    services, client, headers, _ = env
    first, second, waiting = ask(services), ask(services), ask(services)
    services.user_approvals.decide(first["id"], "reject")
    services.user_approvals.decide(second["id"], "approve")
    services.user_approvals.consume(second["id"], sha256=DIGEST, destination=TARGET)
    body = client.get("/gui/api/approvals/recent", headers=headers).json()
    assert [row["id"] for row in body["items"]] == [second["id"], first["id"]]       # the pending one is not in it
    assert waiting["id"] not in json.dumps(body)
    newest, older = body["items"]
    assert (newest["state"], newest["consumed"]) == ("approved", True)
    assert (older["state"], older["consumed"]) == ("rejected", False)
    assert newest["masked_sample"] == "long_token: SIT…dex" and newest["decided_at"]
    assert "sha256" not in newest and DIGEST not in json.dumps(body)


def test_recent_keeps_seven_days_and_twenty_items(env):
    services, _, _, _ = env
    ids = []
    for _ in range(25):
        approval = ask(services)
        services.user_approvals.decide(approval["id"], "reject")
        ids.append(approval["id"])
    rows = services.user_approvals.recent()
    assert [row["id"] for row in rows] == ids[::-1][:20]                              # 20 at most, newest first
    later = datetime.now(timezone.utc) + timedelta(days=6, hours=23)
    assert len(services.user_approvals.recent(now=later)) == 20
    gone = datetime.now(timezone.utc) + timedelta(days=7, minutes=5)
    assert services.user_approvals.recent(now=gone) == []                              # older than 7 days leaves the list
    assert len(services.user_approvals._all()) == 25                                   # the log is not touched


def test_recent_hides_the_kinds_that_are_decided_on_their_own_card(env):
    services, client, headers, _ = env
    hidden = services.user_approvals.request(kind="executor_activate", destination="x", location="y", sha256=DIGEST)
    services.user_approvals.decide(hidden["id"], "approve")
    assert client.get("/gui/api/approvals/recent", headers=headers).json()["items"] == []


def test_recent_writes_nothing(env):
    services, client, headers, _ = env
    approval = ask(services)
    services.user_approvals.decide(approval["id"], "approve")
    before = event_count(services)
    for _ in range(3):
        assert client.get("/gui/api/approvals/recent", headers=headers).status_code == 200
    assert event_count(services) == before


def folder_with_task(services, tmp_path, files):
    root = tmp_path / "project"
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    folder_id = services.project_folders.pick(picker=lambda: str(root))["folder"]["id"]
    services.tasks.create_group("GuiExec-t51", "Launches", actor="user", authorized=True)
    services.tasks.create_task("GuiExec-t51", "gui-executor-t51", "Read the site", actor="user", objective="Read it.",
                               continuity={"mode": "manual", "folder_id": folder_id})
    return "gui-executor-t51"


def test_the_hint_appears_only_when_a_project_file_matches_and_the_approval_stays_pending(env):
    services, client, headers, tmp_path = env
    task_id = folder_with_task(services, tmp_path, ["SITIO/x/index.html", "notes.txt"])
    match, other = ask(services, task_id=task_id), ask(services, sample="long_token: ZZZ…qqq", task_id=task_id)
    rows = {row["id"]: row for row in client.get("/gui/api/approvals", headers=headers).json()["items"]}
    assert rows[match["id"]]["looks_like_project_file"] is True
    assert rows[other["id"]]["looks_like_project_file"] is False
    for approval in (match, other):                                                   # information only: still waiting
        assert services.user_approvals.status(approval["id"])["state"] == "pending"
    assert "SITIO" not in json.dumps(rows[match["id"]])                               # no file name travels in the answer


def test_the_folder_walk_stops_at_its_deadline_even_with_only_empty_folders(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from multiagent.gui import approvals_api
    for number in range(40):
        (tmp_path / f"empty-{number}" / "inner").mkdir(parents=True)
    (tmp_path / "SITIO").mkdir()
    (tmp_path / "SITIO" / "index.html").write_text("x", encoding="utf-8")
    ticks = iter([0.0] + [1000.0] * 1000)                                              # the deadline has passed after the first read
    monkeypatch.setattr(approvals_api, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    assert list(approvals_api._project_paths(str(tmp_path))) == []
    monkeypatch.setattr(approvals_api, "_HINT_FILES", 10)                              # and a count bound stops the same walk
    assert list(approvals_api._project_paths(str(tmp_path))) == []


def test_no_hint_without_a_project_folder_or_a_matching_file(env):
    services, client, headers, tmp_path = env
    lonely = ask(services, task_id="")                                                            # a run approval: no folder
    task_id = folder_with_task(services, tmp_path, ["other/readme.md"])
    unmatched = ask(services, task_id=task_id)
    rows = {row["id"]: row for row in client.get("/gui/api/approvals", headers=headers).json()["items"]}
    assert rows[lonely["id"]].get("looks_like_project_file") is False
    assert rows[unmatched["id"]]["looks_like_project_file"] is False


# --------------------------------------------------------------------------------------------- client: pure model

def run_node(script: str, data=None):
    prelude = (
        "Object.defineProperty(globalThis, 'navigator', {value: {language: %s}, configurable: true});\n"
        "const m = await import(%s);\n"
        "const DATA = JSON.parse(process.env.DATA || 'null');\n"
        "globalThis.fetch = () => { throw new Error('no network'); };\n"
    )
    out = {}
    for language in ("en-US", "es-MX"):
        done = subprocess.run(
            [NODE, "--input-type=module", "-e",
             prelude % (json.dumps(language), json.dumps((EXT / "model.js").as_uri())) + script],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env={**os.environ, "DATA": json.dumps(data)})
        assert done.returncode == 0, done.stderr
        out[language[:2]] = json.loads(done.stdout)
    return out


ITEM = {"id": "a1", "kind": "secret_send", "destination": TARGET,
        "location": {"source": "task", "task_id": "gui-executor-c4b3-review-1"},
        "secret_types": ["long_token"], "masked_sample": "long_token: SIT…dex; long_token: abc…xyz; long_token: 123…456",
        "created_at": "2026-12-11T12:00:00+00:00", "sha256": "a" * 64, "state": "pending", "looks_like_project_file": True}
LAUNCHES = [{"task_id": "gui-executor-c4b3", "title": "Lee ENCARGOS/WEB-1", "executor_id": "copilot_cli"}]


@needs_node
def test_back_goes_to_the_chat_it_came_from_or_to_pending():
    out = run_node("""
      const pick = (hash) => m.backAction(hash);
      console.log(JSON.stringify([pick("#new/exec/abc"), pick("#pending"), pick(""), pick(null), pick("#approvals/xyz"),
        pick("#sessions")]));
    """)
    for language in ("en", "es"):
        assert out[language] == ["history", "history", "pending", "pending", "pending", "history"]


@needs_node
def test_destination_names_the_app_and_its_model_and_never_the_executor_id():
    out = run_node("""
      console.log(JSON.stringify([m.formatDestination(DATA, "simple"), m.appDestination(DATA), m.formatDestination(DATA, "advanced")]));
    """, TARGET)
    for language in ("en", "es"):
        simple, app, advanced = out[language]
        assert simple == "Copilot (gemini-3.8-flash)" == app
        assert "executor:" not in simple and "executor:" not in app
        assert "gemini-3.8-flash" in advanced


@needs_node
def test_origin_is_the_chat_title_found_in_the_launches_or_in_the_parent_of_a_review():
    out = run_node("""
      const { item, launches } = DATA;
      const own = m.chatFor(item, [{ task_id: "gui-executor-c4b3-review-1", title: "Revision propia" }, ...launches]);
      const parent = m.chatFor(item, launches);
      const none = m.chatFor(item, []);
      console.log(JSON.stringify({ own, parent, none, nolist: m.chatFor(item, null) }));
    """, {"item": ITEM, "launches": LAUNCHES})
    for language in ("en", "es"):
        got = out[language]
        assert got["own"] == {"taskId": "gui-executor-c4b3-review-1", "title": "Revision propia",
                              "href": "#new/exec/gui-executor-c4b3-review-1"}
        assert got["parent"] == {"taskId": "gui-executor-c4b3", "title": "Lee ENCARGOS/WEB-1",
                                 "href": "#new/exec/gui-executor-c4b3"}
        assert got["none"] is None and got["nolist"] is None


@needs_node
def test_simple_card_says_what_why_risk_and_how_to_decide_without_ids():
    out = run_node("""
      const { item, launches } = DATA;
      const simple = m.describeApproval(item, "simple", { launches });
      const advanced = m.describeApproval(item, "advanced", { launches });
      const bare = m.describeApproval({ ...item, looks_like_project_file: false }, "simple", { launches: [] });
      console.log(JSON.stringify({ simple, advanced, bareHint: bare.plain.hint, bareWhat: bare.plain.what,
        bareText: [bare.destination, bare.location].join("|") }));
    """, {"item": ITEM, "launches": LAUNCHES})
    en, es = out["en"], out["es"]
    plain = en["simple"]["plain"]
    assert "Copilot" in plain["what"] and "Lee ENCARGOS/WEB-1" in plain["what"] and "review" in plain["what"]
    assert "at least 3" in plain["why"] and "key or a password" in plain["why"]
    assert "could end up in their records" in plain["risk"] and "spend your money" in plain["risk"]
    assert "reject it" in plain["decide"] and "nothing is sent" in plain["decide"]
    assert "path of a file in your project" in plain["hint"]
    assert "Revisi" in es["simple"]["plain"]["what"] or "revis" in es["simple"]["plain"]["what"]
    assert "clave o una contrase" in es["simple"]["plain"]["why"] and "rech" in es["simple"]["plain"]["decide"]
    for language in (en, es):
        shown = json.dumps([language["simple"]["destination"], language["simple"]["location"], language["simple"]["plain"]])
        assert "executor:" not in shown and "gui-executor" not in shown            # no executor id, no task id
        assert language["advanced"]["plain"] == language["simple"]["plain"]       # the advanced view adds, never removes
        assert language["bareHint"] == "" and "gui-executor" not in language["bareText"]
        assert language["bareWhat"]                                                # no title found: a plain sentence anyway


@needs_node
def test_recent_rows_say_what_who_decision_use_and_sample():
    out = run_node("""
      const { row, launches } = DATA;
      console.log(JSON.stringify(m.describeRecent(row, "simple", { launches })));
    """, {"row": {"id": "r1", "kind": "secret_send", "state": "approved", "consumed": True,
                  "decided_at": "2026-12-11T12:00:00+00:00", "created_at": "2026-12-11T11:00:00+00:00",
                  "destination": TARGET, "location": {"source": "task", "task_id": "gui-executor-c4b3"},
                  "masked_sample": "long_token: SIT…dex"}, "launches": LAUNCHES})
    en, es = out["en"], out["es"]
    assert "Copilot (gemini-3.8-flash)" in en["what"] and "Lee ENCARGOS/WEB-1" in en["what"]
    assert en["decision"] == "Approved" and es["decision"] == "Aprobada"
    assert en["used"] and en["used"] != es["used"] and en["sample"] == "long_token: SIT…dex"
    assert en["chat"]["href"] == "#new/exec/gui-executor-c4b3"
    assert "executor:" not in json.dumps(en)


# --------------------------------------------------------------------------------------------- static rules

def read(path):
    return ui_text(path)


def test_card_is_one_accessible_link_in_pending_and_never_shows_ids():
    pending = read(JS / "pending.js")
    assert "approvals-pending-card" in pending and "ext.approvals.pending_open" in pending
    assert "innerHTML" not in pending
    style = read(EXT / "style.css")
    assert ".approvals-pending-card .pending-review::after" in style and "inset: 0" in style
    assert re.search(r"\.approvals-pending-card \.pending-review:focus-visible", style)


def test_view_has_back_recent_list_and_no_initial_focus_on_approve():
    index, model, style = read(EXT / "index.js"), read(EXT / "model.js"), read(EXT / "style.css")
    assert "backAction" in index and "approvals.back" in index and "/gui/api/approvals/recent" in index
    assert "innerHTML" not in index + model
    assert "backRef" in index and ".focus(" in index                                  # focus starts on «Back», not on «Approve»
    assert not re.search(r"autofocus|autoFocus", index)
    assert "min-height: var(--target)" in style or "min-height: 44px" in style
    assert "approvals-recent" in style and "@media" in style


def test_texts_exist_in_both_languages_and_help_for_the_new_controls():
    text = read(EXT / "i18n.js")
    en = text.split("const es = {")[0]
    es = text.split("const es = {")[1]
    keys = lambda block: set(re.findall(r'"(ext\.approvals\.[\w.]+)":', block))
    assert keys(en).issuperset({"ext.approvals.back", "ext.approvals.recent.title", "ext.approvals.pending_open",
                                "ext.approvals.plain.risk"})
    assert keys(en) - keys(es) == set() and keys(es) - keys(en) == set()
    assert "help.approvals.back" in text and '"approvals.back"' in read(EXT / "help.js")


# --------------------------------------------------------------------------------------------- real geometry in Edge

def _pending_markup(mode: str) -> str:
    from tests.test_gui5_t36 import SERIALIZE
    from tests.test_ux_t03 import APPROVAL, PLAN, run_scene
    item = {**APPROVAL, "title": "Review of the site"}
    return run_scene(SERIALIZE + r"""
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """, mode=mode, items=[item, PLAN])["html"]


EDGE_CARD = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const card = document.querySelector(".approvals-pending-card");
  const link = card.querySelector("a");
  const help = card.querySelector(".help-toggle");
  const at = (x, y) => document.elementFromPoint(x, y);
  const c = box(card), h = help ? box(help) : null;
  const inside = (el) => el === link || link.contains(el);
  link.focus();
  link.addEventListener("click", (event) => event.preventDefault(), { once: true });   // stay on the test page
  const hit = document.elementFromPoint(c.left + c.width / 2, c.top + 4);
  const opened = [hit.closest("a") === link ? link.getAttribute("href") : ""];      // a click on the card reaches this link
  return {
    opened, href: link.getAttribute("href"),
    anywhere: [[c.left + 6, c.top + 6], [c.left + c.width / 2, c.top + c.height / 2], [c.right - 6, c.bottom - 6]]
      .filter(([x, y]) => !(h && x >= h.left && x <= h.right && y >= h.top && y <= h.bottom)).map(([x, y]) => inside(at(x, y))),
    helpStillClickable: !help || at(h.left + h.width / 2, h.top + h.height / 2) === help || help.contains(at(h.left + h.width / 2, h.top + h.height / 2)),
    otherCard: !document.querySelector(".pending-item:not(.approvals-pending-card) a[aria-label^='Review:']"),
    name: link.getAttribute("aria-label"), focused: document.activeElement === link,
    scroll: document.documentElement.scrollWidth - innerWidth,
    targetMin: Math.min(box(link).width, box(link).height),
  };
})()"""


@needs_node
@needs_edge
def test_the_whole_approval_card_is_the_link_in_edge(tmp_path):
    from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
    pages = tmp_path / "pages.json"
    pages.write_text(json.dumps({"simple": _pending_markup("simple"), "advanced": _pending_markup("advanced")}), encoding="utf-8")
    body = f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(pages))}, "utf8"));
      for (const page of ["simple", "advanced"]) for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        await load(`<main class="content">${{pages[page]}}</main>`, ".approvals-pending-card");
        cases.push({{ page, width, ...(await evaluate({json.dumps(EDGE_CARD)})) }});
      }}
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC_DIR / "app.css"),
         str(EXT / "style.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    for case in json.loads(result.stdout):
        assert case["anywhere"] and all(case["anywhere"]), case                  # a click anywhere on the card reaches its link
        assert case["helpStillClickable"] and case["focused"] and case["scroll"] <= 0 and case["targetMin"] >= 44, case
        assert case["opened"] == [case["href"]] and case["href"].startswith("#approvals/"), case   # the link opens the approval
        # the name says what it opens; advanced mode words the title of an approval itself (GUI5-T77)
        assert {"simple": "Review of the site", "advanced": "Approval needed"}[case["page"]] in case["name"], case


# --------------------------------------------------------------------------------------------- the view in a fake DOM

VIEW_SCENE = r"""
  const DATA = JSON.parse(process.env.DATA);
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  globalThis.sessionStorage = storage;
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(DATA.mode);
  const { setLanguage } = await import(__I18N__);
  setLanguage(DATA.lang);
  const { render, html } = await import(__PREACT__);
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  const calls = [];
  globalThis.fetch = async (path) => {
    calls.push(String(path));
    if (path === "/gui/api/approvals") return reply({ items: [DATA.item] });
    if (path.startsWith("/gui/api/executors/launches")) return reply({ launches: DATA.launches });
    if (path === "/gui/api/approvals/recent") return reply({ items: DATA.recent, days: 7, limit: 20 });
    throw new Error("Unexpected fake API request: " + path);
  };
  const { ApprovalsView } = await import(__INDEX__);
  const root = document.createElement("div");
  const text = (node) => node.textContent.replace(/\s+/g, " ").trim();
  const byClass = (name) => allElements(root).filter((node) => hasClass(node, name));
  render(html`<${ApprovalsView} token="fake" route=${{ section: "approvals", id: "a1" }} />`, root);
  await waitUntil(() => byClass("approvals-recent-item").length > 0 && byClass("approvals-plain").length > 0, 5000, "the view");
  console.log(JSON.stringify({
    plain: byClass("approvals-plain").map(text), page: text(root), calls,
    buttons: allElements(root).filter((node) => node.localName === "button").map((node) => [text(node), node.getAttribute("class")]),
    chatLinks: byClass("approvals-chat-link").map((node) => [text(node), node.getAttribute("href")]),
    recent: byClass("approvals-recent-item").map(text),
  }));
  render(null, root);
"""


def run_view(mode: str, lang: str) -> dict:
    from tests.test_gui9_launch import DOM_PRELUDE
    script = DOM_PRELUDE + VIEW_SCENE
    for name, target in {"__MODE__": JS / "gui-mode.js", "__I18N__": JS / "i18n.js",
                         "__INDEX__": EXT / "index.js",
                         "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"}.items():
        script = script.replace(name, json.dumps(target.as_uri()))
    data = {"mode": mode, "lang": lang, "item": ITEM, "launches": LAUNCHES,
            "recent": [{"id": "r1", "kind": "secret_send", "state": "approved", "consumed": True,
                        "decided_at": "2026-12-11T12:00:00+00:00", "destination": TARGET,
                        "location": {"source": "task", "task_id": "gui-executor-c4b3"},
                        "masked_sample": "long_token: SIT…dex"}]}
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=90, cwd=STATIC_DIR, env={**os.environ, "DATA": json.dumps(data)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


@needs_node
def test_the_simple_view_shows_back_the_plain_risk_both_buttons_alike_and_the_recent_list():
    for mode, lang in (("simple", "en"), ("simple", "es")):
        out = run_view(mode, lang)
        page = out["page"]
        assert "executor:" not in page and "gui-executor" not in page
        assert len(out["plain"]) == 1 and "Lee ENCARGOS/WEB-1" in out["plain"][0]
        names = {name: cls for name, cls in out["buttons"]}
        back = "← Back" if lang == "en" else "← Volver"
        approve = "Approve this send" if lang == "en" else "Aprobar este envío"
        reject = "Reject" if lang == "en" else "Rechazar"
        assert back in names and out["buttons"][0][0] == back                      # «Back» is the first control
        assert names[approve] == names[reject]                                     # the same visual weight
        assert out["chatLinks"] and all(href == "#new/exec/gui-executor-c4b3" for _, href in out["chatLinks"])
        assert any("SIT…dex" in row and "Copilot (gemini-3.8-flash)" in row for row in out["recent"])
        assert "/gui/api/approvals/recent" in out["calls"]
        assert any("/gui/api/executors/launches" in call for call in out["calls"])


@needs_node
def test_space_and_enter_on_the_focused_card_link_open_the_approval():
    from tests.test_ux_t03 import APPROVAL, run_scene
    out = run_scene(r"""
      const link = one("pending-review");
      const seen = [];
      const key = (name) => { let stopped = false;
        link.emit("keydown", { key: name, target: link, currentTarget: link, preventDefault() { stopped = true; } });
        seen.push([name, stopped, location.hash]); };
      location.hash = "";
      key(" "); location.hash = ""; key("Enter");
      console.log(JSON.stringify({ seen, href: link.getAttribute("href"), tag: link.localName }));
    """, items=[APPROVAL])
    assert out["tag"] == "a" and out["href"] == APPROVAL["href"]                       # Enter follows an anchor by itself
    assert out["seen"][0] == [" ", True, APPROVAL["href"]]                              # Space opens it and is not scrolled
    assert out["seen"][1][:2] == ["Enter", False]                                       # the handler leaves Enter to the anchor

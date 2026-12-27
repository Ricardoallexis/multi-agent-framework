# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SES-T06: the sessions screen lets the person choose the folders whose chats it shows, with a button and no restart.

With no folder it shows one button that opens the folder window of the PC; later the same button is a secondary one beside the
filters. The setting ``gui_session_roots`` and the server's hint are only inside a folded «Details for administrators», and the
sidebar links to the screen without naming them. The screen runs in Node on a fake DOM (skipped without it), the route runs on
invented folders under ``tmp_path``, and the sizes are measured in Edge (``MAF_EDGE=1``)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from edge_gate import needs_edge
from multiagent.api import create_app
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from tests.session_fixtures import CLAUDE_ID, make_services, make_stores, write_claude
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
SERVER_HINT = "configure_roots: set gui_session_roots (environment GUI_SESSION_ROOTS)"
INTERNAL = ("gui_session_roots", "configure_roots")
FOLDER = {"id": "fld-1", "name": "bakery", "path": "D:\\work\\bakery", "permission": "read", "available": True, "warnings": []}
CHAT = {"id": "claude:c1", "native_id": "c1", "source": "claude", "surface": "desktop", "title": "Menu of the week", "status": "idle",
        "cwd": "D:\\work\\bakery", "created_at": "2026-12-20T10:00:00Z", "updated_at": "2026-12-20T10:00:00Z", "parent_id": None,
        "models": [], "tokens": None, "child_count": 0, "task_ids": []}


def run_node(body: str) -> dict:
    uris = {"__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", "__I18N__": JS / "i18n.js",
            "__MODE__": JS / "gui-mode.js", "__SESSIONS__": JS / "sessions.js", "__SIDEBAR__": JS / "sidebar.js",
            "__BUS__": JS / "bus.js", "__MODEL__": JS / "sidebar-model.js"}
    for name, path in uris.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", DOM_PRELUDE + body], capture_output=True, text=True,
                            encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# What a person can see: nothing hidden, and of a closed <details> only its summary.
SEEN = r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  const seen = (node) => {
    if (node.nodeType === 3) return node.data;
    if (node.hidden || node.hasAttribute?.("hidden")) return "";
    const closed = node.localName === "details" && !node.hasAttribute("open");
    return node.childNodes.filter((child) => !closed || child.localName === "summary").map(seen).join(" ");
  };
  const tidy = (value) => value.replace(/\s+/g, " ").trim();
  const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
  const finish = (value) => process.stdout.write(JSON.stringify(value) + "\n", () => process.exit(0));
"""

# The real screen. `server.chosen` says whether a folder is allowed already, and `answer` settles the folder window when it closes.
SCREEN = SEEN + r"""
  const { render, html } = await import(__PREACT__);
  const { setLanguage, t } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { subscribe } = await import(__BUS__);
  const { Sessions } = await import(__SESSIONS__);
  setLanguage("__LANG__");
  setCurrentMode("__GUI_MODE__");
  const server = { chosen: __CHOSEN__, chat: __CHAT__ };
  const calls = [];
  const events = [];
  subscribe((event) => events.push(event.type));
  let answer = null;
  globalThis.fetch = async (path, options = {}) => {
    const method = options.method || "GET";
    calls.push(method + " " + String(path).split("?")[0]);
    if (String(path).startsWith("/gui/api/sessions")) return reply(server.chosen
      ? { sessions: [server.chat], next_cursor: null, warnings: [], hint: null }
      : { sessions: [], next_cursor: null, warnings: ["no_allowed_roots: configure gui_session_roots to list sessions"], hint: __HINT__ });
    if (path === "/gui/api/project-folders/pick") return new Promise((resolve) => { answer = resolve; });
    return reply({});
  };
  const root = document.createElement("div");
  document.body.appendChild(root);
  render(html`<${Sessions} token="fake" route=${{ section: "sessions", id: null }} active=${true} mode="__GUI_MODE__" />`, root);
  const names = ["roots_choose", "roots_add", "roots_waiting"].map((key) => t("sessions." + key));
  const button = () => allElements(root).find((node) => node.localName === "button" && names.includes(node.textContent)) || null;
  const details = () => { const label = t("sessions.roots_admin");
    return allElements(root).find((node) => node.localName === "details" && node.childNodes[0]?.textContent === label) || null; };
  const reads = () => calls.filter((call) => call === "GET /gui/api/sessions").length;
  const picks = () => calls.filter((call) => call.startsWith("POST")).length;
  const facts = () => ({
    text: tidy(seen(root)), button: button()?.textContent ?? null, disabled: Boolean(button()?.disabled), classes: button()?.getAttribute("class"),
    details: details() ? details().hasAttribute("open") : null, reads: reads(), picks: picks(),
    alert: tidy(allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map(seen).join(" ")),
    rows: allElements(root).filter((node) => hasClass(node, "session-row")).length,
  });
  const openWindow = async () => { button().emit("click"); await waitUntil(() => answer, 5000, "folder window"); };
  const closeWindow = async (payload, status = 200) => { const settle = answer; answer = null; settle(reply(payload, status));
    await waitUntil(() => button() && !button().disabled, 5000, "button ready"); };
  await waitUntil(() => button(), 5000, "folder button");
"""


def screen(steps: str, *, chosen: bool = False, lang: str = "en", mode: str = "simple") -> dict:
    return run_node(SCREEN.replace("__LANG__", lang).replace("__GUI_MODE__", mode).replace("__CHOSEN__", json.dumps(chosen))
                    .replace("__CHAT__", json.dumps(CHAT)).replace("__HINT__", json.dumps(SERVER_HINT)) + steps)


# --- the empty state ---------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
@pytest.mark.parametrize(("lang", "title", "button", "project"), [
    ("en", "Choose the folders whose chats you want to see", "Choose folder", "“New chat”"),
    ("es", "Elige las carpetas cuyos chats quieres ver", "Elegir carpeta", "«Nuevo chat»"),
])
def test_with_no_folder_the_screen_shows_a_button_and_folds_the_setting(mode, lang, title, button, project):
    out = screen("""
      const before = facts();
      const whole = tidy(details().textContent);
      for (const node of allElements(root)) if (hasClass(node, "help-toggle")) node.emit("click");   // every «?» open
      await new Promise((resolve) => setTimeout(resolve, 50));
      finish({ before, whole, help: tidy(seen(root)) });
    """, lang=lang, mode=mode)
    before = out["before"]
    assert title in before["text"] and project in before["text"]
    assert before["button"] == button and before["disabled"] is False and before["classes"] == "btn"
    assert before["details"] is False and before["alert"] == ""
    for name in INTERNAL:                                   # criterion 1: only inside the folded details
        assert name not in before["text"].lower() and name not in out["help"].lower(), name
        assert name in out["whole"], name
    assert "GUI_SESSION_ROOTS=" in out["whole"]             # the example is kept


# --- the button --------------------------------------------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_one_click_is_one_request_and_the_chats_join_the_list_by_themselves(mode):
    folder = {**FOLDER, "warnings": [{"code": "wide_folder", "message": "x"}, {"code": "no_git_history", "message": "y"}]}
    out = screen(f"""
      const first = button();
      await openWindow();
      first.emit("click");
      first.emit("click");
      await new Promise((resolve) => setTimeout(resolve, 30));
      const during = facts();
      server.chosen = true;
      await closeWindow({json.dumps({"cancelled": False, "folder": folder})});
      await waitUntil(() => facts().rows === 1, 5000, "the chat");
      finish({{ during, after: facts(), same: button() === first, calls, events }});
    """, mode=mode)
    during, after = out["during"], out["after"]
    assert during["picks"] == 1 and during["disabled"] is True and during["button"] == "Waiting for the folder window…"
    assert after["picks"] == 1 and after["reads"] == during["reads"] + 1 and "Menu of the week" in after["text"]
    assert after["button"] == "Add folder" and "secondary" in after["classes"] and out["same"] is True   # so it keeps the focus
    assert "Folder added: bakery." in after["text"] and "“New chat”" in after["text"]
    assert "This is a wide folder" in after["text"] and "no version history" in after["text"]            # the server's warnings
    assert after["details"] is None and after["alert"] == ""
    assert set(out["calls"]) == {"GET /gui/api/sessions", "POST /gui/api/project-folders/pick"}          # no permission is asked for
    assert out["events"] == ["gui.folder_added"]


@needs_node
@pytest.mark.parametrize("chosen", [False, True])
def test_cancelling_the_window_is_not_an_error(chosen):
    out = screen("""
      const before = facts();
      await openWindow();
      await closeWindow({ cancelled: true, folder: null });
      finish({ before, after: facts(), events });
    """, chosen=chosen)
    assert out["after"] == {**out["before"], "picks": 1} and out["events"] == []


@needs_node
@pytest.mark.parametrize("chosen", [False, True])
def test_with_no_folder_window_it_says_so_and_opens_the_details(chosen):
    refused = {"detail": {"code": "invalid_state", "message": "No interactive desktop folder dialog is available",
                          "details": {"reason": "desktop_dialog_unavailable"}}}
    out = screen(f"""
      await openWindow();
      await closeWindow({json.dumps(refused)}, 409);
      await waitUntil(() => details()?.hasAttribute("open"), 5000, "details");
      finish(facts());
    """, chosen=chosen)
    assert "The folder window cannot open here." in out["alert"] and out["details"] is True
    assert "gui_session_roots" in out["text"] and out["disabled"] is False


@needs_node
def test_another_failure_is_said_and_leaves_the_details_folded():
    refused = {"detail": {"code": "invalid_state", "message": "x", "details": {"reason": "dialog_already_open"}}}
    out = screen(f"""
      await openWindow();
      await closeWindow({json.dumps(refused)}, 409);
      finish(facts());
    """)
    assert "A folder window is already open." in out["alert"] and out["details"] is False


@needs_node
def test_the_desktop_app_opens_its_own_window():
    out = screen(f"""
      globalThis.multiagentDesktop = {{ pickFolder: async () => {{ server.chosen = true; return {json.dumps({"cancelled": False, "folder": FOLDER})}; }} }};
      button().emit("click");
      await waitUntil(() => facts().rows === 1, 5000, "the chat");
      finish(facts());
    """)
    assert out["picks"] == 0 and "Folder added: bakery." in out["text"]


# --- the server's side of it, already there: the chats join and nothing gains permission to edit --------------------------------

def test_a_chosen_folder_allows_its_chats_at_once_and_stays_read_only(tmp_path):
    stores = make_stores(tmp_path)
    write_claude(stores)
    services = make_services(stores, gui_session_roots=[])
    auth = {"Authorization": f"Bearer {ensure_token(services.settings.gui_token_file)}"}
    app = create_app(services=services)
    app.state.folder_picker = lambda *args, **kwargs: str(stores.work)
    with TestClient(app, base_url="http://localhost") as client:
        before = client.get("/gui/api/sessions", headers=auth).json()
        picked = client.post("/gui/api/project-folders/pick", headers=auth, json={}).json()
        after = client.get("/gui/api/sessions", headers=auth).json()
    services.runs.close()
    assert before["sessions"] == [] and before["hint"].startswith("configure_roots")
    assert picked["folder"]["permission"] == "read"
    assert [row["id"] for row in after["sessions"]] == [f"claude:{CLAUDE_ID}"] and after["hint"] is None


# --- the sidebar -------------------------------------------------------------------------------------------------------------

@needs_node
def test_the_sidebar_links_to_the_screen_without_naming_the_setting_and_hears_of_a_new_folder():
    out = run_node(SEEN + f"""
      const {{ render, html }} = await import(__PREACT__);
      const {{ setLanguage }} = await import(__I18N__);
      const {{ setCurrentMode }} = await import(__MODE__);
      const {{ publishLocal }} = await import(__BUS__);
      const {{ FOLDER_ADDED_EVENT }} = await import(__MODEL__);
      const {{ Sidebar }} = await import(__SIDEBAR__);
      const calls = [];
      globalThis.fetch = async (path) => {{
        calls.push(String(path).split("?")[0]);
        if (path.startsWith("/gui/api/sessions")) return reply({{ sessions: [], next_cursor: null, warnings: [], hint: {json.dumps(SERVER_HINT)} }});
        if (path.startsWith("/gui/api/runs")) return reply([]);
        if (path === "/gui/api/offices") return reply({{ offices: [] }});
        if (path.startsWith("/gui/api/project-folders")) return reply({{ folders: [] }});
        return reply({{}});
      }};
      const out = {{}};
      for (const mode of ["simple", "advanced"]) for (const lang of ["en", "es"]) {{
        setLanguage(lang);
        setCurrentMode(mode);
        const root = document.createElement("div");
        render(html`<${{Sidebar}} token="fake" status="connected" route=${{{{ section: "new", id: null }}}} sections=${{[]}} mode=${{mode}} />`, root);
        const link = () => allElements(root).find((node) => node.localName === "a" && node.getAttribute("href") === "#sessions" && hasClass(node, "side-item"));
        await waitUntil(link, 5000, mode + " " + lang);
        out[mode + "_" + lang] = {{ link: link().textContent, text: tidy(root.textContent) }};
        if (mode === "advanced" && lang === "es") {{
          const folders = () => calls.filter((path) => path === "/gui/api/project-folders").length;
          const before = folders();
          publishLocal({{ type: FOLDER_ADDED_EVENT }});
          await waitUntil(() => folders() > before, 5000, "the folders again");
        }}
        render(null, root);
      }}
      finish(out);
    """)
    for lang, link, words in (("en", "Choose folders", "choose the folders they are in"),
                              ("es", "Elegir carpetas", "elige las carpetas en las que están")):
        for mode in ("simple", "advanced"):
            view = out[f"{mode}_{lang}"]
            assert view["link"] == link and words in view["text"], view
            assert not [name for name in INTERNAL if name in view["text"].lower()], view


# --- texts and rules ---------------------------------------------------------------------------------------------------------

def test_only_the_administrator_texts_name_the_setting():
    for lang in ("en", "es"):
        named = set()
        for name in ("sessions.js", "shell.js"):
            source = (STATIC_DIR / "i18n" / lang / name).read_text(encoding="utf-8")
            named |= {key for key, value in re.findall(r'^  "([^"]+)": (.*)$', source, re.M) if "session_roots" in value.lower()}
        assert named == {"sessions.roots_step_1", "sessions.roots_example"}, lang
    assert "session_roots" not in (JS / "help-text-lists.js").read_text(encoding="utf-8").lower()


def test_both_languages_have_the_same_keys():
    for name in ("sessions.js", "shell.js"):
        en, es = (set(re.findall(r'^  "([^"]+)":', (STATIC_DIR / "i18n" / lang / name).read_text(encoding="utf-8"), re.M)) for lang in ("en", "es"))
        assert {key for key in en if not key.startswith("help.")} == {key for key in es if not key.startswith("help.")}, name


# --- real geometry in Edge (MAF_EDGE=1) ---------------------------------------------------------------------------------------

MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const section = document.querySelector(".roots-help");
  const targets = [...section.querySelectorAll("button.btn, summary")];
  return {
    scroll: document.documentElement.scrollWidth - innerWidth,
    right: Math.max(...[section, ...section.querySelectorAll("*")].filter((el) => el.getClientRects().length).map((el) => box(el).right)),
    targets: targets.length, height: Math.min(...targets.map((el) => box(el).height)),
  };
})()"""


@needs_node
@needs_edge
def test_the_button_and_the_details_fit_a_phone_in_edge(tmp_path):
    refused = json.dumps({"detail": {"code": "invalid_state", "message": "x", "details": {"reason": "desktop_dialog_unavailable"}}})
    pages = [screen(SERIALIZE + f"""
      await openWindow();
      await closeWindow({refused}, 409);
      await waitUntil(() => details()?.hasAttribute("open"), 5000, "details");
      finish({{ html: root.childNodes.map(toHtml).join("") }});
    """, chosen=chosen, lang="es")["html"] for chosen in (False, True)]
    source = tmp_path / "pages.json"          # the markup is too long for a command line
    source.write_text(json.dumps(pages), encoding="utf-8")
    cases = _run_edge(f"""
      const pages = JSON.parse(readFileSync({json.dumps(str(source))}, "utf8"));
      for (const width of [390, 1280]) for (const page of pages) {{
        await resize(width, 844);
        await load(`<main class="content">${{page}}</main>`, ".roots-help");
        cases.push({{ width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """, tmp_path)
    assert len(cases) == 4
    for case in cases:
        assert case["scroll"] <= 0 and case["right"] <= case["width"] + 0.5, case
        assert case["targets"] == 2 and case["height"] >= 44, case

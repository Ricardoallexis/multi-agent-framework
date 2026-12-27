# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T02: «Personalizar» reads from top to bottom: language, appearance, help, notifications, «More tools», and last the
advanced-mode switch and «Reset». The pinned sections and the «Context» cards are drawn only in advanced mode. In simple mode
«Pendientes» no longer has the notifications switch: when something waits and notifications are off, one line invites the
person to «Personalizar» once. The switch is the one of js/notifications-switch.js (UX-T03), not a copy."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from edge_gate import needs_edge
from multiagent.gui import STATIC_DIR
from tests.gui_text import ui_text
from tests.test_gui5_t36 import SERIALIZE, _run_edge
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

URIS = {
    "__CUSTOMIZE__": JS / "customize.js", "__PENDING__": JS / "pending.js", "__STATE__": JS / "shell-state.js",
    "__ROUTE__": JS / "route.js", "__I18N__": JS / "i18n.js", "__MODE__": JS / "gui-mode.js", "__EXT__": JS / "extensions.js",
    "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
}
INVITE_KEY = "multiagent.gui.notify-invite"
NOTIFY_KEY = "multiagent.gui.pending-notifications"
TOOLS = ["packages", "tasks", "floor_plan", "concurrency"]
ALL_VIEWS = [["tasks", "Tasks", "check", "simple"], ["floor_plan", "Floor plan", "map", "simple"],
             ["concurrency", "Work at once", "apps", "simple"]]


def _script(body: str) -> str:
    for name, path in URIS.items():
        body = body.replace(name, json.dumps(path.as_uri()))
    return body


def run_node(body: str) -> dict:
    result = subprocess.run([NODE, "--input-type=module", "-e", _script(body)], capture_output=True, text=True,
                            encoding="utf-8", timeout=90, cwd=STATIC_DIR)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# The browser of a scene: storage that remembers (or throws when blocked), and Notification with a given permission
# ("unsupported" leaves it out). A click on the switch grants the permission.
BROWSER = DOM_PRELUDE + r"""
  document.addEventListener = () => {};
  document.removeEventListener = () => {};
  globalThis.sessionStorage = storage;
  const saved = new Map(__SAVED__);
  const blocked = __BLOCKED__;
  storage.getItem = (key) => { if (blocked) throw new Error("blocked"); return saved.has(key) ? saved.get(key) : null; };
  storage.setItem = (key, value) => { if (blocked) throw new Error("blocked"); saved.set(key, String(value)); };
  const asked = [];
  const permission = __PERMISSION__;
  if (permission !== "unsupported") window.Notification = { permission,
    requestPermission: async () => { asked.push(1); window.Notification.permission = "granted"; return "granted"; } };
  const { setCurrentMode } = await import(__MODE__);
  setCurrentMode(__GUI_MODE__);
  const { setLanguage, t } = await import(__I18N__);
  setLanguage(__LANG__);
  const { render, html } = await import(__PREACT__);
  const { registerView, registeredViews } = await import(__EXT__);
  const root = document.createElement("div");
  const all = (scope = root) => allElements(scope);
  const byClass = (name, scope = root) => all(scope).filter((node) => hasClass(node, name));
  const one = (name, scope = root) => byClass(name, scope)[0] || null;
  const text = (node) => node ? node.textContent.replace(/\s+/g, " ").trim() : null;
  const click = (node) => node.emit("click", { target: node, currentTarget: node });
  const buttons = (scope = root) => all(scope).filter((node) => node.localName === "button" && !hasClass(node, "help-toggle"));
  const switchButton = () => buttons().find((node) => /notifications|avisos/i.test(text(node))) || null;
  const pause = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));
"""


def _browser(body: str, *, mode: str, lang: str, permission: str, saved: dict | None, blocked: bool) -> str:
    return (BROWSER.replace("__SAVED__", json.dumps(list((saved or {}).items())))
            .replace("__BLOCKED__", json.dumps(blocked)).replace("__PERMISSION__", json.dumps(permission))
            .replace("__GUI_MODE__", json.dumps(mode)).replace("__LANG__", json.dumps(lang)) + body)


# --- «Personalizar» --------------------------------------------------------------------------------------------------

CUSTOMIZE = r"""
  const fakeView = () => html`<p>view</p>`;
  for (const [id, label, icon, mode] of __VIEWS__) registerView({ id, owner: id, label, icon, mode, component: fakeView, order: 40 });
  const sections = [
    { id: "sessions", label: "Sessions", icon: "inbox", mode: "simple" }, { id: "runs", label: "Runs", icon: "run", mode: "advanced" },
    { id: "usage", label: "Usage", icon: "chart", mode: "simple" }, { id: "customize", label: "Customize", icon: "settings", mode: "simple" },
    { id: "packages", label: t("main.packages"), icon: "file", mode: "simple" },
    ...registeredViews().map((view) => ({ id: view.id, label: view.label, group: view.group, icon: view.icon, mode: view.mode })),
  ];
  const { Customize } = await import(__CUSTOMIZE__);
  const { parseRoute } = await import(__ROUTE__);
  const draw = (mode) => { setCurrentMode(mode); render(html`<${Customize} token="fake" sections=${sections} mode=${mode} />`, root); };
  const inSection = (node) => { for (let up = node.parentNode; up; up = up.parentNode) if (up.localName === "section") return true; return false; };
  const facts = () => {
    const everything = all();
    const reset = buttons().find((node) => /^(Reset|Restablecer)$/.test(text(node)));
    const sectionNodes = everything.filter((node) => node.localName === "section");
    const toggle = switchButton();
    return {
      titles: byClass("customize-title").map(text),
      sections: sectionNodes.map((node) => node.getAttribute("aria-label")),
      resetLast: Boolean(reset) && !inSection(reset) && everything.indexOf(reset) > everything.indexOf(sectionNodes.at(-1)),
      pins: buttons().filter((node) => /^(Pin|Fijar) /.test(node.getAttribute("aria-label") || "") && !/(to the sidebar| en la barra lateral)$/.test(node.getAttribute("aria-label")))   // GUI5-T53: the toggles of «More tools» are not the block's pins
        .map((node) => [node.getAttribute("aria-label"), node.getAttribute("aria-pressed")]),
      cardRadios: everything.filter((node) => node.localName === "input" && /^card-/.test(node.getAttribute("name") || "")).length,
      tokensNever: everything.some((node) => node.getAttribute?.("name") === "card-tokens" && node.value === "never" && node.checked),
      tools: byClass("customize-tool").map((link) => ({ tag: link.localName, href: link.getAttribute("href"),
        opens: parseRoute(link.getAttribute("href")).section, name: text(one("customize-tool-name", link)),
        info: text(one("customize-tool-info", link)), icon: all(link).some((node) => node.localName === "svg") })),
      switch: toggle ? { label: text(toggle), disabled: toggle.disabled, pressed: toggle.getAttribute("aria-pressed") } : null,
      notice: text(one("customize-notice")),
      advancedSwitch: text(all().find((node) => node.localName === "label" && /Advanced mode|Modo avanzado/.test(text(node))) || null),
      stored: Object.fromEntries(saved), asked: asked.length,
    };
  };
  draw(__START_MODE__);
  await pause();
"""


def run_customize(steps: str, *, mode: str = "simple", lang: str = "en", permission: str = "default", saved=None,
                  blocked: bool = False, views=None) -> dict:
    body = (CUSTOMIZE.replace("__VIEWS__", json.dumps(ALL_VIEWS if views is None else views))
            .replace("__START_MODE__", json.dumps(mode)) + steps + "\n  render(null, root);\n")
    return run_node(_browser(body, mode=mode, lang=lang, permission=permission, saved=saved, blocked=blocked))


SHOW = "console.log(JSON.stringify(facts()));"


@needs_node
def test_simple_mode_reads_mode_language_appearance_help_notifications_more_tools_then_reset():
    out = run_customize(SHOW)
    # UX-T24: the mode is first, and agy's warning of review chains (ORQ-T73a) sits beside the notifications, in both modes.
    assert out["titles"] == ["Simple / advanced mode", "Language", "Appearance", "Help", "Notifications",
                             "When Antigravity (agy) has little usage left", "More tools"]   # criterion 1
    assert out["sections"] == out["titles"] and out["resetLast"] is True
    assert out["advancedSwitch"] == "Advanced mode"         # the switch keeps its text
    spanish = run_customize(SHOW, lang="es")
    assert spanish["titles"] == ["Modo simple / avanzado", "Idioma", "Aspecto", "Ayuda", "Avisos",
                                 "Cuando a Antigravity (agy) le queda poco uso", "Más herramientas"]
    assert spanish["resetLast"] is True and spanish["advancedSwitch"] == "Modo avanzado"


@needs_node
def test_pins_and_context_cards_show_only_in_advanced_mode_and_keep_what_they_saved():
    saved = {"multiagent.gui.pinned-sections": json.dumps(["usage"]),
             "multiagent.gui.context-cards": json.dumps({"tokens": "never"})}
    out = run_customize(r"""
      const simple = facts();
      draw("advanced"); await pause();
      const advanced = facts();
      draw("simple"); await pause();
      console.log(JSON.stringify({ simple, advanced, back: facts() }));
    """, saved=saved)
    simple, advanced = out["simple"], out["advanced"]
    assert simple["pins"] == [] and simple["cardRadios"] == 0                  # criterion 2
    assert "Sidebar" not in simple["sections"] and "Context" not in simple["sections"]
    assert advanced["titles"] == ["Simple / advanced mode", "Language", "Appearance", "Help", "Notifications",
                                  "When Antigravity (agy) has little usage left", "More tools", "Sidebar", "Context"]   # UX-T24
    assert ["Pin Usage", "true"] in advanced["pins"] and advanced["cardRadios"] >= 12 and advanced["tokensNever"] is True
    assert advanced["resetLast"] is True
    for facts in (simple, advanced, out["back"]):                              # the saved values do not change
        assert facts["stored"]["multiagent.gui.pinned-sections"] == saved["multiagent.gui.pinned-sections"]
        assert facts["stored"]["multiagent.gui.context-cards"] == saved["multiagent.gui.context-cards"]
    assert out["back"]["pins"] == [] and out["back"]["cardRadios"] == 0


@needs_node
def test_more_tools_has_four_links_that_open_their_views_with_an_icon_and_one_line():
    out = run_customize(SHOW)
    assert [tool["href"] for tool in out["tools"]] == ["#packages", "#tasks", "#floor_plan", "#concurrency"]   # criterion 3
    assert [tool["opens"] for tool in out["tools"]] == TOOLS
    assert [tool["name"] for tool in out["tools"]] == ["Packages", "Tasks", "Floor plan", "Work at once"]
    assert all(tool["tag"] == "a" and tool["icon"] and tool["info"] for tool in out["tools"])
    assert len({tool["info"] for tool in out["tools"]}) == 4
    spanish = run_customize(SHOW, lang="es")
    assert spanish["tools"][0]["name"] == "Paquetes" and all(tool["info"] for tool in spanish["tools"])
    assert [tool["info"] for tool in spanish["tools"]] != [tool["info"] for tool in out["tools"]]


@needs_node
def test_a_tool_shows_only_when_its_view_is_registered_and_visible_in_the_mode():
    views = [["tasks", "Tasks", "check", "simple"], ["concurrency", "Work at once", "apps", "advanced"]]
    out = run_customize(r"""
      const simple = facts();
      draw("advanced"); await pause();
      console.log(JSON.stringify({ simple, advanced: facts() }));
    """, views=views)
    assert [tool["opens"] for tool in out["simple"]["tools"]] == ["packages", "tasks"]   # no floor plan, advanced concurrency
    assert [tool["opens"] for tool in out["advanced"]["tools"]] == ["packages", "tasks", "concurrency"]


@needs_node
def test_the_notifications_switch_of_customize_behaves_as_the_one_of_pending():
    out = run_customize(r"""
      const start = facts();
      click(switchButton());
      await waitUntil(() => facts().switch.label === "Turn off notifications", 5000, "the switch on");
      console.log(JSON.stringify({ start, after: facts() }));
    """)
    assert out["start"]["switch"] == {"label": "Turn on notifications", "disabled": False, "pressed": "false"}
    assert out["start"]["notice"] is None and out["start"]["asked"] == 0
    assert out["after"]["switch"]["pressed"] == "true" and out["after"]["asked"] == 1             # criterion 6
    assert out["after"]["notice"] == "Notifications enabled in this browser."
    assert out["after"]["stored"][NOTIFY_KEY] == "true"
    denied = run_customize(SHOW, permission="denied")
    assert denied["switch"]["disabled"] is True
    assert denied["notice"] == "Notifications were not enabled. You can change the permission in your browser."
    unsupported = run_customize(SHOW, permission="unsupported", lang="es")
    assert unsupported["switch"]["disabled"] is True and unsupported["notice"] == "Este navegador no permite avisos."


def test_customize_reuses_the_switch_module_and_keeps_every_control_described():
    source = ui_text(JS / "customize.js")
    assert 'from "./notifications-switch.js"' in source and "<${NotificationsSwitch}" in source
    assert "requestPermission" not in source and "Notification.permission" not in source      # no copy of the switch
    assert "isRegisteredView" in source and "visibleIn(" in source
    assert "localStorage" not in source and "style=" not in source


# --- «Pendientes» ----------------------------------------------------------------------------------------------------

RUN = {"id": "run:r1", "type": "run", "title": "Synthetic run r1", "reason": "review", "reason_code": "review",
       "since": "2026-12-08T10:00:00Z", "href": "#new/run/r1"}

PENDING = r"""
  const state = { items: __ITEMS__ };
  const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
  let reads = 0;
  globalThis.fetch = async (path) => {
    if (path === "/gui/api/pending") { reads += 1; return reply({ items: state.items, count: state.items.length }); }
    if (path === "/gui/api/pending/background") return reply({ items: [], count: 0 });
    if (path === "/gui/api/inbox/policy") return reply({ enabled: false, reason: "off" });
    throw new Error("Unexpected fake API request: " + path);
  };
  const { PendingScreen } = await import(__PENDING__);
  const draw = () => render(html`<${PendingScreen} views=${[]} route=${{ section: "pending", id: null }} token="fake" status="live" mock=${true} />`, root);
  const rows = () => byClass("pending-item");
  const invite = () => {
    const box = one("pending-invite");
    if (!box) return null;
    const link = all(box).find((node) => node.localName === "a");
    return { text: text(one("pending-invite-text", box)), link: link ? [text(link), link.getAttribute("href")] : null,
      ok: buttons(box).map(text), role: box.getAttribute("role") };
  };
  const look = () => ({ invite: invite(), switch: switchButton() ? text(switchButton()) : null, rows: rows().length,
    mark: saved.get(__INVITE_KEY__) ?? null });
  const arrive = async (items) => {
    const before = reads;
    state.items = items;
    click(one("pending-reload") || buttons().find((node) => /^(Refresh|Actualizar)$/.test(text(node))));
    await waitUntil(() => reads > before && rows().length === items.length, 5000, "the new list");
    await pause();
  };
  draw();
  await waitUntil(() => reads > 0 && !/Reading pending|Leyendo pendientes/.test(text(root)), 5000, "the first answer");
  await pause();
"""


def run_pending(steps: str, *, mode: str = "simple", lang: str = "en", permission: str = "default", saved=None,
                blocked: bool = False, items=()) -> dict:
    body = (PENDING.replace("__ITEMS__", json.dumps(list(items))).replace("__INVITE_KEY__", json.dumps(INVITE_KEY))
            + steps + "\n  render(null, root);\n")
    return run_node(_browser(body, mode=mode, lang=lang, permission=permission, saved=saved, blocked=blocked))


@needs_node
def test_simple_pending_has_no_switch_and_advanced_keeps_it():
    simple = run_pending("console.log(JSON.stringify(look()));", items=[RUN], permission="granted",
                         saved={NOTIFY_KEY: "true"})
    assert simple["switch"] is None and simple["rows"] == 1                    # criterion 4
    advanced = run_pending("console.log(JSON.stringify(look()));", mode="advanced", items=[RUN])
    assert advanced["switch"] == "Turn on notifications" and advanced["invite"] is None


@needs_node
def test_the_invitation_shows_once_when_the_first_item_arrives_with_notifications_off():
    out = run_pending(r"""
      const empty = look();
      await arrive([__RUN__]);
      const arrived = look();
      click(buttons(one("pending-invite"))[0]);
      await waitUntil(() => !invite(), 5000, "the invitation closed");
      const closed = look();
      render(null, root); draw(); await pause(60);
      console.log(JSON.stringify({ empty, arrived, closed, again: look() }));
    """.replace("__RUN__", json.dumps(RUN)))
    assert out["empty"]["invite"] is None and out["empty"]["rows"] == 0          # criterion 5: 0 pending, no invitation
    assert out["arrived"]["invite"] == {
        "text": "Get a notification when you need to decide something. Set it in Settings.",
        "link": ["Settings", "#customize"], "ok": ["Got it"], "role": "status"}
    assert out["closed"]["invite"] is None and out["closed"]["mark"] == "seen"
    assert out["again"]["rows"] == 1 and out["again"]["invite"] is None          # after «Got it» it does not come back
    spanish = run_pending("console.log(JSON.stringify(look()));", lang="es", items=[RUN])
    assert spanish["invite"]["text"] == "Recibe un aviso cuando tengas que decidir algo. Actívalo en Ajustes."
    assert spanish["invite"]["ok"] == ["Entendido"] and spanish["invite"]["link"] == ["Ajustes", "#customize"]


@needs_node
def test_following_the_link_also_closes_the_invitation():
    out = run_pending(r"""
      const link = all(one("pending-invite")).find((node) => node.localName === "a");
      click(link);
      await waitUntil(() => !invite(), 5000, "the invitation closed");
      console.log(JSON.stringify(look()));
    """, items=[RUN])
    assert out["invite"] is None and out["mark"] == "seen"


@needs_node
def test_no_invitation_when_notifications_are_on_the_browser_cannot_or_it_was_seen():
    show = "console.log(JSON.stringify(look()));"
    assert run_pending(show, items=[RUN], permission="granted", saved={NOTIFY_KEY: "true"})["invite"] is None
    assert run_pending(show, items=[RUN], permission="granted", saved={NOTIFY_KEY: "false"})["invite"] is not None
    assert run_pending(show, items=[RUN], permission="unsupported")["invite"] is None
    assert run_pending(show, items=[RUN], permission="denied")["invite"] is None
    assert run_pending(show, items=[RUN], saved={INVITE_KEY: "seen"})["invite"] is None


@needs_node
def test_without_storage_the_invitation_shows_on_every_load_and_can_be_closed():
    out = run_pending(r"""
      const first = look();
      click(buttons(one("pending-invite"))[0]);
      await waitUntil(() => !invite(), 5000, "the invitation closed");
      render(null, root); draw(); await pause(60);
      console.log(JSON.stringify({ first, same_page: look() }));
    """, items=[RUN], blocked=True)
    assert out["first"]["invite"] is not None and out["same_page"]["invite"] is None
    assert run_pending("console.log(JSON.stringify(look()));", items=[RUN], blocked=True)["invite"] is not None   # next load


# --- the mark and «Restablecer» ----------------------------------------------------------------------------------------

@needs_node
def test_reset_returns_every_choice_and_the_invitation_mark_to_factory_values():
    out = run_node(r"""
      const data = new Map();
      let blocked = false;
      globalThis.window = { localStorage: {
        getItem(key) { if (blocked) throw new Error("denied"); return data.has(key) ? data.get(key) : null; },
        setItem(key, value) { if (blocked) throw new Error("denied"); data.set(key, String(value)); },
      } };
      const state = await import(__STATE__);
      const before = state.readNotifyInviteSeen();
      state.writePinnedSections(["usage"]); state.writeCardModes({ tokens: "never" }); state.writeHelpMode(true);
      state.writeAccent("verde"); state.writeNotifyInviteSeen();
      const set = { seen: state.readNotifyInviteSeen(), stored: data.get("multiagent.gui.notify-invite") };
      state.resetChoices();
      const reset = { seen: state.readNotifyInviteSeen(), pinned: state.readPinnedSections(), modes: state.readCardModes(),
        help: state.readHelpMode(), accent: state.readAccent() };
      blocked = true;
      state.writeNotifyInviteSeen();
      const memory = state.readNotifyInviteSeen();
      state.resetChoices();
      console.log(JSON.stringify({ before, set, reset, memory, memoryReset: state.readNotifyInviteSeen() }));
    """)
    assert out["before"] is False and out["set"] == {"seen": True, "stored": "seen"}
    assert out["reset"] == {"seen": False, "pinned": [], "modes": {}, "help": False, "accent": "neutral"}   # criterion 7
    assert out["memory"] is True and out["memoryReset"] is False      # without storage: remembered while the page is open


# --- texts and docs ----------------------------------------------------------------------------------------------------

NEW_KEYS = ["customize.appearance", "customize.notifications", "customize.more_tools",
            *[f"customize.more_tools_info.{tool}" for tool in TOOLS], "pending.notify_invite", "pending.notify_invite_ok"]


@needs_node
def test_the_new_texts_exist_in_english_and_spanish_and_the_invitation_has_its_help():
    out = run_node(f"""
      const {{ setLanguage, t }} = await import(__I18N__);
      const result = {{}};
      for (const lang of ["en", "es"]) {{ setLanguage(lang); result[lang] = {json.dumps(NEW_KEYS)}.map((key) => t(key)); }}
      console.log(JSON.stringify(result));
    """)
    for lang in ("en", "es"):
        assert all(isinstance(text, str) and text and text not in NEW_KEYS for text in out[lang]), (lang, out[lang])
    assert [en == es for en, es in zip(out["en"], out["es"])].count(True) == 0
    for lang in ("en", "es"):
        assert out[lang][NEW_KEYS.index("pending.notify_invite")].count("{settings}") == 1
    pending = ui_text(JS / "pending.js")
    assert 'helpFor("pending.notify_invite")' in pending and 'topic="pending.notify_invite"' in pending
    assert '"pending.notify_invite": {' in ui_text(JS / "help-text.js", "en")
    assert '"help.pending.notify_invite"' in (STATIC_DIR / "i18n" / "es" / "pending.js").read_text(encoding="utf-8")


def test_the_storage_table_and_the_reset_paragraph_name_the_new_mark():
    doc = (STATIC_DIR.parents[2] / "docs" / "GUI.md").read_text(encoding="utf-8")
    table = doc[doc.index("## What this browser remembers"):doc.index("## Packages")]
    assert "| `notify-invite` |" in table and "goes back on five of them" in table
    personalize = doc[doc.index("**Ajustes** (`#customize`"):doc.index("**Salida externa**")]
    for block in ("*Idioma*", "*Aspecto*", "*Ayuda*", "*Avisos*", "*Más herramientas*", "*Modo*"):
        assert block in personalize, block
    assert personalize.index("*Idioma*") < personalize.index("*Aspecto*") < personalize.index("*Avisos*") \
        < personalize.index("*Más herramientas*") < personalize.index("*Modo*")
    assert "The notifications switch stays at the end of the screen." not in doc


def test_the_tool_links_have_44_px_targets_in_the_stylesheet():
    css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
    start = css.index("/* UX-T02:")
    end = css.find("\n/* ", start + 1)
    block = css[start:end if end > 0 else len(css)]
    assert re.search(r"\.customize-tool \{[^}]*min-height: var\(--target\)", block)
    assert all(selector.startswith(".customize-") for selector in re.findall(r"^(\.[\w-]+)", block, re.M))


# --- real geometry in Edge (MAF_EDGE=1) --------------------------------------------------------------------------------

MEASURE = r"""(() => {
  const box = (el) => el.getBoundingClientRect();
  const tools = [...document.querySelectorAll(".customize-tool")];
  return {
    scroll: document.documentElement.scrollWidth - innerWidth,
    tools: tools.length,
    toolMin: Math.min(...tools.map((el) => box(el).height)),
    inside: tools.every((el) => box(el).left >= -0.5 && box(el).right <= innerWidth + 0.5),
  };
})()"""


@needs_node
@needs_edge
def test_more_tools_fits_a_phone_and_a_desktop_with_44_px_targets_in_edge(tmp_path):
    markup = run_customize(SERIALIZE + r"""
      console.log(JSON.stringify({ html: root.childNodes.map(toHtml).join("") }));
    """)["html"]
    page = tmp_path / "customize.json"
    page.write_text(json.dumps({"html": markup}), encoding="utf-8")
    body = f"""
      const markup = JSON.parse(readFileSync({json.dumps(str(page))}, "utf8")).html;
      for (const [width, height] of [[390, 844], [1280, 800]]) {{
        await resize(width, height);
        await load(`<main class="content">${{markup}}</main>`, ".customize");
        await evaluate(`document.querySelectorAll("details").forEach((node) => {{ node.open = true; }})`);   // UX-T24: the block starts folded
        cases.push({{ width, ...(await evaluate({json.dumps(MEASURE)})) }});
      }}
    """
    for case in _run_edge(body, tmp_path):
        assert case["scroll"] <= 0 and case["inside"] and case["tools"] == 4, case
        assert case["toolMin"] >= 44, case

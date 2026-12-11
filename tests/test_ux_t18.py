# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T18: the access review of simple mode at the close of each wave: keyboard, screen reader and 390 px.

One block per wave, each one Edge test (``MAF_EDGE=1``) that draws the real static GUI against a fake local server with
invented data (no real GUI, token or settings) and walks the screens of that wave in both languages. Each block checks that
every visible control has an accessible name, that nothing overflows sideways at 390 px, that the controls are at least 44 px
high, and that each menu or dropdown closes with Esc and gives the focus back to the control that opened it."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from multiagent.gui.extensions import discover_extensions
from tests.test_gui2_components import contrast
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_ux_t05 import primary_buttons

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
PHONE, DESKTOP = 390, 1280
TARGET = 44          # the smallest height of a control in simple mode at 390 px
LANGS = ("en", "es")


# --- the fake local server: the real static files and invented answers ----------------------------------------------

TASK_ID = "gui-executor-0123456789abcdef0123456789abcdef"
FOLDER = {"id": "f-alpha", "path": "D:/invented/alpha", "name": "alpha", "permission": "read", "available": True, "project_name": "k1"}
OTHER_FOLDER = {"id": "f-beta", "path": "D:/invented/beta", "name": "beta", "permission": "write", "available": True, "project_name": None}
STAGE = {"group_id": "k1-A", "kind": "stage", "code": "A", "title": "Stage A", "position": 1,
         "label": {"key": "todo", "text": "To do", "tone": "neutral"}, "authorized": True, "lifecycle_state": "open", "revision": 1,
         "phases": [], "planned_start": None, "planned_end": None, "closed_at": None, "counts": {}, "progress": {}, "tasks": []}
BOARD = {"id": "k1", "name": "k1", "title": "Bakery board", "archived": False, "revision": 1, "visibility": "private", "progress": {},
         "counts": {}, "attention": {"reviews": [], "verifications": [], "mine": [], "blocked": []}, "activities": {},
         "stages": [STAGE], "last_change": {"seq": 1}}
CONNECTIONS = [
    {"id": "ollama", "enabled": True, "available": True},
    {"id": "claude_cli", "enabled": True, "available": True},
    {"id": "codex_cli", "enabled": True, "available": True, "quota": {"windows": [{"window": "weekly", "used_percent": 72}]}},
    {"id": "copilot_cli", "enabled": True, "available": False, "reason": "not_installed"},
]
EXECUTORS = [
    {"executor_id": "claude_cli", "available": True, "models": ["claude-m"], "efforts": []},
    {"executor_id": "codex_cli", "available": True, "models": ["gpt-a", "gpt-b"], "efforts": ["low", "high"]},
]
SCENE = {
    "schema": "maf.office-scene/1", "generated_at": "2026-12-01T12:00:00+00:00",
    "office": {"id": "bakery", "name": "Bakery", "state": "ready"},
    "orchestrator": {"enabled": True, "name": "Coordinator", "state": "doing", "label": "x", "since": None, "plan": None},
    "areas": [{"id": "front", "name": "Front shop", "bundle": "front-bundle", "data_class": "non_sensitive", "degraded": [],
               "state": "idle", "label": "x", "worker": "-", "since": None,
               "members": [{"id": "m1", "kind": "agent", "name": "Agent One", "role": "", "state": "idle", "label": "x", "worker": "-", "since": None}]},
              {"id": "oven", "name": "Oven", "bundle": "oven-bundle", "data_class": "non_sensitive", "degraded": [],
               "state": "doing", "label": "x", "worker": "-", "since": None,
               "members": [{"id": "m2", "kind": "person", "name": "Person Two", "role": "", "state": "doing", "label": "x", "worker": "-", "since": None}]}],
    "relations": [{"from": "front", "to": "oven", "kind": "hands_off", "label": "hands off", "warning": None}], "truncated": False,
}


def launch_status(state: str, turns: list, extra: dict | None = None) -> dict:
    """The answer of GET /gui/api/executors/launch/<task>: the chat of one launch, finished or running."""
    apps = [turn for turn in turns if turn["by"] == "app"]
    last = apps[-1] if apps else None
    return {"executors": [], "task": {"task_id": TASK_ID, "state": state, "status": state, "attempt": max(1, len(apps)), "assignee": None,
                                      "sessions": [], "attempts": [{"outcome": turn["outcome"], "created_at": turn["at"],
                                                                    "usage": {"total_tokens": 18500}} for turn in apps],
                                      "routings": [{"seq": 1, "created_at": "2026-12-10T09:59:00Z"}], "resume_blocked_until": None,
                                      "hold": None, "continuity": {"mode": "manual"}},
            "latest_result": {"summary": last["summary"], "attempt": last["attempt"], "ref": f"result://{TASK_ID}/{last['attempt']}"} if last else None,
            "request": {"title": "Fix the page title", "objective": "Fix the page title", "executor_id": "codex_cli", "model": "gpt-a",
                        "effort": None, "folder_id": None}, "turns": turns, **(extra or {})}


FIRST_TURNS = [{"by": "person", "text": "Fix the page title", "at": "2026-12-10T10:00:00Z"},
               {"by": "app", "attempt": 1, "outcome": "submitted", "summary": "Fixed the title.", "at": "2026-12-10T10:04:00Z"}]
RUNNING_TURNS = [{"by": "person", "text": "Fix the page title", "at": "2026-12-10T10:00:00Z"}]


def default_data() -> dict:
    """Invented answers by path (without the query); a key ending in * covers every path with that start. Whatever is not listed
    answers an empty object. `presets` lets a screen swap one answer (see FakeGui.preset)."""
    sessions = [
        {"id": "a1", "source": "claude", "title": "Plan the bakery opening", "status": "idle", "cwd": "D:/invented/alpha",
         "created_at": "2026-12-01T10:00:00Z", "updated_at": "2026-12-01T10:00:00Z", "parent_id": None},
        {"id": "a2", "source": "claude", "title": "Draft the weekly newsletter", "status": "idle", "cwd": "D:/invented/alpha",
         "created_at": "2026-12-02T10:00:00Z", "updated_at": "2026-12-02T10:00:00Z", "parent_id": None},
        {"id": "b1", "source": "codex", "title": "Order the flour", "status": "idle", "cwd": "D:/invented/beta",
         "created_at": "2026-12-03T10:00:00Z", "updated_at": "2026-12-03T10:00:00Z", "parent_id": None},
    ]
    return {
        "/gui/api/session": {"mode": "simple", "mock": False, "instance_label": ""},
        "/gui/api/extensions": {"extensions": discover_extensions(STATIC_DIR)},
        "/gui/api/offices": {"offices": [{"id": "bakery", "name": "Bakery"}]},
        "/gui/api/offices/bakery": {"id": "bakery", "name": "Bakery", "areas": [{"id": "front", "name": "Front shop"}]},
        "/gui/api/offices/bakery/scene": SCENE,
        "/gui/api/offices/bakery/privacy": {"areas": [{"id": "front", "data_class": "non_sensitive", "cloud_effective": True}]},
        "/gui/api/bundles": [],
        "/gui/api/workflows": [],
        "/gui/api/runs": [],
        "/gui/api/sessions": {"sessions": sessions, "hint": None},
        "/gui/api/project-folders": {"folders": [FOLDER, OTHER_FOLDER]},
        "/gui/api/executors/launches": {"launches": []},
        "/gui/api/projects": {"projects": [{"id": "k1", "name": "k1", "title": "Bakery board", "archived": False, "stages": 1}]},
        "/gui/api/projects/k1": BOARD,
        "/gui/api/task-groups": {"groups": []},
        "/gui/api/tasks": {"tasks": []},
        "/gui/api/connections": {"connections": CONNECTIONS},
        "/gui/api/composer/options": {"options": []},
        "/gui/api/composer/executors": {"executors": EXECUTORS},
        "/gui/api/executors/launch/*": launch_status("submitted", FIRST_TURNS),
        "/gui/api/pending": {"items": [
            {"id": "approval:a1", "type": "approval", "title": "Approval required", "reason": "secret_send", "reason_code": "secret_send",
             "subject": None, "since": "2026-12-09T10:00:00Z", "href": "#approvals/a1"},
            {"id": "run:r1", "type": "run", "title": "Bakery menu", "reason": "content_review", "reason_code": "content_review",
             "subject": "Bakery menu", "since": "2026-12-09T11:00:00Z", "href": "#new/run/r1"},
            {"id": "plan:p1", "type": "plan", "title": "Open a second shop", "reason": "Proposed plan", "reason_code": "plan_proposed",
             "subject": "Open a second shop", "since": "2026-12-09T12:00:00Z", "href": "#new/plan/p1"},
        ]},
        "/gui/api/pending/background": {"items": []},
        "/gui/api/inbox/policy": {},
        "/gui/api/start": START_PENDING,
    }


START_PENDING = {"steps": [
    {"id": "install", "title": "Install an office", "done": False},
    {"id": "connect", "title": "Connect an app", "done": False},
    {"id": "activate", "title": "Activate an app", "done": False}],
    "pending": ["install", "connect", "activate"], "example_available": True, "times_text": ""}
START_DONE = {"steps": [{"id": "install", "title": "Install an office", "done": True}], "pending": [], "example_available": False,
              "times_text": ""}
PRESETS = {"start": {"pending": ("/gui/api/start", START_PENDING), "done": ("/gui/api/start", START_DONE)},
           "chat": {"submitted": ("/gui/api/executors/launch/*", launch_status("submitted", FIRST_TURNS)),
                    "running": ("/gui/api/executors/launch/*", launch_status("running", RUNNING_TURNS))}}


class _Handler(BaseHTTPRequestHandler):
    server_version = "FakeGui/1"

    def log_message(self, *args):   # quiet
        pass

    def _send(self, code, body: bytes, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _api(self, path):
        data = self.server.data
        value = data.get(path)
        if value is None:
            value = next((answer for key, answer in data.items() if key.endswith("*") and path.startswith(key[:-1])), None)
        if callable(value):
            value = value()
        self._send(200, json.dumps({} if value is None else value).encode("utf-8"))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/gui", "/gui/"):
            return self._send(200, (STATIC_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path.startswith("/gui/static/"):
            target = (STATIC_DIR / path[len("/gui/static/"):]).resolve()
            if STATIC_DIR.resolve() not in target.parents or not target.is_file():
                return self._send(404, b"{}")
            kind = {".js": "text/javascript", ".css": "text/css", ".json": "application/json"}.get(target.suffix, "text/plain")
            return self._send(200, target.read_bytes(), kind)
        if path.startswith("/__preset/"):   # the page's driver swaps an answer: /__preset/<group>/<name>
            group, name = path[len("/__preset/"):].split("/")
            key, answer = PRESETS[group][name]
            self.server.data[key] = answer
            return self._send(200, b"{}")
        if path == "/gui/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(b": ok\n\n")
                self.wfile.flush()
                self.server.stop.wait(120)
            except OSError:
                pass
            return None
        if path.startswith("/gui/api/"):
            return self._api(path)
        return self._send(404, b"{}")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self._send(200, b"{}")

    do_PUT = do_DELETE = do_POST


class _Server(ThreadingHTTPServer):
    request_queue_size = 256      # a page asks for about a hundred modules at once; the default queue of 5 drops some


class FakeGui:
    """Serves the static GUI and invented API answers on a free local port."""

    def __init__(self, data: dict | None = None):
        self.server = _Server(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.data = {**default_data(), **(data or {})}
        self.server.stop = threading.Event()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.stop.set()
        self.server.shutdown()
        self.server.server_close()


# --- the Edge side ------------------------------------------------------------------------------------------------------

# Opens the page of the fake server at a width and a language and gives the body: `show(hash, width, lang)`, `audit(options)`
# and `menus()`. The language is the browser's (the GUI follows navigator.language); the token is a made-up one.
APP_JS = r"""
      const base = process.argv[5];
      let scriptId = null;
      const show = async (hash, width, lang, height = 844, help = false) => {
        await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor:1, mobile:width < 600});
        if (scriptId) await send("Page.removeScriptToEvaluateOnNewDocument", {identifier:scriptId});
        scriptId = (await send("Page.addScriptToEvaluateOnNewDocument", {source:
          `Object.defineProperty(Navigator.prototype, "language", {get: () => ${JSON.stringify(lang)}, configurable: true});
           try { sessionStorage.setItem("multiagent.gui.token", "invented-test-token"); localStorage.setItem("multiagent.gui.help-mode", ${JSON.stringify(help ? "on" : "off")}); } catch (error) {}`})).identifier;
        for (let attempt = 0; attempt < 3; attempt++) {   // a page that did not draw its screen is loaded again
          await send("Page.navigate", {url:"about:blank"});
          await send("Page.navigate", {url:`${base}/gui/#${hash}`});
          for (let i = 0; i < 200; i++) {
            if (await evaluate(`document.readyState === "complete" && Boolean(document.querySelector("#app > *"))`)) break;
            await new Promise(resolve => setTimeout(resolve, 50));
          }
          await new Promise(resolve => setTimeout(resolve, 900));   // the fake answers come in and the screen settles
          for (let i = 0; i < 80; i++) {   // a slow start: wait for the screen's own controls
            if (await evaluate(`Boolean(document.querySelector("main button, main a[href], main input, main select, main textarea"))`)) return;
            await new Promise(resolve => setTimeout(resolve, 50));
          }
        }
        // An empty screen must not pass on the shell's own controls: after three loads it is a failure, not a pass.
        throw new Error(`the screen #${hash} drew no controls of its own after three loads (${width} px, ${lang})`);
      };
      const preset = (group, name) => fetch(`${base}/__preset/${group}/${name}`).then(response => response.text());
      const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
      const key = async (name) => {
        const codes = {Escape:27, Enter:13, Tab:9, ArrowDown:40, " ":32};
        const code = codes[name];
        await send("Input.dispatchKeyEvent", {type:"keyDown", key:name, code:name === " " ? "Space" : name, windowsVirtualKeyCode:code, text:name === "Enter" ? "\r" : name === " " ? " " : undefined});
        await send("Input.dispatchKeyEvent", {type:"keyUp", key:name, code:name === " " ? "Space" : name, windowsVirtualKeyCode:code});
        await sleep(150);
      };
      // Clicks the first visible element of a selector (true when there was one), as a person would.
      const press = (selector) => evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(selector)})]
        .find((node) => node.getClientRects().length > 0); if (!el) return false; el.click(); return true; })()`);
      const shot = async (file) => {
        const result = await send("Page.captureScreenshot", {format:"png"});
        const { writeFileSync, mkdirSync } = await import("node:fs");
        const { dirname } = await import("node:path");
        mkdirSync(dirname(file), {recursive:true});
        writeFileSync(file, Buffer.from(result.data, "base64"));
      };
      const AUDIT = __AUDIT__;
      const audit = async (options = {}) => {   // the page may be mid-navigation for a moment: ask again
        for (let i = 0; i < 40; i++) {
          const result = await evaluate(`(${AUDIT})(${JSON.stringify(options)})`);
          if (result && typeof result === "object") return result;
          await new Promise(resolve => setTimeout(resolve, 150));
        }
        throw new Error("the page gave no audit");
      };
"""

# Runs in the page. Reports, for what is visible: controls with no accessible name, controls shorter than 44 px, and overflow.
AUDIT_JS = r"""(options) => {
  // Inside a <details> that is shut (and not in its <summary>) a control cannot be reached.
  const folded = (el) => { for (let n = el.parentElement; n; n = n.parentElement) if (n.localName === "details" && !n.open && !el.closest("summary") ) return true; return false; };
  const shown = (el) => {
    if (!el.getClientRects().length) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none" && !el.closest("[hidden], [aria-hidden=true], [inert]") && !folded(el);
  };
  const text = (el) => (el.textContent || "").replace(/\s+/g, " ").trim();
  const nameOf = (el) => {
    const label = el.getAttribute("aria-label");
    if (label && label.trim()) return label.trim();
    const by = el.getAttribute("aria-labelledby");
    if (by) { const joined = by.split(/\s+/).map((id) => { const n = document.getElementById(id); return n ? text(n) : ""; }).join(" ").trim(); if (joined) return joined; }
    if (el.labels && el.labels.length) { const joined = [...el.labels].map(text).join(" ").trim(); if (joined) return joined; }
    if (el.localName === "input" && ["button", "submit", "reset"].includes(el.type) && el.value) return el.value;
    const img = el.querySelector("img[alt]:not([alt=''])"); if (img) return img.alt;
    const own = text(el); if (own) return own;
    const title = el.getAttribute("title"); if (title && title.trim()) return title.trim();
    return "";
  };
  const SELECTOR = 'button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=menuitem], [role=menuitemradio], [role=menuitemcheckbox], [role=tab], [role=switch], [role=checkbox], [role=radio], [role=option], [tabindex]:not([tabindex="-1"])';
  const scope = options.scope ? document.querySelector(options.scope) : document;
  const controls = [...scope.querySelectorAll(SELECTOR)].filter(shown);
  const describe = (el) => (el.localName + (el.id ? "#" + el.id : "") + (el.className && typeof el.className === "string" ? "." + el.className.trim().split(/\s+/).join(".") : "")
    + " «" + (nameOf(el) || text(el)).slice(0, 30) + "»");
  const noName = controls.filter((el) => !nameOf(el)).map(describe);
  // A help toggle is a 24 px circle whose touch target grows by its ::after inset (app.css); a link inside a sentence is exempt.
  const reach = (el) => { const r = el.getBoundingClientRect(); const grow = el.classList.contains("help-toggle") ? Math.max(0, -parseFloat(getComputedStyle(el, "::after").top) || 0) : 0;
    return {w: r.width + grow * 2, h: r.height + grow * 2}; };
  const inline = (el) => el.localName === "a" && !el.classList.contains("btn") && getComputedStyle(el).display === "inline"
    && Boolean(el.parentElement) && text(el.parentElement).length > text(el).length;   // a link inside a sentence
  const small = options.targets === false ? [] : controls.filter((el) => {
    if (inline(el)) return false;
    if (el.localName === "input" && ["checkbox", "radio"].includes(el.type)) { const box = el.closest("label"); return !(box && box.getBoundingClientRect().height >= 44); }
    return reach(el).h < 43.5;
  }).map((el) => describe(el) + " " + Math.round(reach(el).h) + "px");
  const doc = document.documentElement;
  const containers = [...document.querySelectorAll(options.containers || "main, .content, #app > *")].filter(shown)
    .filter((el) => el.scrollWidth > el.clientWidth + 0.5 && !["auto", "scroll"].includes(getComputedStyle(el).overflowX)).map(describe);
  const wide = [...document.querySelectorAll("body *")].filter(shown).filter((el) => {
    const r = el.getBoundingClientRect();
    return r.right > innerWidth + 0.5 && !el.closest("[hidden]") && !["auto", "scroll"].some((v) => { for (let p = el.parentElement; p; p = p.parentElement) if (getComputedStyle(p).overflowX === v) return true; return false; });
  }).slice(0, 8).map(describe);
  // Text colour against the first solid background behind each enabled control with its own text (hex, for contrast() of
  // tests/test_gui2_components.py). A colour or background that is not solid is skipped, not guessed.
  const hex = (value) => {
    const found = value.match(/rgba?\(([^)]+)\)/); if (!found) return null;
    const part = found[1].split(/[ ,\/]+/).filter(Boolean).map(Number);
    if (part.length > 3 && part[3] < 1) return null;
    return "#" + part.slice(0, 3).map((n) => Math.round(n).toString(16).padStart(2, "0")).join("");
  };
  const behind = (el) => { for (let n = el; n; n = n.parentElement) { const c = hex(getComputedStyle(n).backgroundColor); if (c) return c; if (getComputedStyle(n).backgroundImage !== "none") return null; } return null; };
  const colours = controls.filter((el) => !el.disabled && el.getAttribute("aria-disabled") !== "true" && [...el.childNodes].some((n) => n.nodeType === 3 && n.data.trim()))
    .map((el) => ({name: describe(el), fg: hex(getComputedStyle(el).color), bg: behind(el)})).filter((c) => c.fg && c.bg);
  return {noName, small, count: controls.length, overflow: doc.scrollWidth - doc.clientWidth, containers, wide, colours};
}"""

# Lists the visible menu or dropdown triggers (aria-haspopup, or aria-expanded with aria-controls, not the «?» help toggles) and
# marks each one with data-ux-menu so the Edge side can open it with the keyboard.
TRIGGERS_JS = r"""(() => {
  const folded = (el) => { for (let n = el.parentElement; n; n = n.parentElement) if (n.localName === "details" && !n.open && !el.closest("summary")) return true; return false; };
  const shown = (el) => el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden" && !el.closest("[hidden], [aria-hidden=true], [inert]") && !folded(el);
  const popup = (el) => {
    if (el.classList.contains("help-toggle") || el.disabled || el.getAttribute("aria-disabled") === "true") return false;   // a disabled button opens nothing
    const haspopup = el.getAttribute("aria-haspopup");
    if (haspopup && haspopup !== "false") return true;
    const target = document.getElementById(el.getAttribute("aria-controls") || "");
    return el.hasAttribute("aria-expanded") && Boolean(target) && ["menu", "dialog", "listbox"].includes(target.getAttribute("role") || "") ;
  };
  const list = [...document.querySelectorAll("[aria-haspopup], [aria-expanded][aria-controls]")].filter(shown).filter(popup);
  list.forEach((el, i) => el.setAttribute("data-ux-menu", String(i)));
  return list.map((el) => (el.getAttribute("aria-label") || (el.textContent || "").trim().slice(0, 30) || el.className));
})()"""

# Menus: for each trigger, draw the screen again, focus the trigger, open it with Enter, check it opened, press Esc, and check it
# closed and the focus is back on it. `enter` is the screen's own steps (JS), run after the screen draws.
MENUS_BODY = r"""
      const menus = async (hash, width, lang, enter, presets, help) => {
        for (const [group, name] of Object.entries(presets)) await preset(group, name);
        await show(hash, width, lang, 844, help);
        await enter();
        const labels = await evaluate(__TRIGGERS__);
        const out = [];
        for (let i = 0; i < labels.length; i++) {
          if (i > 0) { await show(hash, width, lang, 844, help); await enter(); await evaluate(__TRIGGERS__); }
          const pick = `document.querySelector('[data-ux-menu="${i}"]')`;
          const before = await evaluate(`${pick}.getAttribute("aria-expanded") === "true"`);   // the screen's own steps may have opened it
          if (!before) await evaluate(`${pick}.scrollIntoView({block:"center"}); ${pick}.focus()`);
          if (!before) { await key("Enter"); await sleep(300); }
          const opened = before || await evaluate(`(() => { const el = ${pick}; return el.getAttribute("aria-expanded") === "true" ||
            Boolean(document.querySelector("dialog[open], [role=dialog]:not([hidden]), [role=menu]:not([hidden]), .open")); })()`);
          // A menu with a second level (the app's models) goes back one level per Esc: press up to three times until it is shut.
          for (let press = 0; press < 3; press++) {
            await key("Escape");
            await sleep(300);
            if (await evaluate(`${pick}.getAttribute("aria-expanded") !== "true" && !document.querySelector("dialog[open]")`)) break;
          }
          // An item of a menu hides with it: the focus goes back to the button that opened that menu.
          const after = await evaluate(`(() => { const el = ${pick}; const menu = el.closest("[role=menu]");
            const owner = menu ? document.querySelector('[aria-controls="' + menu.id + '"]') : el;
            return {closed: el.getAttribute("aria-expanded") !== "true" && !(owner && owner.getAttribute("aria-expanded") === "true"),
              focusBack: document.activeElement === owner}; })()`);
          out.push({label: labels[i], opened, ...after});
        }
        return out;
      };
"""


def edge_args(tmp_path, base: str) -> list[str]:
    # EDGE_BOOT reads four arguments (two style sheets, Edge, a profile); the fake server's address is the fifth.
    return [str(STATIC_DIR / "app.css"), str(STATIC_DIR / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile"), base]


def run_app(body: str, tmp_path, data: dict | None = None, timeout: int = 240):
    """Runs `body` (after APP_JS and MENUS_BODY) against the fake GUI in Edge and returns the `cases` list it filled."""
    script = (EDGE_BOOT + APP_JS.replace("__AUDIT__", json.dumps(AUDIT_JS))
              + MENUS_BODY.replace("__TRIGGERS__", json.dumps(TRIGGERS_JS)) + body + EDGE_END)
    with FakeGui(data) as gui:
        result = subprocess.run([NODE, "--input-type=module", "-e", script, *edge_args(tmp_path, gui.base)],
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


# --- the screens of each wave ---------------------------------------------------------------------------------------------

OPEN_SIDEBAR = 'await press("[aria-controls=sidebar][aria-expanded=false]"); await sleep(400);'   # a phone's drawer; nothing on a desktop
OPEN_HELP_MENU = 'await press(".help-menu-btn"); await sleep(300);'
OPEN_PICKER = 'await press(".ns-auto-trigger"); await sleep(400);'
CARD_SCOPE = ".ns-composer-shell"
OPEN_FOLDS = 'await evaluate(`document.querySelectorAll("details").forEach((el) => { el.open = true; })`); await sleep(300);'   # what is folded away
# Opens the «?» of «New chat here» and of «⋯» on the project page (their hints show beside their buttons).
OPEN_PROJECT_HELPS = """await evaluate(`document.querySelectorAll(".project-page-head .help-toggle").forEach((el) => el.click())`); await sleep(300);"""


class Screen:
    """One screen of a wave: its name (for the files), its address, the steps that bring it to the state to review (JS run in
    Node after the screen draws), the part of the page to audit (the whole page when `scope` is empty) and the fake answers it
    needs (`preset`: group -> name, see PRESETS)."""

    def __init__(self, name: str, hash: str, enter: str = "", scope: str = "", preset: dict | None = None, help: bool = False,
                 extra: str = ""):
        self.name, self.hash, self.enter, self.scope, self.help, self.extra = name, hash, enter, scope, help, extra
        self.preset = {"start": "pending", "chat": "submitted", **(preset or {})}


WAVES: dict[int, list[Screen]] = {
    1: [
        Screen("sidebar", "new", OPEN_SIDEBAR),
        Screen("footer", "new", OPEN_SIDEBAR, scope=".side-footer"),
        Screen("help-menu", "new", OPEN_SIDEBAR + OPEN_HELP_MENU),
        Screen("settings", "customize"),
        Screen("pending", "pending"),
    ],
    2: [
        # UX-T09 criterion 6: the home has at most one primary button (the send one); counted with tests/test_ux_t05.py.
        Screen("home", "new", preset={"start": "done"}, extra=primary_buttons("#main-content")),
        Screen("home-recent-open", "new", OPEN_FOLDS, preset={"start": "done"}),
        Screen("first-steps", "new"),
        Screen("composer-box", "new", scope=CARD_SCOPE),
        Screen("composer-box-help", "new", scope=CARD_SCOPE, help=True),
        Screen("picker", "new", OPEN_PICKER),
        Screen("chat", f"new/exec/{TASK_ID}"),
    ],
    3: [
        Screen("history", "sessions"),
        Screen("project-page", "folder/f-alpha"),
        Screen("project-page-help", "folder/f-alpha", help=True),
        Screen("project-page-help-open", "folder/f-alpha", OPEN_PROJECT_HELPS, help=True),
    ],
    4: [
        Screen("apps", "apps"),
        Screen("usage", "usage"),
        Screen("offices", "offices"),
        Screen("offices-open", "offices", OPEN_FOLDS),
        Screen("floor-plan", "floor_plan/bakery"),
    ],
    5: [
        Screen("chat-follow-up", f"new/exec/{TASK_ID}", preset={"chat": "submitted"}),
        Screen("chat-live-step", f"new/exec/{TASK_ID}", preset={"chat": "running"}),
    ],
}


def screens_js(screens: list[Screen], widths, langs, menus: bool = True, shots: str = "") -> str:
    """The Edge body that goes through each screen at each width and language: it audits it and, at phone width, opens each of
    its menus with Esc. With `shots` (a folder) it saves a PNG of each one, named <screen>-<width>-<lang>.png, instead."""
    spec = [{"name": s.name, "hash": s.hash, "scope": s.scope, "preset": s.preset, "help": s.help, "extra": s.extra} for s in screens]
    steps = " ".join(f"if (screen.name === {json.dumps(s.name)}) {{ {s.enter} }}" for s in screens if s.enter)
    last = (f'await shot({json.dumps(shots)} + "/" + screen.name + "-" + width + "-" + lang + ".png"); cases.push(screen.name);' if shots else f"""
        let result = await audit({{scope: screen.scope, targets: width <= 600}});
        for (let again = 0; again < 40 && result.count === 0; again++) {{ await sleep(150); result = await audit({{scope: screen.scope, targets: width <= 600}}); }}
        // A control caught in the middle of a layout (a pill that is still filling its text) is measured again once the
        // page settles; a target that is really small stays small and still fails.
        for (let again = 0; again < 3 && result.small && result.small.length; again++) {{ await sleep(400); result = await audit({{scope: screen.scope, targets: width <= 600}}); }}
        const menuResult = {str(menus).lower()} && width <= 600 ? await menus(screen.hash, width, lang, enter, screen.preset, screen.help) : [];
        const extra = screen.extra ? await evaluate(screen.extra) : null;
        cases.push({{screen: screen.name, lang, width, ...result, menus: menuResult, extra}});""")
    return f"""
      for (const screen of {json.dumps(spec)}) for (const lang of {json.dumps(list(langs))}) for (const width of {json.dumps(list(widths))}) {{
        const enter = async () => {{ {steps} }};
        for (const [group, name] of Object.entries(screen.preset)) await preset(group, name);
        await show(screen.hash, width, lang, width > 600 ? 900 : 844, screen.help);
        await enter();
        {last}
      }}
"""


# --- the checks ---------------------------------------------------------------------------------------------------------------

MIN_CONTRAST = 4.5


def problems(cases: list[dict], skip_small=lambda entry: False, skip_menu=lambda case, menu: False) -> list[str]:
    """What the audit found, as one line each: a screen that drew nothing, a control with no accessible name, sideways overflow,
    a control under 44 px at 390 px, text with too little contrast, and a menu that does not close with Esc and give the focus
    back to the control that opened it."""
    out = []
    for case in cases:
        where = f"{case['screen']} {case['lang']} {case['width']}px"
        if case["count"] == 0:
            out.append(f"{where}: nothing was drawn")
        out += [f"{where}: no accessible name: {entry}" for entry in case["noName"]]
        if case["overflow"] > 0 or case["containers"] or case["wide"]:
            out.append(f"{where}: sideways overflow {case['overflow']} px {case['containers']} {case['wide']}")
        out += [f"{where}: under {TARGET} px: {entry}" for entry in case["small"] if not skip_small(entry)]
        out += [f"{where}: contrast {contrast(item['fg'], item['bg']):.2f}: {item['name']}" for item in case["colours"]
                if contrast(item["fg"], item["bg"]) < MIN_CONTRAST]
        for menu in case["menus"]:
            if skip_menu(case, menu):
                continue
            if not (menu.get("opened") and menu.get("closed") and menu.get("focusBack")):
                out.append(f"{where}: menu «{menu.get('label')}» opened={menu.get('opened')} closed by Esc={menu.get('closed')} "
                           f"focus back={menu.get('focusBack')}")
    return out


@pytest.fixture(scope="module")
def wave_cases(tmp_path_factory):
    """Draws the screens of a wave once per test file: both widths, both languages, the menus at 390 px."""
    cache: dict[int, list[dict]] = {}

    def go(wave: int) -> list[dict]:
        if wave not in cache:
            cache[wave] = run_app(screens_js(WAVES[wave], (PHONE, DESKTOP), LANGS), tmp_path_factory.mktemp(f"wave{wave}"), timeout=900)
        return cache[wave]
    return go


def screens_seen(cases: list[dict], wave: int) -> None:
    assert {case["screen"] for case in cases} == {screen.name for screen in WAVES[wave]}
    assert len(cases) == len(WAVES[wave]) * len(LANGS) * 2


@needs_node
@needs_edge
def test_wave_1_sidebar_footer_help_menu_settings_and_pending_are_accessible_at_390_px(wave_cases):
    cases = wave_cases(1)
    screens_seen(cases, 1)
    assert problems(cases) == []
    # the «?» menu is one of the menus checked above: it must have been found and opened
    assert any(menu["label"] and menu["opened"] for case in cases if case["screen"] == "help-menu" for menu in case["menus"])


@needs_node
@needs_edge
def test_wave_2_home_first_steps_box_picker_and_chat_are_accessible_at_390_px(wave_cases):
    cases = wave_cases(2)
    screens_seen(cases, 2)
    assert problems(cases) == []
    homes = [case for case in cases if case["screen"] == "home"]
    assert homes and all(case["extra"] <= 1 for case in homes), [case["extra"] for case in homes]   # UX-T09 criterion 6
    assert any(menu["opened"] for case in cases if case["screen"] == "picker" for menu in case["menus"])


@needs_node
@needs_edge
def test_wave_3_history_and_project_page_are_accessible_at_390_px(wave_cases):
    cases = wave_cases(3)
    screens_seen(cases, 3)
    assert problems(cases) == []
    # the «⋯» menu of the project page opens and Esc closes it and gives the focus back
    assert any(menu["label"] and menu["opened"] and menu["closed"] and menu["focusBack"]
               for case in cases if case["screen"] == "project-page" for menu in case["menus"])


@needs_node
@needs_edge
def test_wave_4_apps_usage_offices_and_floor_plan_are_accessible_at_390_px(wave_cases):
    cases = wave_cases(4)
    screens_seen(cases, 4)
    assert problems(cases, skip_small=FLOOR_PLAN_NODE.match) == []


@needs_node
@needs_edge
@pytest.mark.xfail(strict=True, reason="Finding F1: the floor plan's nodes are SVG groups 18 to 28 px high at 390 px; a 44 px target needs "
                                       "a redesign of the plan (a list of its agents or a bigger scale), not a small fix")
def test_wave_4_floor_plan_nodes_are_44_px_high_at_390_px(wave_cases):
    cases = [case for case in wave_cases(4) if case["screen"] == "floor-plan"]
    assert [entry for case in cases for entry in case["small"]] == []


@needs_node
@needs_edge
def test_wave_5_chat_with_follow_up_and_the_live_step_are_accessible_at_390_px(wave_cases):
    cases = wave_cases(5)
    screens_seen(cases, 5)
    assert problems(cases) == []


FLOOR_PLAN_NODE = re.compile(r"^g ")   # the SVG nodes of the plan: see finding F1

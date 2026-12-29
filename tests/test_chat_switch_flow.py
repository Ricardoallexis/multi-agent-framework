# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T66: changing the app of a chat, whole: the real page in Edge, the real GUI server and fake apps.

Each journey is what a person does, from the finished chat to the answer of the new app, and it ends with the same two
questions: how many times the new app was called and with what text, and what changed in the old chat. A journey has its own
server, its own files and its own browser profile; only the Edge process is shared. No real app is started, no quota is spent
and every value is invented. Nothing waits for a fixed time: every wait is for a condition, with a limit."""
from __future__ import annotations

import base64
import json
import queue
import re
import shutil
import struct
import subprocess
import threading
import time
import zlib
from pathlib import Path

import pytest

from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge
from multiagent.services.chat_context import STOP_WAITING_CAUSE
from test_executor_services import codex_out
from test_gui_executor_launch import launch_body, post_launch, register_folder
from test_orq_t71b import AUTHOR_MODEL, world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import LAUNCH_FLOOR, Script, agy, ask_chain, result  # noqa: F401
from tests.test_chat_switch import quota_wait
from tests.test_gui5_t68 import AUTHOR, live  # noqa: F401

NODE = shutil.which("node")
pytestmark = [needs_edge, pytest.mark.skipif(NODE is None, reason="node is not installed")]

AGY = ("antigravity_cli", "gemini-4-hydrogen", "high")
COPILOT = ("copilot_cli", "gpt-6-luna", "high")
SECRET = "sk-" + "A1b2C3d4" * 4            # invented, and put together here
WAIT = 30                                  # seconds: the limit of every wait, never its length

# One Edge for the file. It reads one order per line and answers one line; every page has its own context (cookies and storage).
DRIVER = EDGE_CLOSE_JS + r"""
  import { spawn } from "node:child_process";
  import { createServer } from "node:net";
  import { createInterface } from "node:readline";
  const [edge, profile] = process.argv.slice(1);
  const rest = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const port = await new Promise((resolve) => { const probe = createServer();
    probe.listen(0, "127.0.0.1", () => { const value = probe.address().port; probe.close(() => resolve(value)); }); });
  const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${port}`,
    "--remote-debugging-address=127.0.0.1", `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
  let ws;
  try {
    let ready;
    for (let tries = 0; tries < 600 && !ready; tries += 1) {
      try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await rest(100); }
    }
    if (!ready) throw new Error("Edge did not open its debugging port");
    ws = new WebSocket(ready.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error("the browser socket")); });
    let next = 0;
    const pending = new Map();
    const pages = new Map();
    const send = (method, params = {}, sessionId = undefined) => new Promise((resolve, reject) => { const id = ++next;
      pending.set(id, (message) => (message.error ? reject(new Error(`${method}: ${message.error.message}`)) : resolve(message.result)));
      ws.send(JSON.stringify({ id, method, params, sessionId })); });
    const events = {
      "Runtime.exceptionThrown": (page, { exceptionDetails: found }) => page.log.push(["exception", found.exception?.description || found.text, ""]),
      "Runtime.consoleAPICalled": (page, { type, args }) => { if (["error", "warning", "assert"].includes(type))
        page.log.push([type, args.map((item) => item.value ?? item.description ?? "").join(" "), ""]); },
      "Log.entryAdded": (page, { entry }) => { if (entry.level === "error") page.log.push([entry.source, entry.text, entry.url || ""]); },
      // The answer of a launch that started is lost on its way back: the server did its work and the page never hears it.
      "Fetch.requestPaused": (page, { requestId, responseStatusCode: status }) => { const lost = status === 200 || status === 202;
        if (lost) page.lost += 1;
        send(lost ? "Fetch.failRequest" : "Fetch.continueRequest", { requestId, ...(lost ? { errorReason: "ConnectionReset" } : {}) }, page.id).catch(() => {}); },
    };
    ws.onmessage = ({ data }) => { const message = JSON.parse(data);
      if (message.id) { pending.get(message.id)?.(message); pending.delete(message.id); }
      else if (pages.has(message.sessionId)) events[message.method]?.(pages.get(message.sessionId), message.params); };
    const evaluate = async (page, expression) => { const answer = await send("Runtime.evaluate", { expression, returnByValue: true }, page);
      if (answer.exceptionDetails) throw new Error(answer.exceptionDetails.exception?.description || answer.exceptionDetails.text);
      return answer.result.value; };
    const orders = {
      open: async ({ scripts }) => { const { browserContextId } = await send("Target.createBrowserContext");
        const { targetId } = await send("Target.createTarget", { url: "about:blank", browserContextId });
        const { sessionId } = await send("Target.attachToTarget", { targetId, flatten: true });
        pages.set(sessionId, { id: sessionId, context: browserContextId, log: [], lost: 0 });
        for (const area of ["Page", "Runtime", "Log"]) await send(area + ".enable", {}, sessionId);
        for (const source of scripts) await send("Page.addScriptToEvaluateOnNewDocument", { source }, sessionId);
        return sessionId; },
      cdp: ({ page, method, params }) => send(method, params, page),
      evaluate: ({ page, expression }) => evaluate(page, expression),
      until: async ({ page, expression, seconds }) => { const end = Date.now() + seconds * 1000;
        for (;;) {
          // A page that is loading has no helpers yet: that is one more thing to wait for.
          const found = await evaluate(page, `typeof person === "undefined" ? null : (${expression})`);
          if (found) return found;
          if (Date.now() > end) throw new Error("Timed out: " + expression + "\n" + await evaluate(page, "location.hash + '\\n' + document.body.innerText"));
          await rest(40);
        } },
      seen: ({ page }) => ({ log: pages.get(page).log, lost: pages.get(page).lost }),
      close: async ({ page }) => { await send("Target.disposeBrowserContext", { browserContextId: pages.get(page).context }); pages.delete(page); return true; },
    };
    console.log(JSON.stringify({ value: "ready" }));
    for await (const line of createInterface({ input: process.stdin })) {
      const { order, ...rest_ } = JSON.parse(line);
      let answer;
      try { answer = { value: (await orders[order](rest_)) ?? null }; } catch (failure) { answer = { error: failure.message }; }
      console.log(JSON.stringify(answer));
    }
  } finally { ws?.close(); await closeEdge(browser, port); }
"""

# What a person can do on the page: see what is drawn, press only what is on, in sight and not covered, and write in a field.
PERSON = r"""
  window.person = {
    shown: (node) => Boolean(node) && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden",
    text: (selector) => { const node = document.querySelector(selector); return node ? node.innerText.trim() : null; },
    all: (selector) => [...document.querySelectorAll(selector)].filter(person.shown).map((node) => node.innerText.trim()),
    button: (scope, name) => [...document.querySelectorAll(scope + " button, " + scope + " a.btn")].find((node) => person.shown(node) && node.innerText.trim() === name),
    press: (node) => { if (!person.shown(node) || node.disabled || node.closest("fieldset:disabled") || node.getAttribute("aria-disabled") === "true") return false;
      const target = node.matches("input") ? node.closest("label") || node : node;
      target.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      const box = target.getBoundingClientRect();
      const on = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      if (!on || !(target.contains(on) || on.contains(target))) return false;
      node.focus({ preventScroll: true });
      node.click();
      return true; },
    ready: (selector) => { const field = document.querySelector(selector); if (!person.shown(field) || field.disabled || field.readOnly) return false;
      field.focus(); field.select(); return document.activeElement === field; },
    words: (node) => { const copy = node.cloneNode(true); copy.querySelectorAll(".sr-only").forEach((item) => item.remove()); return copy.textContent.trim(); },
    said: () => [...document.querySelectorAll(".ns-thread .ns-user")].map(person.words),
  };
"""


class Edge:
    """The browser of the file. A page is a ``Page``; ``ask`` is one order and its answer."""

    def __init__(self, profile: Path):
        self.process = subprocess.Popen([NODE, "--input-type=module", "-e", DRIVER, str(EDGE), str(profile)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.lines: queue.Queue = queue.Queue()
        self.errors: list[str] = []
        threading.Thread(target=lambda: [self.lines.put(line) for line in self.process.stdout] + [self.lines.put("")], daemon=True).start()
        threading.Thread(target=lambda: self.errors.extend(self.process.stderr), daemon=True).start()
        self._answer()

    def _answer(self):
        line = self.lines.get(timeout=WAIT * 2)
        assert line, "the browser ended: " + "".join(self.errors)
        answer = json.loads(line)
        assert "error" not in answer, answer["error"]
        return answer["value"]

    def ask(self, order: str, **values):
        self.process.stdin.write(json.dumps({"order": order, **values}) + "\n")
        self.process.stdin.flush()
        return self._answer()

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(20)
        except subprocess.TimeoutExpired:
            self.process.kill()


@pytest.fixture(scope="module")
def edge(tmp_path_factory):
    browser = Edge(tmp_path_factory.mktemp("edge") / "profile")
    yield browser
    browser.close()


class Page:
    """The GUI open in its own browser profile, and what a person does in it."""

    def __init__(self, edge: Edge, server, lang: str):
        self.edge = edge
        language = "localStorage.setItem('multiagent.gui.language', " + json.dumps(lang) + ")"
        self.id = edge.ask("open", scripts=["try { " + language + " } catch (_) { /* about:blank */ }", PERSON])
        self.address = f"http://127.0.0.1:{server.port}/gui/#token={server.world.token}&approval={server.code}"

    def start(self) -> Page:
        """Opens the GUI and waits for its list of chats: simple and advanced mode start on different screens."""
        self.look(1280, 800, "light")
        self.cdp("Page.navigate", url=self.address)
        self.until("person.shown(document.querySelector('.side-item')) && !location.hash.includes('token')")
        return self

    def cdp(self, method: str, **params):
        return self.edge.ask("cdp", page=self.id, method=method, params=params)

    def until(self, expression: str, seconds: int = WAIT):
        return self.edge.ask("until", page=self.id, expression=expression, seconds=seconds)

    def get(self, expression: str):
        return self.edge.ask("evaluate", page=self.id, expression=expression)

    def look(self, width: int, height: int, scheme: str):
        self.cdp("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=width < 600)
        self.cdp("Emulation.setEmulatedMedia", features=[{"name": "prefers-color-scheme", "value": scheme}])

    def press(self, selector: str):
        self.until(f"person.press(document.querySelector({json.dumps(selector)}))")

    def button(self, scope: str, name: str):
        self.until(f"person.press(person.button({json.dumps(scope)}, {json.dumps(name)}))")

    def write(self, selector: str, text: str):
        self.until(f"person.ready({json.dumps(selector)})")
        self.cdp("Input.insertText", text=text)
        self.until(f"document.querySelector({json.dumps(selector)}).value === {json.dumps(text)}")

    def enter(self):
        for kind in ("keyDown", "keyUp"):
            self.cdp("Input.dispatchKeyEvent", type=kind, key="Enter", code="Enter", windowsVirtualKeyCode=13,
                     **({"text": "\r"} if kind == "keyDown" else {}))

    def chat(self, task_id: str):
        """Opens a chat by its address, as a link of the list does, until its pill names what it runs: a model, or the app when it runs its own."""
        self.get("location.hash = " + json.dumps("#new/exec/" + task_id))
        self.until("person.shown(document.querySelector('.ns-executor-response')) && /^(gpt-|gemini-|Claude)/.test(person.text('#ns-executor-trigger') || '')")

    def choose(self, executor_id: str, model: str, effort: str):
        """The pill, the app and its model: the menu closes, the card opens and has read the chat. The level is chosen in the card."""
        self.press("#ns-executor-trigger")
        row = f'[data-executor="{executor_id}"]'
        self.until(f"person.shown(document.querySelector({json.dumps(row)})) && document.querySelector({json.dumps(row)}).getAttribute('aria-expanded')")
        if self.get(f"document.querySelector({json.dumps(row)}).getAttribute('aria-expanded')") != "true":     # the chat's own app is already open
            self.press(row)
        self.press(f'input[data-kind="model"][data-value="{model}"]')
        self.until("document.querySelector('.ns-switch-card')?.getAttribute('aria-busy') === 'false' && document.querySelector('input[name=ns-switch-context]')"
                   " && !person.shown(document.querySelector('#ns-executor-popover'))")
        level = f'#ns-switch-effort input[data-value="{effort}"]'
        self.press(level)
        self.until(f"document.querySelector({json.dumps(level)}).checked && document.querySelectorAll('#ns-switch-effort input:checked').length === 1")

    def marked(self, name: str) -> str | None:
        return self.get(f"document.querySelector('input[name={name}]:checked')?.value ?? null")

    def exact(self) -> list[str]:
        """«This is what it will receive», to the last character: the message and, when there is one, the context sent apart."""
        return self.get("[...document.querySelectorAll('.ns-switch-exact')].map((node) => node.textContent)")

    def send(self) -> str:
        """The card's button; returns the id of the chat it opens."""
        before = self.get("location.hash")
        self.press(".ns-switch-actions button")
        return self.until(f"location.hash.startsWith('#new/exec/gui-executor-') && location.hash !== {json.dumps(before)}"
                          " && location.hash").rsplit("/", 1)[1]

    def seen(self) -> dict:
        return self.edge.ask("seen", page=self.id)

    def problems(self) -> list:
        """What the console says, without the two answers the page asks for: the click of a launch (409) and a new chat that is
        not there yet (404)."""
        asked = re.compile(r"status of 409 .*\|.*/gui/api/executors/launch(/[^/]+/review)?$|status of 404 .*\|.*/launch/gui-executor-[0-9a-f]{32}$")
        return [entry for entry in self.seen()["log"] if not (entry[0] == "network" and asked.search("|".join(entry[1:])))]


@pytest.fixture
def person(edge):
    """Opens the GUI of a server as a person, and closes its pages before the server stops."""
    pages: list[Page] = []

    def start(server, lang: str = "en") -> Page:
        pages.append(Page(edge, server, lang))
        return pages[-1].start()

    yield start
    for page in pages:
        edge.ask("close", page=page.id)


class Old:
    """The old chat, photographed before the switch."""

    def __init__(self, world, task_id: str):  # noqa: F811
        self.world, self.id = world, task_id
        self.task, self.count = self.read(), len(self.events())

    def read(self) -> dict:
        return self.world.services.tasks.get_task(self.id)

    def events(self) -> list[str]:
        return [event["type"] for event in self.world.services.tasks.store.events(limit=5000) if event["task_id"] == self.id]

    def new_events(self) -> list[str]:
        return self.events()[self.count:]

    def unchanged(self, *events: str):
        """The same state and revision, not accepted, and no event but these."""
        now = self.read()
        assert now == self.task and now["state"] not in ("accepted", "integrated", "cancelled"), now
        assert self.new_events() == list(events)


def prompts(world, executor_id: str) -> list[str]:  # noqa: F811
    """What each call of an app received. Copilot reads a file that is gone after the call: only its calls are counted here."""
    if executor_id == "antigravity_cli":
        return [call["prompt_text"] for call in world.fake_agy.runs()]
    return [call["stdin"] for call in world.fake_cli.calls(executor_id.split("_")[0])]


def envelope(prompt: str) -> dict:
    """The task envelope in what an app received."""
    for start in re.finditer(r"\{", prompt):
        try:
            found, _ = json.JSONDecoder().raw_decode(prompt, start.start())
        except ValueError:
            continue
        if isinstance(found, dict) and "objective" in found:
            return found
    raise AssertionError("no task envelope in: " + prompt[:400])


def objective(prompt: str) -> str:
    """The person's text in what an app received."""
    return envelope(prompt)["objective"]


def received(prompt: str) -> list[str]:
    """The two texts of a switch in what an app received, as ``Page.exact`` gives them: the message and the context, whole."""
    found = envelope(prompt)
    assert found["previous_chat"]["complete"] is True
    return [found["objective"], found["previous_chat"]["text"]]


def poll(condition, label: str):
    """Waits for something of the server's side."""
    end = time.monotonic() + WAIT
    while not (found := condition()):
        assert time.monotonic() < end, "timed out: " + label
        time.sleep(0.02)
    return found


def with_copilot(server):
    """Copilot can be chosen: its quota was read from its own cache (tests/test_connections.py)."""
    read = server.world.services.usage.plans

    def plans():
        found = read()
        found["apps"].append({"app": "copilot", "status": "ok", "windows": [{"window": "monthly", "used_percent": 10, "resets_at": None}],
                              "source": {"kind": "copilot_cache", "observed_at": found["generated_at"]}})
        return found

    server.world.services.usage.plans = plans
    return server


def answered(page: Page, new_id: str):
    """The new chat is on the screen with the answer of its app."""
    page.until(f"location.hash === {json.dumps('#new/exec/' + new_id)} && person.shown(document.querySelector('.ns-thread .ns-executor-response'))"
               " && !document.querySelector('.ns-switch-card')")


def launched_with(world, task_id: str) -> tuple:  # noqa: F811
    """The app, the model and the level of the last launch of a task, as the server recorded them."""
    last = world.services.executors.status(task_id)["task"]["routings"][-1]
    return last["executor_id"], last["model"], last["effort"]


def links_of(world, task_id: str) -> list[dict]:  # noqa: F811
    rows = world.client.get("/gui/api/executors/launch-links", headers=world.auth).json()["links"]
    return [row for row in rows if row["old_task_id"] == task_id]


# --- 1 to 3: a summary, the whole conversation, nothing ----------------------------------------------------------------

SCREENS = [(width, height, scheme) for width, height in ((1280, 800), (390, 844)) for scheme in ("light", "dark")]


def colors(png: bytes) -> int:
    """How many different values a picture has: one flat color is an empty picture."""
    data, at = b"", 8
    while at < len(png):
        size, kind = struct.unpack(">I4s", png[at:at + 8])
        data += png[at + 8:at + 8 + size] if kind == b"IDAT" else b""
        at += size + 12
    return len(set(zlib.decompress(data)))


def picture(page: Page, folder: Path, name: str, selector: str, targets: str):
    """The page in its two sizes and two schemes: it fits, what is pressed is 44 px or more, and there is a picture of each."""
    for width, height, scheme in SCREENS:
        page.look(width, height, scheme)
        page.until(f"innerWidth === {width} && matchMedia('(prefers-color-scheme: dark)').matches === {json.dumps(scheme == 'dark')}")
        page.until("!document.getAnimations().some((item) => item instanceof CSSTransition)")      # the list of chats slides away
        page.get(f"document.querySelector({json.dumps(selector)}).scrollIntoView({{ block: 'start', behavior: 'instant' }})")
        measure = f"""(() => {{ const nodes = [...document.querySelectorAll({json.dumps(targets)})].filter(person.shown);
          return {{ over: document.documentElement.scrollWidth - innerWidth, count: nodes.length,
            small: nodes.map((node) => [node.className || node.localName, node.getBoundingClientRect().height, node.getBoundingClientRect().width])
              .filter(([, high, wide]) => high < 44 || wide < 44) }}; }})()"""
        seen = page.get(measure)
        assert seen["count"] > 0 and seen["over"] <= 0 and seen["small"] == [], (name, width, scheme, seen)
        png = base64.b64decode(page.cdp("Page.captureScreenshot", format="png")["data"])
        (folder / f"{name}-{width}-{scheme}.png").write_bytes(png)
        assert struct.unpack(">II", png[16:24]) == (width, height) and colors(png) > 16, (name, width, scheme)
    page.look(*SCREENS[0])


CARD = "#ns-executor-trigger, .ns-switch-option, #ns-switch-effort label, .ns-switch-card button.btn, .ns-switch-card textarea"
LINKED = "#ns-executor-trigger, .ns-before summary, .ns-before a.btn, .ns-switch-mark button.btn"


def test_1_a_summary_corrected_before_sending_is_what_the_new_app_receives(agy, live, person, tmp_path):  # noqa: F811
    message, summary = "Termina el pie \U0001f600\n\n---\ny la cabecera", "Mi propio resumen.\n---\nFalta el pie \U0001f600."
    server = live()
    old = Old(agy, AUTHOR)
    page = person(server, "es")
    page.chat(AUTHOR)
    page.choose(*AGY)
    page.press("input[name=ns-switch-context][value=summary]")
    assert "Summarize the current project." in page.get("document.querySelector('#ns-switch-preview').value")
    page.write("#ns-switch-preview", summary)
    page.write("#ns-switch-message", message)
    exact = page.exact()
    assert exact == [message, summary]
    picture(page, tmp_path, "card", ".ns-switch-card", CARD)
    assert prompts(agy, AGY[0]) == [] and old.new_events() == []                 # nothing leaves before the button

    new = page.send()
    answered(page, new)
    assert [received(text) for text in prompts(agy, AGY[0])] == [exact]
    assert launched_with(agy, new) == (AGY[0], "gemini-4-hydrogen-high", None)    # agy has the level in the id of the model
    old.unchanged()

    assert page.get("person.said()") == [message]                                # the bubble has only the person's words
    turns = page.until("person.text('.ns-before summary')")
    assert turns == "Antes, con Codex · 2 mensajes"
    assert page.until("person.text('.ns-switch-mark-title')") == "Ahora sigue Antigravity (agy) · recibió un resumen"
    page.press(".ns-before summary")
    page.until("document.querySelectorAll('.ns-before .ns-msg').length === 2")
    assert page.get("[...document.querySelectorAll('.ns-before .ns-msg')].map(person.words)") == ["Summarize the current project.", "Did the work."]
    page.button(".ns-switch-mark", "Ver lo que se envió")
    assert page.until("person.shown(document.querySelector('.ns-switch-sent')) && document.querySelector('.ns-switch-sent').textContent") == summary
    # In the list, the old row hangs from the new one and is no row of its own.
    rows = page.until(f"""(() => {{ const below = document.querySelector('.side-child-link[href="#new/exec/{AUTHOR}"]');
      const row = below?.closest('.side-sub')?.parentElement;
      return row && {{ below: below.querySelector('.side-child-text').innerText.trim(), above: row.querySelector('.side-item')?.getAttribute('href'),
        own: document.querySelectorAll('.side-item[href="#new/exec/{AUTHOR}"]').length }}; }})()""")
    assert rows == {"below": "Antes: Summarize the current project.", "above": "#new/exec/" + new, "own": 0}
    picture(page, tmp_path, "linked", ".ns-before", LINKED)
    assert len(list(tmp_path.glob("*.png"))) == 8
    assert page.problems() == []


def test_2_in_a_short_chat_the_whole_conversation_is_the_marked_option(agy, live, person):  # noqa: F811
    agy.services.gui_settings.set_mode("advanced")
    server = live()
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*AGY)
    assert page.marked("ns-switch-context") == "full"
    page.write("#ns-switch-message", "Finish the footer")
    exact = page.exact()
    assert exact == ["Finish the footer", "Person: Summarize the current project.\n\nCodex: Did the work."]
    new = page.send()
    answered(page, new)
    assert [received(text) for text in prompts(agy, AGY[0])] == [exact]
    old.unchanged()
    assert page.until("person.text('.ns-switch-mark-title')") == "Now Antigravity (agy) continues · received the full conversation"
    assert page.problems() == []


def test_3_nothing_sends_only_the_message_and_keeps_the_folder(agy, live, person, tmp_path):  # noqa: F811
    server = live()
    project = tmp_path / "site"
    folder = register_folder(agy, project)
    task_id = post_launch(agy, launch_body("codex_cli", model=AUTHOR_MODEL, folder_id=folder)).json()["task_id"]
    old = Old(agy, task_id)
    page = person(server)
    page.chat(task_id)
    page.choose(*AGY)
    page.press("input[name=ns-switch-context][value=none]")
    page.write("#ns-switch-message", "Finish the footer")
    assert page.exact() == ["Finish the footer"] and "site" in page.get("person.text('.ns-switch-folder')")
    new = page.send()
    answered(page, new)
    assert [objective(text) for text in prompts(agy, AGY[0])] == ["Finish the footer"]
    assert [Path(call["cwd"]).resolve() for call in agy.fake_agy.runs()] == [project.resolve()]
    assert Path(agy.fake_cli.calls("codex")[-1]["cwd"]).resolve() == project.resolve()
    old.unchanged("chat.continued")
    page.until("person.shown(document.querySelector('.ns-switch-mark-title'))")
    assert page.get("person.button('.ns-switch-mark', 'See what was sent') ?? null") is None
    assert page.problems() == []


# --- 4: /clear -------------------------------------------------------------------------------------------------------

def test_4_clear_calls_nobody_and_the_next_message_starts_the_same_app_with_no_link(agy, live, person):  # noqa: F811
    server = live()
    old = Old(agy, AUTHOR)
    before = len(prompts(agy, "codex_cli"))
    page = person(server)
    page.chat(AUTHOR)
    page.write("#ns-composer-input", "/clear")
    page.enter()
    # The new screen is ready when it has put the cursor in its box; what is written there before stays too (GUI5-T74).
    page.until("person.shown(document.querySelector('.ns-cleared-notice')) && location.hash === '#new'"
               " && document.activeElement === document.querySelector('#ns-composer-input')")
    assert page.get("document.querySelector('.ns-cleared-notice a').getAttribute('href')") == "#new/exec/" + AUTHOR
    assert len(prompts(agy, "codex_cli")) == before and prompts(agy, AGY[0]) == []
    page.write("#ns-composer-input", "Start with the header")
    page.until("!document.querySelector('.ns-send').disabled")
    page.enter()
    new = page.until("location.hash.startsWith('#new/exec/gui-executor-') && location.hash").rsplit("/", 1)[1]
    answered(page, new)
    assert new != AUTHOR and [objective(text) for text in prompts(agy, "codex_cli")[before:]] == ["Start with the header"]
    assert agy.services.executors.status(new)["task"]["routings"][-1]["model"] == AUTHOR_MODEL and prompts(agy, AGY[0]) == []
    old.unchanged()
    assert links_of(agy, AUTHOR) == [] and page.get("person.all('.ns-before, .ns-switch-mark')") == []
    assert page.problems() == []


# --- 5: the old app has no quota left -----------------------------------------------------------------------------------

def test_5_an_old_app_without_quota_stops_waiting_and_its_result_is_not_accepted(agy, live, person):  # noqa: F811
    server = live()
    quota_wait(agy)
    old = Old(agy, AUTHOR)
    assert old.task["state"] == "paused" and old.task["continuity"]["hold"]
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*AGY)
    assert page.marked("ns-switch-wait") == "wait_stop"                          # the marked answer, and the person leaves it
    page.write("#ns-switch-message", "Finish the footer")
    new = page.send()
    answered(page, new)
    assert len(prompts(agy, AGY[0])) == 1
    poll(lambda: old.read()["state"] == "cancelled", "the old chat stops waiting")
    now = old.read()
    assert not (now.get("continuity") or {}).get("hold")
    assert old.new_events() == ["task.cancelled"]                                # never accepted on the way
    causes = [event["cause"] for event in agy.services.tasks.store.events(limit=5000)
              if event["task_id"] == AUTHOR and event["type"] == "task.cancelled"]
    assert causes == [STOP_WAITING_CAUSE]
    page.until("person.text('.ns-switch-mark-wait') === 'The previous chat stopped waiting for its quota.'")
    assert page.problems() == []


# --- 6: a review of the old chat ------------------------------------------------------------------------------------------

def blocked(page: Page):
    """The pill explains the review and offers to stop it; no menu, no card."""
    page.press("#ns-executor-trigger")
    page.until("(person.text('.ns-chat-choice-note') || '').includes('A review is in progress.')")
    page.until("person.shown(person.button('.ns-chat-choice-note', 'Stop'))")
    assert page.get("person.all('#ns-executor-popover, .ns-switch-card')") == []


def stop_review(page: Page):
    page.button(".ns-chat-choice-note", "Stop")
    page.button(".ns-chat-choice-note", "Yes, stop")
    page.until("!document.querySelector('.ns-chat-choice-note') && document.querySelector('#ns-executor-trigger')?.getAttribute('aria-haspopup')")


def test_6a_a_review_in_progress_blocks_the_switch_and_offers_to_stop_it(agy, live, person, tmp_path):  # noqa: F811
    server = with_copilot(live())
    server.hold(tmp_path / "hold")
    review = threading.Thread(target=ask_chain, args=(agy, AUTHOR), daemon=True)
    review.start()
    poll(lambda: agy.fake_agy.runs(), "the reviewer works")
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    blocked(page)
    old.unchanged()
    stop_review(page)
    review.join(WAIT)
    assert not review.is_alive()
    assert old.new_events() == ["review_chain.stopped"]
    now = old.read()
    assert now["state"] == "submitted" and now["revision"] == old.task["revision"]
    page.press("#ns-executor-trigger")                                           # stopped: now the menu of apps opens
    page.until("person.shown(document.querySelector('[data-executor=\"copilot_cli\"]'))")
    assert prompts(agy, "copilot_cli") == [] and len(prompts(agy, AGY[0])) == 1 and links_of(agy, AUTHOR) == []
    assert page.problems() == []


def test_6b_the_same_review_once_it_ended_lets_the_chat_go_on(agy, live, person):  # noqa: F811
    server = with_copilot(live())
    assert ask_chain(agy, AUTHOR).status_code in (200, 202)
    assert agy.services.review_chain.status(AUTHOR)["step"] == "waiting_person"
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*COPILOT)
    page.write("#ns-switch-message", "Finish the footer")
    exact = page.exact()
    new = page.send()
    answered(page, new)
    assert len(prompts(agy, "copilot_cli")) == 1 and agy.services.tasks.get_task(new)["objective"] == exact[0]
    assert launched_with(agy, new) == COPILOT
    assert agy.client.get(f"/gui/api/executors/launch/{new}/sent-context", headers=agy.auth).json()["text"] == exact[1]
    old.unchanged()
    assert page.problems() == []


def test_6c_a_review_that_waits_at_the_quota_warning_is_stopped_first(agy, live, person, monkeypatch):  # noqa: F811
    server = with_copilot(live())
    Script(agy, monkeypatch, quota={"review": [LAUNCH_FLOOR]})
    ask_chain(agy, AUTHOR)
    assert agy.services.review_chain.status(AUTHOR)["stop"] == "quota_warning"
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    blocked(page)
    old.unchanged()
    stop_review(page)
    old.unchanged("review_chain.stopped")
    assert prompts(agy, "copilot_cli") == []
    page.choose(*COPILOT)
    page.write("#ns-switch-message", "Finish the footer")
    new = page.send()
    answered(page, new)
    assert len(prompts(agy, "copilot_cli")) == 1 and prompts(agy, AGY[0]) == []
    old.unchanged("review_chain.stopped")
    assert page.problems() == []


# --- 7: keys ------------------------------------------------------------------------------------------------------------------

def test_7a_a_key_of_the_old_chat_is_covered_and_said_and_never_reaches_the_new_app(agy, live, person):  # noqa: F811
    agy.fake_cli.set("codex", stdout=codex_out({**result(), "summary": f"The page is done. The key was {SECRET} and it works."}))
    server = live()
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*AGY)
    assert page.get("person.text('.ns-switch-masked')") == "I found a possible key and covered it. It will not be sent."
    page.write("#ns-switch-message", "Finish the footer")
    exact = page.exact()
    assert SECRET not in "".join(exact) and "[REDACTED:secret_key:" in exact[1]
    new = page.send()
    answered(page, new)
    calls = prompts(agy, AGY[0])
    assert [received(text) for text in calls] == [exact] and SECRET not in "".join(calls)
    old.unchanged()
    assert page.problems() == []


@pytest.mark.parametrize("message", [f"Use {SECRET} in the footer", f"Finish the footer\n{SECRET}\nis the key"],
                         ids=["7b-in-the-middle-of-a-line", "7c-at-the-start-of-a-line"])
def test_7_a_key_the_person_writes_waits_for_an_approval_and_then_leaves_once(agy, live, person, message):  # noqa: F811
    server = live()
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*AGY)
    page.press("input[name=ns-switch-context][value=none]")
    page.write("#ns-switch-message", message)
    new = page.send()
    page.until("person.shown(document.querySelector('.ns-thread'))")
    poll(lambda: agy.services.tasks.get_task(new)["state"] == "paused", "the new chat waits for the approval")
    assert prompts(agy, AGY[0]) == []
    old.unchanged("chat.continued")
    page.get("location.hash = '#approvals'")
    page.button(".approvals-actions", "Approve this send")
    poll(lambda: agy.services.tasks.get_task(new)["state"] == "submitted", "the approved launch ends")
    assert [objective(text) for text in prompts(agy, AGY[0])] == [message]
    page.chat(new)
    assert page.get("person.said()") == [message]
    old.unchanged("chat.continued")
    assert page.problems() == []


# --- 8: the connection breaks --------------------------------------------------------------------------------------------------

def test_8_a_connection_lost_with_the_launch_made_opens_the_new_chat_and_calls_the_app_once(agy, live, person):  # noqa: F811
    server = live()
    old = Old(agy, AUTHOR)
    page = person(server)
    page.chat(AUTHOR)
    page.choose(*AGY)
    page.write("#ns-switch-message", "Finish the footer")
    exact = page.exact()
    page.cdp("Fetch.enable", patterns=[{"urlPattern": "*/gui/api/executors/launch", "requestStage": "Response"}])
    new = page.send()
    answered(page, new)
    poll(lambda: page.seen()["lost"], "the lost answer")
    assert page.seen()["lost"] == 1 and [received(text) for text in prompts(agy, AGY[0])] == [exact]
    assert [row["new_task_id"] for row in links_of(agy, AUTHOR)] == [new]
    old.unchanged()
    assert [entry[0] for entry in page.problems()] == ["network"]                # the answer that was lost, and nothing else

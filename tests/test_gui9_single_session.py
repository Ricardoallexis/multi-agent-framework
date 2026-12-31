# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""EJC-T03: single-session requests use system routes and explicit local/cloud modes."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
MODEL = JS / "new-session-model.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
SPANISH_NAVIGATOR = [
    "--import",
    "data:text/javascript,Object.defineProperty(globalThis,'navigator',{value:{language:'es-MX'},configurable:true})",
]


def run_dom_node(script: str) -> dict:
    result = subprocess.run(
        [NODE, *SPANISH_NAVIGATOR, "--input-type=module", "-e", DOM_PRELUDE + script],
        capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=STATIC_DIR,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_body_and_model_choices_use_system_preview_options_only():
    script = f"""
      import {{ singleSessionModels, singleSessionBody }} from {json.dumps(MODEL.as_uri())};
      const routing = {{
        steps: [{{ step_id: "answer", model_options: ["local_default", "cloud_fast"] }}],
        catalog_models: [
          {{ id: "local_default", provider: "ollama" }},
          {{ id: "cloud_fast", provider: "gemini" }},
          {{ id: "cloud_advanced", provider: "gemini" }},
        ],
      }};
      const choices = singleSessionModels({{ connections: [
        {{ id: "ollama", enabled: true, available: true }},
        {{ id: "gemini", enabled: true, available: true }},
        {{ id: "openai", enabled: true, available: true }},
      ] }}, routing);
      const local = singleSessionBody("  local task  ", "local_default", false, "Local project");
      const cloud = singleSessionBody("cloud task", "cloud_fast");
      const confirmed = singleSessionBody("cloud task", "cloud_fast", true);
      console.log(JSON.stringify({{ choices, local, cloud, confirmed }}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    assert [item["id"] for choice in out["choices"] for item in choice["models"]] == [
        "local_default", "cloud_fast",
    ]
    assert out["local"] == {
        "workflow_id": "ask_once", "bundle": None, "project_name": "Local project",
        "inputs": {"task": "local task"}, "execution_mode": "local", "sensitive": False,
    }
    assert out["cloud"]["execution_mode"] == "cloud" and "confirm_cloud" not in out["cloud"]
    assert out["confirmed"]["confirm_cloud"] is True
    assert "routing_preferences" not in out["cloud"] and "model" not in out["cloud"]


def test_single_session_uses_system_previews_and_the_box_arrow_as_its_only_submit_action():
    # GUI5-T30: both single sessions send from the «↑» of the shared box (showSubmit stays on); the arrow opens the review,
    # the old «Review and launch» text button under the box is gone, and only the review card's button launches.
    raw_source = (JS / "new-session.js").read_text(encoding="utf-8")
    component = raw_source[raw_source.index("function SingleSession("):raw_source.index(
        "// SES-T04:", raw_source.index("function SingleSession("))]
    assert 'workflow_id: "ask_once", bundle: null' in component
    assert 'Promise.all(["local", "cloud"]' in component
    assert "routing_preferences" not in component
    assert 't("new_session.single_session_system_lead")' in component
    assert 't("new_session.loading_system_models")' in component
    assert "showSubmit=${false}" not in raw_source
    assert 'label=${t("new_session.review_and_launch")} topic="chat.single_task"' in component
    assert '<${Help} topic="chat.single_task" compact=${true} />' in component
    assert 'onClick=${check}>${t("new_session.review_and_launch")}' not in component
    assert 't("new_session.launch_ready")' in component
    assert 't("new_session.launch")' in component
    assert "showSubmit = true" in raw_source
    executor = raw_source[raw_source.index("// SES-T04:"):raw_source.index("export function NewSession(")]
    assert "showSubmit" not in executor
    # GUI5-T38: with an executor «↑» is the approval («Send and launch»); its card only shows when a reason asks for it.
    assert 'label=${t("new_session.send_and_launch")} topic="chat.executor_launch"' in executor
    new_session = raw_source[raw_source.index("export function NewSession("):]
    assert "showSubmit" not in new_session


SINGLE_PREVIEW_API = """
      const calls = [];
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      globalThis.fetch = async (path, options = {}) => {
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({ path: String(path), method: options.method || "GET", body });
        if (path === "/gui/api/runs/preview") {
          const models = body.execution_mode === "cloud" ? ["cloud_fast"] : ["local_default"];
          if (body.inputs.task === "Vista previa") return reply({
            routing: { steps: [{ step_id: "answer", model_options: models }],
              catalog_models: [
                { id: "local_default", provider: "ollama" },
                { id: "cloud_fast", provider: "gemini" },
              ] },
          });
          return reply({ steps: [], missing_inputs: [], empty_optional_inputs: [] });
        }
        if (path === "/gui/api/runs" && options.method === "POST") return reply({ id: "run-1" });
        throw new Error("Unexpected fake API request: " + path);
      };
      const byId = (root, id) => allElements(root).find((node) => node.id === id);
      const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
      const click = (node) => node.emit("click", { target: node, currentTarget: node });
      const pause = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));
"""


@needs_node
def test_single_session_dom_has_one_send_arrow_and_one_explicit_confirmation_before_launch():
    # GUI5-T30: «↑» (or Enter) only opens the review: the task shows as the person's bubble and the review card sits above
    # the box. Nothing is created until «Launch», which waits for both the cloud and the real-run boxes.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    component = json.dumps((JS / "new-session.js").as_uri())
    out = run_dom_node(f"""
      const {{ render, html }} = await import({preact});
      const {{ SingleSession }} = await import({component});
      {SINGLE_PREVIEW_API}
      const root = document.createElement("div");
      const connections = {{ connections: [
        {{ id: "ollama", enabled: true, available: true }},
        {{ id: "gemini", enabled: true, available: true }},
      ] }};
      render(html`<${{SingleSession}} token="fake" mock=${{false}}
        connections=${{connections}}
        task="Synthetic task" onTaskChange=${{() => {{}}}} project="" projects=${{[]}}
        onProject=${{() => {{}}}} onMode=${{() => {{}}}} onForm=${{() => {{}}}}
        initialProvider="gemini" />`, root);
      const sends = () => allElements(root).filter((node) => hasClass(node, "ns-send"));
      const textActions = () => allElements(root).filter((node) =>
        node.localName === "button" && ["Enviar", "Revisar y lanzar", "Lanzar"].includes(node.textContent.trim()))
        .map((node) => node.textContent.trim());
      const launchButton = () => allElements(root).find((node) =>
        node.localName === "button" && node.textContent.trim() === "Lanzar");
      const runs = () => calls.filter((call) => call.path === "/gui/api/runs").length;
      await waitUntil(() => calls.filter((call) => call.path === "/gui/api/runs/preview").length === 2,
        5000, "system preview requests");
      await waitUntil(() => byId(root, "ns-single-model")?.value === "cloud_fast", 5000, "default cloud model selection");
      await waitUntil(() => sends().length === 1 && !sends()[0].disabled, 5000, "the arrow is ready");
      const before = {{ sends: sends().length, label: sends()[0].getAttribute("aria-label"), text: textActions(),
        review: Boolean(byClass(root, "ns-confirm")), bubble: Boolean(byClass(root, "ns-user")),
        wrappers: allElements(root).filter((node) => hasClass(node, "ns")).length }};
      const form = byClass(root, "ns-composer");
      form.emit("submit", {{ target: form }});
      await waitUntil(() => root.textContent.includes("Marca la casilla para seguir."),    // UX-T39: not «Todo listo» with a box unticked
        5000, "the missing box notice");
      const order = allElements(root).filter((node) => ["ns-user", "ns-confirm", "ns-composer-shell"].some((name) => hasClass(node, name)))
        .map((node) => hasClass(node, "ns-user") ? "bubble" : hasClass(node, "ns-confirm") ? "review" : "box");
      const boxes = allElements(byClass(root, "ns-confirm")).filter((node) => node.localName === "input" && node.type === "checkbox");
      const during = {{ sends: sends().length, sendDisabled: sends()[0].disabled, typing: byId(root, "ns-composer-input").disabled,
        bubble: byClass(root, "ns-user").textContent, text: textActions(), boxes: boxes.length, launchDisabled: launchButton().disabled,
        cloudText: root.textContent.includes("Confirmo enviar esta tarea al modelo en la nube.") }};
      const tick = (box) => {{ box.checked = true; box.emit("change", {{ target: box, currentTarget: box }}); }};
      tick(boxes[0]);
      await pause();
      const oneBox = launchButton().disabled;
      form.emit("submit", {{ target: form }});                  // Enter or «↑» again never launches
      await pause();
      const resent = runs();
      tick(boxes[1]);
      await waitUntil(() => !launchButton().disabled, 5000, "both confirmations enable launch");
      click(launchButton());
      await waitUntil(() => runs() === 1, 5000, "the run is created");
      const run = calls.find((call) => call.path === "/gui/api/runs").body;
      console.log(JSON.stringify({{ before, order, during, oneBox, resent, run: {{
        task: run.inputs.task, workflow: run.workflow_id, cloud: run.confirm_cloud, key: Boolean(run.idempotency_key) }} }}));
    """)
    assert out["before"] == {"sends": 1, "label": "Revisar y lanzar", "text": [], "review": False, "bubble": False,
                             "wrappers": 1}
    assert out["order"] == ["bubble", "review", "box"]
    assert out["during"] == {"sends": 1, "sendDisabled": True, "typing": True, "bubble": "Tú: Synthetic task",
                             "text": ["Lanzar"], "boxes": 2, "launchDisabled": True, "cloudText": True}
    assert out["oneBox"] is True and out["resent"] == 0
    assert out["run"] == {"task": "Synthetic task", "workflow": "ask_once", "cloud": True, "key": True}


@needs_node
def test_single_session_picker_pill_opens_models_executors_status_and_connect_in_one_popover():
    # GUI5-T30: the bare select and the status block under the box move into the pill's popover; every choice keeps its
    # status, the executors are one click away and «Connect another…» still opens Apps & agents.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    component = json.dumps((JS / "new-session.js").as_uri())
    i18n = json.dumps((JS / "i18n.js").as_uri())
    out = run_dom_node(f"""
      const {{ render, html }} = await import({preact});
      const {{ SingleSession }} = await import({component});
      const {{ t }} = await import({i18n});
      {SINGLE_PREVIEW_API}
      const root = document.createElement("div");
      const switched = [];
      const connections = {{ connections: [
        {{ id: "ollama", enabled: true, available: true }},
        {{ id: "gemini", enabled: true, available: true }},
        {{ id: "codex_cli", enabled: true, available: true }},
        {{ id: "copilot_cli", enabled: false, available: false }},
      ] }};
      render(html`<${{SingleSession}} token="fake" mock=${{true}}
        connections=${{connections}}
        task="Synthetic task" onTaskChange=${{() => {{}}}} project="" projects=${{[]}}
        onProject=${{() => {{}}}} onMode=${{() => {{}}}} onForm=${{() => {{}}}}
        onSwitchExecutor=${{(id, task) => switched.push([id, task])}} />`, root);
      await waitUntil(() => calls.filter((call) => call.path === "/gui/api/runs/preview").length === 2, 5000, "previews");
      const trigger = () => byId(root, "ns-single-model-trigger");
      const popover = () => byId(root, "ns-single-popover");
      const inside = (node) => {{ for (let item = node; item; item = item.parentNode) if (item === popover()) return true; return false; }};
      await waitUntil(() => allElements(popover()).filter((node) => hasClass(node, "ns-auto-option")).length >= 2, 5000, "options");
      const closed = {{ expanded: trigger().getAttribute("aria-expanded"), controls: trigger().getAttribute("aria-controls"),
        hidden: popover().hidden, role: popover().getAttribute("role"), text: trigger().textContent.trim(),
        sendDisabled: byClass(root, "ns-send").disabled }};
      click(trigger());
      await waitUntil(() => !popover().hidden, 5000, "open popover");
      const opened = {{ expanded: trigger().getAttribute("aria-expanded"),
        groups: allElements(popover()).filter((node) => node.localName === "h3").map((node) => node.textContent.trim()),
        options: allElements(popover()).filter((node) => hasClass(node, "ns-auto-option")).map((node) => node.textContent),
        details: inside(byClass(root, "ns-single-model-details")),
        checks: inside(byId(root, "help-chat-connection-checks-hint")),
        select: inside(byId(root, "ns-single-model")) }};
      const cloud = allElements(popover()).find((node) => hasClass(node, "ns-auto-option") && node.textContent.includes("cloud_fast"));
      click(cloud);
      await waitUntil(() => byId(root, "ns-single-model").value === "cloud_fast" && popover().hidden, 5000, "chosen model");
      const chosen = {{ text: trigger().textContent.trim(), expanded: trigger().getAttribute("aria-expanded"),
        sendDisabled: byClass(root, "ns-send").disabled }};
      click(trigger());
      await waitUntil(() => !popover().hidden, 5000, "open again");
      const escape = popover().emit("keydown", {{ key: "Escape" }});
      await waitUntil(() => popover().hidden, 5000, "Esc closes");
      click(trigger());
      await waitUntil(() => !popover().hidden, 5000, "open for the executor");
      click(allElements(popover()).find((node) => hasClass(node, "ns-auto-option") && node.textContent.includes("Codex")));
      const connect = allElements(popover()).find((node) => node.localName === "button"
        && node.textContent.includes(t("model_picker.connect_another", {{ count: 1 }})));
      click(connect);
      console.log(JSON.stringify({{ closed, opened, chosen, escaped: escape.defaultPrevented, switched, hash: location.hash,
        expected: {{ groups: [t("model_picker.apps_pc"), t("model_picker.local_pc"), t("model_picker.cloud_services"), t("model_picker.disconnected", {{ count: 1 }})],
          choose: t("model_picker.choose_model") }} }}));
    """)
    assert out["closed"] == {"expanded": "false", "controls": "ns-single-popover", "hidden": True, "role": "dialog",
                             "text": out["expected"]["choose"], "sendDisabled": True}
    assert out["opened"]["expanded"] == "true" and out["opened"]["groups"] == out["expected"]["groups"]
    assert any("Gemini" in text and "cloud_fast" in text for text in out["opened"]["options"])
    assert any("Ollama" in text for text in out["opened"]["options"]) and any("Codex" in text for text in out["opened"]["options"])
    assert out["opened"]["details"] and out["opened"]["checks"] and out["opened"]["select"]
    assert out["chosen"] == {"text": "Gemini · cloud_fast", "expanded": "false", "sendDisabled": False}
    assert out["escaped"] is True
    assert out["switched"] == [["codex_cli", "Synthetic task"]]
    assert out["hash"] == "#apps"


@needs_node
def test_single_executor_session_shares_the_box_and_tracks_in_plain_words():
    # GUI5-T30: the executor session keeps the same box (＋, pill, «↑», «Where»); the executors, model and effort live in the
    # pill's popover; the tracking card names the state in plain words and keeps the raw values folded under «Technical
    # details»; the box stays and «Start over» clears the screen.
    # GUI5-T38: «Where» shows the choice before sending, and with nothing that asks to confirm «↑» is the approval: one launch,
    # no card, the text in the bubble and the box empty.
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    component = json.dumps((JS / "new-session.js").as_uri())
    shell_state = json.dumps((JS / "shell-state.js").as_uri())
    gui_mode = json.dumps((JS / "gui-mode.js").as_uri())
    i18n = json.dumps((JS / "i18n.js").as_uri())
    out = run_dom_node(f"""
      const saved = new Map();
      storage.getItem = (key) => saved.get(key) || null;
      storage.setItem = (key, value) => saved.set(key, value);
      const shell = await import({shell_state});
      shell.writeNewSessionMode("single");
      const {{ setCurrentMode }} = await import({gui_mode});
      setCurrentMode("simple");
      const {{ t }} = await import({i18n});
      const {{ render, html }} = await import({preact});
      const {{ NewSession }} = await import({component});
      const calls = [];
      const reply = (payload) => ({{ ok: true, status: 200, json: async () => payload }});
      const status = {{ task: {{ state: "needs_changes", status: "needs_changes", sessions: [],
        attempts: [{{ outcome: "quota_exhausted", failure_kind: "quota", evidence: "stderr: raw", notes: [] }}] }},
        latest_result: null }};
      globalThis.fetch = async (path, options = {{}}) => {{
        const method = options.method || "GET";
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({{ method, path: String(path), body }});
        if (path === "/gui/api/offices") return reply({{ offices: [] }});
        if (path === "/gui/api/bundles") return reply([]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({{ connections: [
          {{ id: "ollama", enabled: true, available: true }}, {{ id: "codex_cli", enabled: true, available: true }}] }});
        if (path.startsWith("/gui/api/composer/options")) return reply({{ options: [] }});
        if (path === "/gui/api/composer/executors") return reply({{ executors: [
          {{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: ["low", "high"] }}] }});
        if (path === "/gui/api/runs/preview") return reply({{ routing: {{ steps: [] }} }});
        if (path === "/gui/api/executors/launch" && method === "POST") return reply({{ task_id: "task-1",
          launch: {{ outcome: "started" }}, status }});
        if (path === "/gui/api/executors/launch/task-1") return reply(status);
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + method + " " + path);
      }};
      location._hash = "#new";
      const byId = (root, id) => allElements(root).find((node) => node.id === id);
      const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
      const click = (node) => node.emit("click", {{ target: node, currentTarget: node }});
      const change = (node, value) => {{ node.value = value; node.emit("change", {{ target: node, currentTarget: node }}); }};
      const visible = (node) => {{ for (let item = node; item; item = item.parentNode) if (item.hidden) return false; return true; }};
      const root = document.createElement("div");
      render(html`<${{NewSession}} token="fake" mock=${{true}} />`, root);
      await waitUntil(() => Boolean(byClass(root, "ns-plus")), 5000, "single session box");   // UX-T07: simple opens on the app
      await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor pill");
      const popover = () => byId(root, "ns-executor-popover");
      const inside = (node) => {{ for (let item = node; item; item = item.parentNode) if (item === popover()) return true; return false; }};
      // GUI5-T36: Codex is a row of the executor menu; its models are radios under the row and UX-T33: the effort is a column apart.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      const choice = (kind, value) => allElements(root).find((node) => node.localName === "input"
        && node.getAttribute("data-kind") === kind && node.getAttribute("data-value") === value);
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      const bar = byClass(root, "ns-box-controls");
      const box = {{ composers: allElements(root).filter((node) => hasClass(node, "ns-composer")).length,
        bar: allElements(bar).filter((node) => ["button", "select"].includes(node.localName) && !hasClass(node, "help-toggle")
          && visible(node)).map((node) => node.id || node.getAttribute("class")),
        send: byClass(root, "ns-send").getAttribute("aria-label"), where: Boolean(byClass(root, "ns-where")),
        hidden: popover().hidden,
        back: allElements(popover()).some((node) => node.localName === "button" && node.textContent.includes(t("new_session.back_to_model_session"))),
        apps: allElements(popover()).some((node) => node.localName === "button" && node.textContent.includes(t("model_picker.connect_another", {{ count: 0 }}))) }};
      click(byId(root, "ns-executor-trigger"));
      await waitUntil(() => !popover().hidden, 5000, "open popover");
      // UX-T33: the models of the chosen app are already open under its row; the row folds them and opens them again.
      await waitUntil(() => Boolean(choice("model", "gpt-test")), 5000, "Codex's models");
      const folds = [radio().getAttribute("aria-expanded")];
      click(radio());
      await waitUntil(() => !choice("model", "gpt-test"), 5000, "folded models");
      folds.push(radio().getAttribute("aria-expanded"));
      click(radio());
      await waitUntil(() => Boolean(choice("model", "gpt-test")), 5000, "Codex's models again");
      folds.push(radio().getAttribute("aria-expanded"));
      click(choice("model", "gpt-test"));
      await waitUntil(() => choice("model", "gpt-test").checked && choice("effort", "low").checked, 5000,
        "the model and the nearest level below Normal");
      const levels = {{ values: allElements(byId(root, "ns-executor-effort")).filter((node) => node.localName === "input").map((node) => node.getAttribute("data-value")),
        high: choice("effort", "high").checked, note: byClass(root, "ns-effort-note").textContent, open: !popover().hidden, saved: saved.get("multiagent.gui.effort") || "" }};
      box.inside = [radio(), byId(root, "ns-executor-model"), byId(root, "ns-executor-effort")].map(inside);
      click(choice("effort", "high"));
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes(t("model_picker.effort_high")), 5000,
        "effort on the pill");
      const pill = byId(root, "ns-executor-trigger").textContent.trim();
      const chosen = {{ title: byId(root, "ns-executor-trigger").getAttribute("title"), closed: popover().hidden, saved: saved.get("multiagent.gui.effort") }};
      const input = byId(root, "ns-composer-input");
      input.value = "Fix the page title";
      input.emit("input", {{ target: input, currentTarget: input }});
      await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow is ready");
      const where = byClass(root, "ns-where-line").textContent;
      const form = byClass(root, "ns-composer");
      form.emit("submit", {{ target: form }});
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "tracking");
      const review = {{ bubble: byClass(root, "ns-user").textContent, where, card: Boolean(byClass(root, "ns-confirm")),
        launches: calls.filter((call) => call.path === "/gui/api/executors/launch").length }};
      await waitUntil(() => allElements(byClass(root, "ns-executor-tracking")).some((node) => node.localName === "details"), 5000, "details");
      const tracking = byClass(root, "ns-executor-tracking");
      const details = allElements(tracking).find((node) => node.localName === "details");
      const outside = (node) => node === details ? "" : node.nodeType === 3 ? node.data : (node.childNodes || []).map(outside).join("");
      const launched = {{ body: calls.find((call) => call.path === "/gui/api/executors/launch").body,
        shown: outside(tracking), folded: details.textContent, open: details.hasAttribute("open"),
        chat: Array.from(byClass(root, "ns-thread").childNodes).map((node) => node.textContent).join(" | "),   // GUI5-T39a: the plain words are the app's bubbles in the chat
        box: Boolean(byClass(root, "ns-composer")), typing: byId(root, "ns-composer-input").disabled,
        text: byId(root, "ns-composer-input").value }};
      const restart = allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === t("chat_switch.plus_clear"));
      click(restart);
      await waitUntil(() => !byClass(root, "ns-executor-tracking"), 5000, "start over");
      const after = {{ typing: byId(root, "ns-composer-input").disabled, text: byId(root, "ns-composer-input").value }};
      console.log(JSON.stringify({{ box, folds, levels, pill, chosen, review, launched, after,
        expected: {{ failure: t("new_session.executor_failure_quota"), state: t("plans.taskState.needsChanges"),
          outcome: t("new_session.attempt.quota_exhausted") }} }}));
    """)
    assert out["box"] == {"composers": 1, "bar": ["ns-plus", "ns-executor-trigger", "btn ns-send"], "send": "Enviar y lanzar",
                          "where": True, "hidden": True, "inside": [True, True, True], "back": True, "apps": True}
    assert out["folds"] == ["true", "false", "true"]
    # UX-T33: no «App default»; picking the model keeps the menu open and saves no level; picking the level closes it and saves it.
    assert out["levels"] == {"values": ["low", "high"], "high": False, "note": "Este modelo no tiene Normal. Se usa Bajo.",
                             "open": True, "saved": ""}
    assert out["pill"] == "gpt-test · Alto"            # GUI5-T36: the level's name, as in the menu
    assert out["chosen"] == {"title": "Codex · gpt-test · Alto", "closed": True, "saved": "high"}
    assert out["review"]["bubble"] == "Tú: Fix the page title" and out["review"]["card"] is False
    assert out["review"]["launches"] == 1 and "Codex · gpt-test · Alto" in out["review"]["where"]
    launched = out["launched"]
    assert launched["body"]["model"] == "gpt-test" and launched["body"]["effort"] == "high" and launched["body"]["confirmed"] is True
    # GUI5-T77: the card under the chat folds readable states; the app's bubble says them too.
    # (the failure sentence, «Status» and «Last attempt» are all still said in simple mode, as before this card)
    for words in ("failure", "state", "outcome"):
        assert out["expected"][words] in launched["chat"], words
    assert launched["shown"].strip() == ""
    for raw in ("needs_changes", "quota_exhausted"):
        assert raw not in launched["chat"] and raw not in launched["shown"] and raw not in launched["folded"]
    assert launched["open"] is False and launched["box"] is True and launched["typing"] is True and launched["text"] == ""
    assert out["after"] == {"typing": False, "text": ""}


def executor_scene(connections: str, executors: str, steps: str) -> dict:
    """Mounts «New session» in Single session (simple mode, Spanish), opens the executor session from «＋» and runs `steps`."""
    out = run_dom_node(f"""
      const saved = new Map();
      storage.getItem = (key) => saved.get(key) || null;
      storage.setItem = (key, value) => saved.set(key, value);
      const shell = await import({json.dumps((JS / "shell-state.js").as_uri())});
      shell.writeNewSessionMode("single");
      const {{ setCurrentMode }} = await import({json.dumps((JS / "gui-mode.js").as_uri())});
      setCurrentMode("simple");
      const {{ t }} = await import({json.dumps((JS / "i18n.js").as_uri())});
      const thread = await import({json.dumps((JS / "thread-model.js").as_uri())});
      const {{ render, html }} = await import({json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())});
      const {{ NewSession }} = await import({json.dumps((JS / "new-session.js").as_uri())});
      const calls = [];
      const reply = (payload) => ({{ ok: true, status: 200, json: async () => payload }});
      const status = {{ task: {{ state: "running", status: "running", sessions: [], attempts: [] }}, latest_result: null }};
      globalThis.fetch = async (path, options = {{}}) => {{
        const method = options.method || "GET";
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({{ method, path: String(path), body }});
        if (path === "/gui/api/offices") return reply({{ offices: [] }});
        if (path === "/gui/api/bundles") return reply([]);
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path === "/gui/api/connections") return reply({{ connections: {connections} }});
        if (path.startsWith("/gui/api/composer/options")) return reply({{ options: [] }});
        if (path === "/gui/api/composer/executors") return reply({{ executors: {executors} }});
        if (path === "/gui/api/runs/preview") return reply({{ routing: {{ steps: [] }} }});
        if (path === "/gui/api/executors/launch" && method === "POST") return reply({{ task_id: "task-1",
          launch: {{ outcome: "started" }}, status }});
        if (path === "/gui/api/executors/launch/task-1") return reply(status);
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + method + " " + path);
      }};
      location._hash = "#new";
      const byId = (root, id) => allElements(root).find((node) => node.id === id);
      const byClass = (root, name) => allElements(root).find((node) => hasClass(node, name));
      const click = (node) => node.emit("click", {{ target: node, currentTarget: node }});
      const buttonNamed = (root, text) => allElements(root).find((node) => node.localName === "button" && node.textContent.trim() === text);
      const root = document.createElement("div");
      {steps}
    """)
    return out


@needs_node
def test_the_follow_up_note_shows_on_the_welcome_only_and_goes_once_the_executor_launched():
    # GUI5-T30 (review): as in the Coordinator, the «Follow-up draft ready» note belongs to the welcome. The executor session
    # hides it once the task is sent, and after a launch it does not come back, not even after «Start over».
    # GUI5-T38: with nothing that asks to confirm, «↑» launches at once, so there is no card in between.
    out = executor_scene(
        '[{ id: "ollama", enabled: true, available: true }, { id: "codex_cli", enabled: true, available: true }]',
        '[{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }]', """
      thread.saveFollowUpDraft({ followUpText: "Revisa el título" });
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      const note = () => Boolean(byClass(root, "ns-followup-note"));
      await waitUntil(() => Boolean(byClass(root, "ns-plus")) && note(), 5000, "single session with the follow-up note");
      const seen = { single: note(), task: byId(root, "ns-composer-input").value };
      await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor session");   // UX-T07: simple opens on the app
      // GUI5-T36: Codex is a row of the executor menu; its model is a radio in the panel the row opens.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      const model = () => allElements(root).find((node) => node.getAttribute?.("data-kind") === "model"
        && node.getAttribute("data-value") === "gpt-test");
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      seen.executor = note();
      click(radio());
      await waitUntil(() => Boolean(model()), 5000, "Codex's models");
      click(model());
      await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow is ready");
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await waitUntil(() => Boolean(byClass(root, "ns-executor-tracking")), 5000, "tracking");
      seen.card = Boolean(byClass(root, "ns-confirm"));
      seen.launches = calls.filter((call) => call.path === "/gui/api/executors/launch").length;
      seen.launched = note();
      click(buttonNamed(root, t("chat_switch.plus_clear")));
      await waitUntil(() => !byClass(root, "ns-executor-tracking"), 5000, "start over");
      seen.restarted = note();
      console.log(JSON.stringify(seen));
      render(null, root);
    """)
    assert out == {"single": True, "task": "Revisa el título", "executor": True, "card": False, "launches": 1,
                   "launched": False, "restarted": False}


@needs_node
def test_the_antigravity_notice_and_quota_warning_stay_in_the_popover_and_the_review():
    # GUI5-T30 (review): moving the executors into the pill's popover keeps Antigravity's notice and its quota warning on
    # the choice and on the review card; «Approve and launch» accepts the warning, as before (no new check box).
    out = executor_scene(
        '[{ id: "ollama", enabled: true, available: true }, { id: "antigravity_cli", enabled: true, available: true,'
        ' warning: { reason: "quota_below_launch_floor", remaining_percent: 12 } }]',
        '[{ executor_id: "antigravity_cli", available: true, models: ["gemini-test"], efforts: [] }]', """
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => Boolean(byClass(root, "ns-plus")), 5000, "single session box");
      await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor session");   // UX-T07: simple opens on the app
      const popover = () => byId(root, "ns-executor-popover");
      // GUI5-T36: the notice and the warning moved to the app's panel, above its models.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "antigravity_cli");
      const model = () => allElements(root).find((node) => node.getAttribute?.("data-kind") === "model"
        && node.getAttribute("data-value") === "gemini-test");
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Antigravity can be chosen");
      const notices = (scope) => allElements(scope).filter((node) => hasClass(node, "ns-picker-notice")).map((node) => node.textContent.trim());
      click(byId(root, "ns-executor-trigger"));
      await waitUntil(() => !popover().hidden, 5000, "open popover");
      await waitUntil(() => Boolean(model()), 5000, "Antigravity's models");   // UX-T33: open under the chosen app, with no click
      const picker = notices(popover());
      click(model());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("gemini-test"), 5000, "model");
      const input = byId(root, "ns-composer-input");
      input.value = "Resume el informe";
      input.emit("input", { target: input, currentTarget: input });
      await waitUntil(() => !byClass(root, "ns-send").disabled, 5000, "the arrow is ready");
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "review card");
      const review = notices(byClass(root, "ns-confirm"));
      const before = calls.filter((call) => call.path === "/gui/api/executors/launch").length;
      click(buttonNamed(root, t("new_session.approve_and_launch")));
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/executors/launch"), 5000, "launch");
      const body = calls.find((call) => call.path === "/gui/api/executors/launch").body;
      console.log(JSON.stringify({ picker, review, before, accepted: body.accept_quota_warning === true,
        notice: t("model_picker.agy_notice") }));
      render(null, root);
    """)
    notice = out["notice"]
    for shown in (out["picker"], out["review"]):
        assert notice in shown, shown
        assert any("12 %" in text for text in shown), shown
    assert out["before"] == 0 and out["accepted"] is True


@needs_node
def test_single_session_form_uses_system_workflow_routes_without_bundle():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    component = json.dumps((JS / "new-session.js").as_uri())
    shell_state = json.dumps((JS / "shell-state.js").as_uri())
    gui_mode = json.dumps((JS / "gui-mode.js").as_uri())
    out = run_dom_node(f"""
      const saved = new Map();
      storage.getItem = (key) => saved.get(key) || null;
      storage.setItem = (key, value) => saved.set(key, value);
      const shell = await import({shell_state});
      shell.writeNewSessionMode("single");
      const {{ setCurrentMode }} = await import({gui_mode});
      setCurrentMode("advanced");
      const {{ render, html }} = await import({preact});
      const {{ NewSession }} = await import({component});
      const calls = [];
      const reply = (payload) => ({{ ok: true, status: 200, json: async () => payload }});
      globalThis.fetch = async (path, options = {{}}) => {{
        const method = options.method || "GET";
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({{ method, path: String(path), body }});
        if (method === "POST" && path === "/gui/api/runs/preview") return reply({{
          routing: {{ steps: [], catalog_models: [] }},
          steps: [], missing_inputs: [], empty_optional_inputs: [],
        }});
        if (path === "/gui/api/offices") return reply({{ offices: [] }});
        if (path === "/gui/api/bundles") return reply([]);
        if (path === "/gui/api/workflows") return reply([{{ id: "ask_once", bundle: null }}]);
        if (path === "/gui/api/workflows/ask_once/inputs") return reply({{
          id: "ask_once", bundle: null, inputs: [
            {{ name: "task", label: "Task", description: "The task to answer.", example: "Explain photosynthesis.",
              required: true, type: "long_text", choices: [], source: "declared", context: false,
              used_in: ["answer"], needed_by: ["answer"], skipped_only: false, prompt_line: "Task: {{task}}" }},
          ], steps: [],
        }});
        if (path === "/gui/api/connections") return reply({{ connections: [
          {{ id: "ollama", enabled: true, available: true }},
        ] }});
        if (path === "/gui/api/runs?limit=50") return reply([]);
        throw new Error("Unexpected fake API request: " + method + " " + path);
      }};
      location._hash = "#new";
      const root = document.createElement("div");
      render(html`<${{NewSession}} token="fake" mock=${{true}} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "ns-plus"))),
        5000, "single-session plus menu");
      const wrapperCount = allElements(root).filter((node) => hasClass(node, "ns")).length;
      const plus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      plus.emit("click", {{ target: plus }});
      await waitUntil(() => allElements(root).some((node) =>
        node.localName === "button" && node.textContent.includes("Ver como formulario")),
        5000, "form option");
      const form = allElements(root).find((node) =>
        node.localName === "button" && node.textContent.includes("Ver como formulario"));
      form.emit("click", {{ target: form }});
      await waitUntil(() => calls.some((call) => call.path === "/gui/api/workflows/ask_once/inputs"),
        5000, "system workflow inputs request");
      console.log(JSON.stringify({{
        workflowList: calls.some((call) => call.path === "/gui/api/workflows"),
        workflowInputs: calls.some((call) => call.path === "/gui/api/workflows/ask_once/inputs"),
        bundleQuery: calls.some((call) => call.path.includes("bundle=")), wrapperCount,
      }}));
    """)
    assert out == {"workflowList": True, "workflowInputs": True, "bundleQuery": False, "wrapperCount": 1}

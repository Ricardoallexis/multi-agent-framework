# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""AVA-T05: the GUI inbox and background runs with synthetic work only."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from multiagent.api import create_app
from multiagent.config import Settings
from tests.gui_text import ui_text
from tests.test_gui9_launch import DOM_PRELUDE, SPANISH_NAVIGATOR
from multiagent.gui import STATIC_DIR
from multiagent.gui.token import ensure_token
from multiagent.services import ApplicationServices
from multiagent.services.availability import AvailabilityPolicy


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")
JS = STATIC_DIR / "js"
needs_node = pytest.mark.skipif(NODE is None, reason="Node is required")


@pytest.fixture
def env(tmp_path):
    bundle = tmp_path / "general"
    shutil.copytree(ROOT / "examples" / "bundles" / "general", bundle)
    settings = Settings(_env_file=None, local_dir=tmp_path / "local", worker_enabled=False, mock_mode=True,
                        gemini_api_key="", openai_api_key="", openai_enabled=False,
                        gui_token_file=tmp_path / "gui-token")
    services = ApplicationServices.create(settings, bundles={"general": bundle}, dry_run=True)
    token = ensure_token(settings.gui_token_file)
    with TestClient(create_app(services=services), base_url="http://localhost") as client:
        yield client, services, {"Authorization": f"Bearer {token}"}
    services.runs.close()


def create_run(client, headers):
    response = client.post("/gui/api/runs", headers=headers, json={
        "workflow_id": "social_post", "project_name": "Synthetic background",
        "inputs": {"topic": "Synthetic", "platform": "Test", "audience": "Test", "instructions": "No calls"},
        "execution_mode": "auto",
    })
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_run_messages_require_token_and_policy_and_never_decide(env):
    client, services, headers = env
    run_id = create_run(client, headers)
    path = f"/gui/api/runs/{run_id}/messages"
    assert client.get(path).status_code == 401
    assert client.post(path, json={"message_id": "m1", "kind": "cancel"}).status_code == 401
    assert client.get("/gui/api/inbox/policy", headers=headers).json()["enabled"] is False
    denied = client.post(path, headers=headers, json={"message_id": "m1", "kind": "cancel"})
    assert denied.status_code == 409 and denied.json()["detail"]["details"]["reason"] == "availability_disabled"
    assert client.get(path, headers=headers).json() == []

    services.inbox.availability = AvailabilityPolicy(enabled=True)
    assert client.get("/gui/api/inbox/policy", headers=headers).json()["enabled"] is True
    posted = client.post(path, headers=headers, json={"message_id": "m1", "kind": "cancel", "text": ""})
    assert posted.status_code == 200 and posted.json()["actor"] == "user:operator"
    assert client.post(path, headers=headers, json={"message_id": "m1", "kind": "cancel"}).json()["created"] is False
    assert [item["kind"] for item in client.get(path, headers=headers).json()] == ["cancel"]
    assert client.get(path, headers=headers, params={"after": 1}).json() == []
    assert services.runs.get(run_id)["status"] != "cancelled"
    assert not any(event["event_type"] in {"human_approved", "review_approved"}
                   for event in services.runs.get(run_id)["events"])


def test_task_messages_use_the_same_service_with_fixed_actor(env):
    client, services, headers = env
    services.tasks.create_group("inbox-group", "Synthetic group", actor="user:operator")
    services.tasks.create_task("inbox-group", "T1", "Synthetic task", actor="user:operator")
    services.inbox.availability = AvailabilityPolicy(enabled=True)
    path = "/gui/api/tasks/T1/messages"
    answer = client.post(path, headers=headers, json={"message_id": "n1", "kind": "note", "text": "Remember this"})
    assert answer.status_code == 200 and answer.json()["actor"] == "user:operator"
    assert client.get(path, headers=headers).json()[0]["text"] == "Remember this"
    assert client.post(path, headers=headers, json={"message_id": "a1", "kind": "approve"}).status_code == 422
    assert client.post(path, headers=headers, json={"message_id": "n2", "kind": "note",
                                                 "actor": "agent:fake", "text": "x"}).status_code == 422


def test_background_section_reads_only_active_runs_and_preserves_pending_contract(env):
    client, services, headers = env
    run_id = create_run(client, headers)
    services.system.store.update_run(run_id, status="running")
    background = client.get("/gui/api/pending/background", headers=headers)
    assert background.status_code == 200
    item = next(item for item in background.json()["items"] if item["id"] == "run:" + run_id)
    # UX-T03: every server item also names its reason with a code, and its readable subject (or None)
    assert set(item) == {"id", "type", "title", "reason", "reason_code", "subject", "since", "href"}
    assert item["href"] == "#new/run/" + run_id
    assert set(client.get("/gui/api/pending", headers=headers).json()) == {"items", "count"}
    services.system.store.update_run(run_id, status="completed")
    assert all(item["id"] != "run:" + run_id
               for item in client.get("/gui/api/pending/background", headers=headers).json()["items"])


@needs_node
def test_pure_inbox_rules_and_view_wiring():
    script = f"""
      import * as m from {json.dumps((JS / 'inbox-model.js').as_uri())};
      console.log(JSON.stringify({{
        kinds: m.MESSAGE_KINDS, confirmations: m.NEEDS_CONFIRMATION,
        disabled: m.messageError('note', 'x', false, 'policy off'),
        empty: m.messageError('adjust', ' ', true),
        note: m.messageError('note', 'hello', true),
        path: m.messagePath('runs', 'a/b'),
      }}));
    """
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "kinds": ["cancel", "interrupt", "adjust", "note"],
        "confirmations": ["cancel", "interrupt", "adjust"],
        "disabled": "policy off", "empty": "Escribe un mensaje.", "note": "",
        "path": "/gui/api/runs/a%2Fb/messages",
    }
    thread = ui_text((JS / "thread.js"))
    pending = ui_text((JS / "pending.js"))
    assert "<${RunInbox}" in thread and 'messagePath("runs", runId)' in thread
    assert 'messagePath("runs", cancelId)' in pending and "pending.background" in pending
    assert "approve" not in ui_text((JS / "inbox-model.js"))


@needs_node
def test_run_thread_keeps_bottom_box_visible_when_policy_disabled_or_terminal_and_prefills_new_session():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    thread_uri = json.dumps((JS / "thread.js").as_uri())
    new_session_uri = json.dumps((JS / "new-session.js").as_uri())
    gui_mode_uri = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({gui_mode_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const {{ render, html }} = await import({preact});
      const {{ RunThread }} = await import({thread_uri});
      const {{ NewSession }} = await import({new_session_uri});
      document.hidden = false;
      document.scrollingElement = {{ scrollTop: 0, clientHeight: 100, scrollHeight: 100 }};
      document.addEventListener = () => {{}};
      document.removeEventListener = () => {{}};
      document.getElementById = () => null;
      const reply = (payload, status = 200) => ({{ ok: status >= 200 && status < 300, status, json: async () => payload }});
      const calls = [];
      let policyEnabled = false;
      let runStatus = "running";
      let runEntries = [
        {{ seq: 1, kind: "launched", workflow_id: "weekly_menu", project_name: "Kitchen" }},
      ];
      globalThis.fetch = async (path, options = {{}}) => {{
        const value = String(path);
        const method = options.method || "GET";
        const body = options.body ? JSON.parse(options.body) : null;
        calls.push({{ method, path: value, body }});
        if (value.startsWith("/gui/api/stream")) return reply({{}}, 400);
        if (value === "/gui/api/inbox/policy") {{
          return reply({{ enabled: policyEnabled, reason: policyEnabled ? "" : "Paused by the operator." }});
        }}
        if (value.startsWith("/gui/api/threads/runs/")) return reply({{ status: runStatus, cursor: 2, entries: runEntries }});
        if (value === "/gui/api/runs/run-1/document") return reply({{ detail: "none" }}, 404);
        if (value === "/gui/api/runs/run-1/messages" && method === "POST") return reply({{ created: true }});
        if (value === "/gui/api/offices") return reply({{ offices: [{{ id: "bakery", name: "Bakery" }}] }});
        if (value === "/gui/api/bundles") return reply([{{ name: "general" }}]);
        if (value.startsWith("/gui/api/workflows")) return reply([]);
        if (value === "/gui/api/connections") return reply({{ connections: [] }});
        if (value.startsWith("/gui/api/composer/options")) return reply({{ options: [] }});
        if (value.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fetch: " + method + " " + value);
      }};

      // 1. Active run with availability policy off keeps the bottom composer visible with a clear notice.
      setCurrentMode("simple");
      const root = document.createElement("div");
      location._hash = "#new/run/run-1";
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => root.textContent.includes("Podrás escribir cuando termine."), 5000, "disabled notice");   // UX-T10
      const rawReasonShown = root.textContent.includes("Paused by the operator.");
      const disabledComposer = allElements(root).find((node) => hasClass(node, "thread-composer"));
      const disabledText = allElements(root).find((node) => node.id === "thread-inbox-text");
      const appsLink = allElements(disabledComposer).find((node) => node.localName === "a" && node.getAttribute("href") === "#apps");
      const disabledSend = allElements(disabledComposer).find((node) => hasClass(node, "ns-send"));
      const disabledShape = hasClass(allElements(disabledComposer).find((node) => hasClass(node, "thread-inbox")), "ns-composer");
      const disabledRecipient = allElements(disabledComposer).find((node) => hasClass(node, "thread-inbox"))?.getAttribute("aria-label");
      const disabledControls = allElements(disabledComposer).some((node) => hasClass(node, "ns-box-controls"));
      const describedHere = (button) => {{
        const ids = (button?.getAttribute("aria-describedby") || "").split(" ").filter(Boolean);
        return ids.length > 0 && ids.every((id) => allElements(root).some((node) => node.id === id));
      }};
      const disabledHelpFound = describedHere(disabledSend);
      const disabledRecipientShown = disabledComposer.textContent.includes("Para: la oficina");
      render(null, root);

      // 2. Active run with availability policy on posts inbox message as before.
      policyEnabled = true;
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => {{
        const box = allElements(root).find((node) => node.id === "thread-inbox-text");
        return Boolean(box && !box.disabled);
      }}, 5000, "enabled inbox box");
      const activeBox = allElements(root).find((node) => node.id === "thread-inbox-text");
      activeBox.value = "Keep going";
      activeBox.emit("input", {{ target: activeBox, currentTarget: activeBox }});
      await waitUntil(() => {{
        const button = allElements(root).find((node) => hasClass(node, "ns-send"));
        return Boolean(button && !button.disabled);
      }}, 5000, "enabled inbox send");
      const activeSend = allElements(root).find((node) => hasClass(node, "ns-send"));
      const activeShape = hasClass(allElements(root).find((node) => hasClass(node, "thread-inbox")), "ns-composer");
      const activeRecipient = allElements(root).find((node) => hasClass(node, "thread-inbox"))?.getAttribute("aria-label");
      const activeKind = allElements(root).find((node) => node.id === "thread-inbox-kind");
      const readyKind = Boolean(activeKind) && activeKind.value === "note";
      const activeHelpFound = describedHere(activeSend);
      const activeRecipientShown = allElements(root).find((node) => hasClass(node, "thread-composer")).textContent.includes("Para: la oficina");
      activeSend.emit("click", {{ target: activeSend, currentTarget: activeSend }});
      await waitUntil(() => calls.some((c) => c.method === "POST" && c.path === "/gui/api/runs/run-1/messages"), 5000, "inbox post");
      await waitUntil(() => allElements(root).find((node) => node.id === "thread-inbox-text")?.value === "", 5000, "note cleared");
      const postsAfterNote = calls.filter((c) => c.method === "POST" && c.path === "/gui/api/runs/run-1/messages").length;
      const adjustKind = allElements(root).find((node) => node.id === "thread-inbox-kind");
      adjustKind.value = "adjust";
      adjustKind.emit("change", {{ target: adjustKind, currentTarget: adjustKind }});
      const adjustBox = allElements(root).find((node) => node.id === "thread-inbox-text");
      adjustBox.value = "Adjust the draft";
      adjustBox.emit("input", {{ target: adjustBox, currentTarget: adjustBox }});
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "ns-send") && !node.disabled), 5000, "adjust send");
      allElements(root).find((node) => hasClass(node, "ns-send")).emit("click");
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "thread-inbox-confirm")), 5000, "adjust confirmation");
      const confirmBeforePost = calls.filter((c) => c.method === "POST" && c.path === "/gui/api/runs/run-1/messages").length === postsAfterNote;
      const confirmButton = allElements(root).find((node) => node.localName === "button" && hasClass(node, "danger"));
      confirmButton.emit("click");
      await waitUntil(() => calls.filter((c) => c.method === "POST" && c.path === "/gui/api/runs/run-1/messages").length === postsAfterNote + 1, 5000, "confirmed adjust post");
      const confirmedKind = calls.filter((c) => c.method === "POST" && c.path === "/gui/api/runs/run-1/messages").at(-1)?.body?.kind;
      render(null, root);

      // 3. A waiting run keeps the person's request, review bubble, and composer together.
      runStatus = "waiting_human";
      runEntries = [
        {{ seq: 1, kind: "user_message", message_kind: "initial", text: "Write a short post" }},
        {{ seq: 2, kind: "waiting", reason: "review", text: "Waiting: review" }},
      ];
      render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
      await waitUntil(() => allElements(root).some((node) => hasClass(node, "thread-msg-user")) &&
        allElements(root).some((node) => hasClass(node, "thread-waiting")) &&
        allElements(root).some((node) => hasClass(node, "thread-composer") &&
          allElements(node).some((child) => hasClass(child, "ns-send"))), 5000, "waiting conversation");
      const waitingVisible = allElements(root).some((node) => hasClass(node, "thread-msg-user")) &&
        allElements(root).some((node) => hasClass(node, "thread-waiting")) &&
        allElements(root).some((node) => hasClass(node, "thread-composer") && allElements(node).some((child) => hasClass(child, "ns-send")));
      render(null, root);

      // 4. Terminal run with policy off enables follow-up into #new via NewSession without any automatic POST /gui/api/runs.
      policyEnabled = false;
      runStatus = "completed";
      runEntries = [
        {{ seq: 1, kind: "launched", workflow_id: "weekly_menu", project_name: "Kitchen" }},
        {{ seq: 2, kind: "final", status: "completed", text: "Run completed", output: "Done" }},
      ];
      calls.length = 0;
      setLanguage("en");
      location._hash = "#new/run/run-1";
      render(html`<${{NewSession}} token="fake" mock=${{true}} />`, root);
      await waitUntil(() => {{
        const box = allElements(root).find((node) => node.id === "thread-inbox-text");
        return Boolean(box && !box.disabled);
      }}, 5000, "terminal follow-up composer");
      const terminalText = root.textContent;
      const followBox = allElements(root).find((node) => node.id === "thread-inbox-text");
      followBox.value = "Add Friday snacks";
      followBox.emit("input", {{ target: followBox, currentTarget: followBox }});
      await waitUntil(() => {{
        const button = allElements(root).find((node) => hasClass(node, "ns-send"));
        return Boolean(button && !button.disabled);
      }}, 5000, "enabled follow-up send");
      const followBtn = allElements(root).find((node) => hasClass(node, "ns-send"));
      const followShape = hasClass(allElements(root).find((node) => hasClass(node, "thread-inbox")), "ns-composer");
      const followControls = allElements(root).some((node) => hasClass(node, "ns-box-controls"));
      const followLabel = allElements(root).find((node) => hasClass(node, "thread-inbox"))?.getAttribute("aria-label");
      const followHelpFound = describedHere(followBtn);
      setCurrentMode("advanced");   // UX-T07: the board project of the Coordinator's «＋» (simple mode shows it only with an office)
      followBtn.emit("click", {{ target: followBtn, currentTarget: followBtn }});
      await waitUntil(() => location.hash === "#new" && allElements(root).find((node) => node.id === "ns-composer-input")?.value === "Add Friday snacks", 5000, "navigate to #new");
      const nsTextarea = allElements(root).find((node) => node.id === "ns-composer-input");
      const nsPlus = allElements(root).find((node) => hasClass(node, "ns-plus"));
      nsPlus.emit("click", {{ target: nsPlus }});
      await waitUntil(() => Boolean(allElements(root).find((node) => node.id === "ns-project-select")), 5000, "prefilled project in plus menu");
      const nsProject = allElements(root).find((node) => node.id === "ns-project-select");
      const nsOffice = allElements(root).find((node) => node.id === "ns-office-select");
      const whereEl = allElements(root).find((node) => hasClass(node, "ns-where"));
      const postCallsBeforeSubmit = calls.filter((c) => c.method === "POST");
      const prefilled = {{
        hash: location.hash,
        draft: nsTextarea?.value || "",
        project: nsProject?.value || "",
        office: nsOffice?.value || "",
        where: whereEl?.textContent || "",
        nsText: root.textContent,
        postCount: postCallsBeforeSubmit.length,
      }};
      render(null, root);

      // 5. The draft was consumed once and is now the unsent text of #new, which waits there (UX-T34); terminal run without project leaves project empty.
      render(html`<${{NewSession}} token="fake" mock=${{true}} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => node.id === "ns-composer-input")), 5000, "remounted #new");
      const remountedDraft = allElements(root).find((node) => node.id === "ns-composer-input")?.value || "";
      render(null, root);

      runEntries = [
        {{ seq: 1, kind: "launched", workflow_id: "weekly_menu" }},
        {{ seq: 2, kind: "final", status: "failed", text: "Run failed", error: "err" }},
      ];
      location._hash = "#new/run/run-1";
      render(html`<${{NewSession}} token="fake" mock=${{true}} />`, root);
      await waitUntil(() => Boolean(allElements(root).find((node) => node.id === "thread-inbox-text")), 5000, "failed follow-up");
      const noProjBox = allElements(root).find((node) => node.id === "thread-inbox-text");
      noProjBox.value = "Retry without project";
      noProjBox.emit("input", {{ target: noProjBox, currentTarget: noProjBox }});
      await waitUntil(() => {{
        const button = allElements(root).find((node) => hasClass(node, "ns-send"));
        return Boolean(button && !button.disabled);
      }}, 5000, "enabled no-project send");
      const noProjBtn = allElements(root).find((node) => hasClass(node, "ns-send"));
      noProjBtn.emit("click", {{ target: noProjBtn, currentTarget: noProjBtn }});
      await waitUntil(() => location.hash === "#new" && allElements(root).find((node) => node.id === "ns-composer-input")?.value === "Retry without project", 5000, "navigate no project");
      const noProjDraft = allElements(root).find((node) => node.id === "ns-composer-input")?.value || "";
      const noProjSelect = allElements(root).find((node) => node.id === "ns-project-select")?.value || "";
      render(null, root);
      windowListeners.get("hashchange")?.clear();

      console.log(JSON.stringify({{
        disabledVisible: Boolean(disabledComposer) && Boolean(disabledText?.disabled) && !appsLink && Boolean(disabledSend?.disabled),
        sharedShape: disabledShape && activeShape && followShape && disabledControls && followControls,
        sendArrows: [disabledSend, activeSend, followBtn].every((button) => button?.textContent === "↑"),
        labels: [disabledSend, activeSend, followBtn].map((button) => button?.getAttribute("aria-label")),
        hasHelp: [disabledSend, activeSend, followBtn].every((button) => Boolean(button?.getAttribute("aria-describedby"))),
        readyKind,
        recipients: [disabledRecipient, activeRecipient],
        recipientShown: disabledRecipientShown || activeRecipientShown,
        helpFound: disabledHelpFound && activeHelpFound && followHelpFound,
        followLabel,
        confirmBeforePost,
        confirmedKind,
        waitingVisible,
        rawReasonShown,
        runLaunches: calls.filter((c) => c.method === "POST" && c.path === "/gui/api/runs").length,
        terminalHasCoordinator: terminalText.includes("To: the office"),
        terminalHidesIds: !terminalText.includes("run-1") && !terminalText.includes("weekly_menu"),
        prefilled,
        remountedDraft,
        noProjDraft,
        noProjSelect,
      }}));
    """
    result = subprocess.run(
        [NODE, *SPANISH_NAVIGATOR, "--input-type=module", "-e", script],
        capture_output=True, text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["disabledVisible"] is True
    assert data["rawReasonShown"] is False   # the notice is the GUI's own localized text, never the server's free text
    assert data["runLaunches"] == 0          # no follow-up ever starts a run by itself
    assert data["sharedShape"] is True
    assert data["sendArrows"] is True
    assert data["labels"] == ["Enviar", "Enviar", "Continue in a new session"]
    assert data["hasHelp"] is True
    assert data["readyKind"] is True
    assert all("Para: la oficina" in label for label in data["recipients"])
    assert data["recipientShown"] is False   # the recipient left the top of the box...
    # ...and, like the follow-up and next-boundary sentences, it stays in the box's accessible name.
    assert "Se leerá en la siguiente frontera de trabajo." in data["recipients"][1]
    assert "Opens a new session with this run's context." in data["followLabel"]
    assert data["helpFound"] is True         # each shared button points at a Help drawn in the same view
    assert data["confirmBeforePost"] is True
    assert data["confirmedKind"] == "adjust"
    assert data["waitingVisible"] is True
    assert data["terminalHasCoordinator"] is False
    assert data["terminalHidesIds"] is True
    assert data["prefilled"]["hash"] == "#new"
    assert data["prefilled"]["draft"] == "Add Friday snacks"
    assert data["prefilled"]["project"] == "Kitchen"
    assert data["prefilled"]["office"] == ""
    assert "Kitchen" in data["prefilled"]["where"]
    assert "run-1" not in data["prefilled"]["nsText"] and "weekly_menu" not in data["prefilled"]["nsText"]
    assert data["prefilled"]["postCount"] == 0
    assert data["remountedDraft"] == "Add Friday snacks"
    assert data["noProjDraft"] == "Retry without project"
    assert data["noProjSelect"] == ""

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI4-T04: the new-session composer, recent cards, and automatic effort preferences."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "multiagent" / "gui" / "static" / "js"
CSS = ROOT / "multiagent" / "gui" / "static" / "new-session.css"
HELP_EN = JS / "help-text-shell.js"
HELP_ES = ROOT / "multiagent" / "gui" / "static" / "i18n" / "es" / "shell.js"
NEW_SESSION_EN = ROOT / "multiagent" / "gui" / "static" / "i18n" / "en" / "new-session.js"
NEW_SESSION_ES = ROOT / "multiagent" / "gui" / "static" / "i18n" / "es" / "new-session.js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
def test_where_names_normal_and_sensitive_office_areas_in_dom():
    from tests.test_gui9_launch import DOM_PRELUDE

    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { setLanguage } = await import(__I18N__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setLanguage("en");
      setCurrentMode("simple");
      const reply = (payload) => ({ ok: true, status: 200, json: async () => payload });
      const results = [];
      for (const dataClass of ["non_sensitive", "sensitive"]) {
        location._hash = "#new/office/bakery/front";
        globalThis.fetch = async (path) => {
          if (path === "/gui/api/offices") return reply({ offices: [{ id: "bakery", name: "Bakery" }] });
          if (path === "/gui/api/offices/bakery") return reply({ id: "bakery", name: "Bakery", areas: [{ id: "front", name: "Front" }] });
          if (path === "/gui/api/offices/bakery/scene") return reply({ office: { id: "bakery" }, areas: [{ data_class: dataClass }] });
          if (path === "/gui/api/offices/bakery/privacy") return reply({ areas: [{ id: "front", data_class: dataClass, cloud_effective: dataClass !== "sensitive" }] });
          if (path === "/gui/api/connections") return reply({ connections: [] });
          if (path.startsWith("/gui/api/workflows")) return reply([]);
          if (path.startsWith("/gui/api/composer/options")) return reply({ options: [] });
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => {
          const where = allElements(root).find((node) => hasClass(node, "ns-where"));
          return where?.textContent.includes(dataClass === "sensitive" ? "Sensitive" : "Normal");
        }, 5000, dataClass + " where");
        results.push(allElements(root).find((node) => hasClass(node, "ns-where")).textContent);
        render(null, root);
      }
      console.log(JSON.stringify(results));
    """
    script = script.replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((ROOT / "multiagent" / "gui" / "static" / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    normal, sensitive = json.loads(result.stdout)
    assert "Bakery" in normal and "Front (Normal)" in normal
    assert "Bakery" in sensitive and "Front (Sensitive · Local only)" in sensitive


from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge


def test_home_composer_recent_cards_and_responsive_fit():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    assert 't("new_session.home_title")' in view
    assert '<${RecentConversations} recent=${recentRuns} simple=${false} />' in view      # UX-T09: advanced keeps it before the box; simple folds it
    assert 'href=${threadHref(run.id)}' in view and 't("new_session.continue_conversation")' in view
    assert 't("new_session.where")' in view and 't("new_session.test_run_no_cost")' in view
    # OFA-T17: the areas of an office are buttons with their names; touching one chooses it.
    assert "<${OfficeAreas} choices=${choices}" in view and "onPick=${touchArea}" in view
    assert 't("new_session.no_model_connect")' in view and 't("new_session.message_stays_local")' in view
    assert 't("new_session.return_at", { time: resetTime })' in view
    assert 't("new_session.keep_writing")' in view and 't("new_session.apps_agents")' in view
    assert 'label=${t("new_session.send")} topic="chat.send"' in view
    assert 'aria-label=${label}' in (JS / "composer-send.js").read_text(encoding="utf-8")
    assert "hidden=${conv.phase === \"confirm\"}" in view
    assert "GUI4-T04" in css
    assert ".ns-recent-card:nth-child(n + 3) { display: none; }" in css
    assert ".ns-recent-card:nth-child(n + 2) { display: none; }" in css
    assert "@media (max-height: 820px)" in css and "@media (max-height: 620px)" in css
    assert ".ns-recent-grid { display: none; }" in css
    assert "style=" not in view


def test_welcome_layout_keeps_the_composer_at_the_foot_and_recent_cards_clickable():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    assert 'class=${"ns" + (welcome ? " ns-welcome" : "")}' in view
    assert 'class="ns-home-mark"' in view and 'aria-label=${t("new_session.logo")}' in view
    assert 'class="ns-recent-card" href=${threadHref(run.id)}' in view
    assert 'run.title || run.project_name || t("new_session.conversation")' in view
    assert '.ns-welcome .ns-composer-shell { margin-top: auto;' in css
    assert 'min-height: calc(100dvh - 48px)' in css
    assert 'min-height: calc(100dvh - var(--bar-h) - 24px)' in css
    assert '.ns-composer { position: relative; bottom: auto; z-index: 1; }' not in css


def test_recent_grid_uses_full_width_for_one_card_and_two_columns_for_more():
    css = CSS.read_text(encoding="utf-8")
    assert ".ns-recent-grid:has(> .ns-recent-card:only-child) { grid-template-columns: minmax(0, 1fr); }" in css
    assert ".ns-recent-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert ".ns-recent-card:nth-child(n + 3) { display: none; }" in css
    assert ".ns-recent-card:nth-child(n + 2) { display: none; }" in css


@needs_node
def test_recent_cards_keep_run_links_arrow_and_view_all_link():
    # GUI5-T27 (fault 1a): «View all» opens «All conversations» (#sessions) in simple mode, where #runs is not shown, and
    # keeps #runs in advanced mode; the cards stay links to their threads in both.
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    component = re.search(r"function RecentConversations\(\{ recent, simple \}\) \{[\s\S]*?^\}", source, re.M)
    assert component is not None
    script = f"""
      import {{ html }} from {json.dumps((ROOT / "multiagent" / "gui" / "static" / "vendor" / "htm-preact-standalone.module.js").as_uri())};
      const RecentConversations = new Function("html", "t", "threadHref", "routeHref", "statusInfo", "Help", "helpFor", "errorText",
        {json.dumps(component.group(0))} + "; return RecentConversations;")(
        html, (key) => key === "new_session.view_all_conversations" ? "View all conversations" : key,
        (id) => "#new/run/" + id, (route) => "#" + route,
        () => ({{tone:"success",label:"Done"}}), () => null, () => ({{}}), (error) => error);
      const nodes = [];
      const visit = (node) => {{
        if (Array.isArray(node)) return node.forEach(visit);
        if (!node || typeof node !== "object") return;
        nodes.push(node);
        visit(node.props?.children);
      }};
      const render = (runs, simple) => {{ nodes.length = 0; visit(RecentConversations({{recent:{{runs}}, simple}})); return [...nodes]; }};
      const out = {{}};
      for (const [mode, simple] of [["simple", true], ["advanced", false]]) {{
        const one = render([{{id:"run-1",title:"First",status:"completed"}}], simple);
        const oneCards = one.filter((node) => node.props?.class === "ns-recent-card");
        const two = render([{{id:"run-1",title:"First",status:"completed"}},{{id:"run-2",title:"Second",status:"completed"}}], simple);
        const twoCards = two.filter((node) => node.props?.class === "ns-recent-card");
        out[mode] = {{
          oneHref:oneCards[0]?.props.href,
          twoHrefs:twoCards.map((node) => node.props.href),
          arrow:one.some((node) => node.props?.class === "ns-recent-arrow" && node.props?.["aria-hidden"] === "true"
            && node.props.children === "→"),
          viewAll:one.filter((node) => node.type === "a" && node.props.children === "View all conversations")
            .map((node) => node.props.href),
        }};
      }}
      console.log(JSON.stringify(out));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    for mode, view_all in (("simple", "#sessions"), ("advanced", "#runs")):
        assert out[mode] == {
            "oneHref": "#new/run/run-1",
            "twoHrefs": ["#new/run/run-1", "#new/run/run-2"],
            "arrow": True,
            "viewAll": [view_all],
        }, mode


@needs_node
@needs_edge
def test_recent_card_browser_focus_target_and_column_widths(tmp_path):
    script = r"""
      import { spawn } from "node:child_process";
      import { readFileSync } from "node:fs";
      import { createServer } from "node:net";
      const css = readFileSync(process.argv[1], "utf8");
      const edge = process.argv[2], profile = process.argv[3];
      const port = await new Promise((resolve) => {
        const server = createServer();
        server.listen(0, "127.0.0.1", () => {
          const value = server.address().port;
          server.close(() => resolve(value));
        });
      });
      const browser = spawn(edge, ["--headless=new", "--disable-gpu", "--no-first-run",
        `--remote-debugging-port=${port}`, "--remote-debugging-address=127.0.0.1",
        `--user-data-dir=${profile}`, "about:blank"], {stdio:"ignore"});
      let ws;
      try {
        let version;
        for (let i = 0; i < 150 && !version; i++) {
          try { version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise((resolve) => setTimeout(resolve, 100)); }
        }
        if (!version) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method:"PUT"})).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0;
        const pending = new Map();
        ws.onmessage = ({data}) => {
          const message = JSON.parse(data);
          if (pending.has(message.id)) {
            pending.get(message.id)(message);
            pending.delete(message.id);
          }
        };
        const send = (method, params = {}) => new Promise((resolve) => {
          const id = ++next;
          pending.set(id, resolve);
          ws.send(JSON.stringify({id, method, params}));
        }).then((message) => {
          if (message.error) throw new Error(`${method}: ${message.error.message}`);
          return message.result;
        });
        const evaluate = async (expression) => (await send("Runtime.evaluate",
          {expression, returnByValue:true})).result.value;
        await send("Page.enable");
        await send("Runtime.enable");
        const card = `<a class="ns-recent-card" href="#new/run/example"><div class="ns-recent-card-head">
          <strong>Example</strong><span class="ns-recent-end"><span class="ns-recent-status">Done</span>
          <span class="ns-recent-arrow" aria-hidden="true">→</span></span></div></a>`;
        const load = async (count, width, height) => {
          await send("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:width < 600});
          const page = `<meta name="viewport" content="width=device-width,initial-scale=1">
            <style>:root{--target:44px;--line:#ccc;--line-strong:#aaa;--panel:white;--text:black;
              --muted:#555;--hover:#eee;--accent:#333} ${css}</style>
            <div class="ns-welcome"><section class="ns-recent"><div class="ns-recent-head">Recent conversations</div>
              <div class="ns-recent-grid">${card.repeat(count)}</div></section></div>`;
          await send("Page.navigate", {url:"data:text/html;charset=utf-8," + encodeURIComponent(page)});
          for (let i = 0; i < 600; i++) {
            if (await evaluate(`document.querySelectorAll('.ns-recent-card').length`) === count) break;
            await new Promise((resolve) => setTimeout(resolve, 50));
          }
          await send("Input.dispatchKeyEvent", {type:"keyDown",key:"Tab",code:"Tab",windowsVirtualKeyCode:9});
          await send("Input.dispatchKeyEvent", {type:"keyUp",key:"Tab",code:"Tab",windowsVirtualKeyCode:9});
          return evaluate(`(() => {
            const grid = document.querySelector('.ns-recent-grid');
            const cards = [...grid.querySelectorAll('.ns-recent-card')];
            const first = cards[0], style = getComputedStyle(first);
            return {gridWidth:grid.getBoundingClientRect().width,
              cardWidth:first.getBoundingClientRect().width,
              cardHeight:first.getBoundingClientRect().height,
              decoration:style.textDecorationLine,
              titleAlign:getComputedStyle(first.querySelector('strong')).textAlign,
              headAlign:getComputedStyle(document.querySelector('.ns-recent-head')).textAlign,
              outlineStyle:style.outlineStyle,
              outlineWidth:parseFloat(style.outlineWidth),
              focused:document.activeElement === first,
              secondVisible:cards[1] ? getComputedStyle(cards[1]).display !== 'none' : false,
              secondLeft:cards[1] ? cards[1].getBoundingClientRect().left : null,
              firstLeft:first.getBoundingClientRect().left,
              fits:document.documentElement.scrollWidth <= innerWidth};
          })()`);
        };
        console.log(JSON.stringify({one:await load(1,1280,800),
          two:await load(2,1280,800),mobile:await load(2,390,844)}));
      } finally {
        ws?.close();
        await closeEdge(browser, port);
      }
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_CLOSE_JS + script, str(CSS), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=45,
    )
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)
    for case in measured.values():
        assert case["decoration"] == "none" and case["titleAlign"] == "left" and case["headAlign"] == "left"
        assert case["focused"] and case["outlineStyle"] != "none" and case["outlineWidth"] >= 2
        assert case["cardHeight"] >= 44 and case["fits"]
    assert abs(measured["one"]["cardWidth"] - measured["one"]["gridWidth"]) <= 1
    assert measured["two"]["secondVisible"]
    assert measured["two"]["secondLeft"] > measured["two"]["firstLeft"]
    assert not measured["mobile"]["secondVisible"]
    assert abs(measured["mobile"]["cardWidth"] - measured["mobile"]["gridWidth"]) <= 1


def test_conversation_log_stays_mounted_before_the_first_message():
    # A live region must be in the page before its first message, or screen readers may not announce it. Empty, it
    # leaves the flex flow, so the welcome view gains no gap from it.
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    assert '\n    <${Messages} messages=${shownMessages} />' in view      # OFA-T14: conv.messages, less «ready» while an error shows
    assert 'conv.messages.length > 0 && html`<${Messages}' not in view
    assert 'shownMessages.length > 0 && html`<${Messages}' not in view
    assert 'class="ns-thread" role="log"' in view
    assert ".ns-thread:empty { position: absolute; }" in css


def test_help_and_new_session_text_uses_system_catalog_wording():
    for path in (HELP_EN, HELP_ES, NEW_SESSION_EN, NEW_SESSION_ES):
        text = path.read_text(encoding="utf-8").lower()
        assert "general bundle" not in text
        assert "paquete general" not in text


@needs_node
def test_limit_banner_fallback_focuses_composer_and_has_one_help_topic():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    component = re.search(r"function LimitBanner\(\{[^\n]*\}\) \{[\s\S]*?^\}", source, re.M)
    assert component is not None
    script = f"""
      import {{ html }} from {json.dumps((ROOT / "multiagent" / "gui" / "static" / "vendor" / "htm-preact-standalone.module.js").as_uri())};
      const source = {json.dumps(component.group(0))};
      const Help = () => null;
      const LimitBanner = new Function("html", "t", "buildLimitNotice", "limitTimeText", "helpFor", "routeHref", "Help",
        source + "; return LimitBanner;")(html, (key) => ({{
          "new_session.limit_reached": "Limit reached",
          "new_session.limit_text_stays": "Text stays here",
          "new_session.return_when_reset": "Return when the limit resets",
          "new_session.keep_writing": "Keep writing",
          "new_session.apps_agents": "Apps and agents",
        }}[key] || key), (notice) => notice, () => null, () => ({{}}), () => "/apps", Help);
      const tree = LimitBanner({{notice:{{text:"Limit reached", suggestions:[]}}, connections:{{}}, busy:false}});
      const nodes = [];
      const walk = (node) => {{
        if (Array.isArray(node)) return node.forEach(walk);
        if (!node || typeof node !== "object") return;
        nodes.push(node);
        walk(node.props?.children);
      }};
      const text = (node) => node == null || typeof node === "boolean" ? ""
        : Array.isArray(node) ? node.map(text).join("")
        : typeof node === "object" ? text(node.props?.children) : String(node);
      walk(tree);
      const keep = nodes.find((node) => node.type === "button" && text(node).includes("Keep writing"));
      let focused = 0;
      globalThis.document = {{getElementById(id) {{
        if (id !== "ns-composer-input") throw new Error("Unexpected focus target: " + id);
        return {{focus() {{ focused += 1; }}}};
      }}}};
      keep.props.onClick();
      console.log(JSON.stringify({{
        button: Boolean(keep),
        focused,
        limitHelpCount: nodes.filter((node) => node.type === Help && node.props.topic === "chat.limit_notice").length,
      }}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"button": True, "focused": 1, "limitHelpCount": 1}


@needs_node
def test_mock_test_run_notice_and_preview_preferences_do_not_retrigger_effect():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    where_start = source.index('<div class="ns-where"')
    where = source[where_start:source.index("</div>`}", where_start)]
    notice = re.search(r"\$\{(mock && html`(?:<>)?.*?new_session\.test_run_no_cost.*?(?:</>)?`)\}", where, re.S)
    assert notice is not None
    script = f"""
      import {{ html }} from {json.dumps((ROOT / "multiagent" / "gui" / "static" / "vendor" / "htm-preact-standalone.module.js").as_uri())};
      const noCostNotice = new Function("mock", "html", "t",
        "return " + {json.dumps(notice.group(1))} + ";");
      const shown = noCostNotice(true, html, (key) => key === "new_session.test_run_no_cost" ? "No-cost test" : key);
      const hidden = noCostNotice(false, html, (key) => key === "new_session.test_run_no_cost" ? "No-cost test" : key);
      const nodes = [];
      const walk = (node) => {{
        if (Array.isArray(node)) return node.forEach(walk);
        if (!node || typeof node !== "object") return;
        nodes.push(node);
        walk(node.props?.children);
      }};
      const text = (node) => node == null || typeof node === "boolean" ? ""
        : Array.isArray(node) ? node.map(text).join("")
        : typeof node === "object" ? text(node.props?.children) : String(node);
      walk(shown);
      console.log(JSON.stringify({{
        shown: nodes.some((node) => node.type === "span" && node.props.class === "ns-where-separator")
          && nodes.some((node) => node.type === "span" && text(node) === "No-cost test"),
        hidden: hidden === false,
      }}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"shown": True, "hidden": True}
    effect_start = source.index("// The summary:")
    effect = source[effect_start:source.index("const currentOfficeDetail", effect_start)]
    dependencies = re.search(r"\}, \[(.*?)\]\);", effect, re.S)
    assert dependencies is not None
    assert "automaticPreferences" not in dependencies.group(1)
    assert "token" in dependencies.group(1)
    effect_script = f"""
      const effectSource = {json.dumps(effect)};
      const runPreview = async (effort) => {{
        const key = "bundle|wf";
        const routing = {{steps:[{{step_id:"answer",status:"selected",effort_options:["medium","high","max"]}}]}};
        const automaticRouting = {{current:{{workflowKey:key,routing}}}};
        const automaticPreferences = {{current:{{workflowKey:key,effort:"medium",values:{{}}}}}};
        const conv = {{phase:"confirm",workflow:{{id:"wf",bundle:"bundle"}},answers:{{}},inputNames:[]}};
        let callback, dependencies;
        const calls = [];
        const setup = new Function("useEffect","conv","mode","sensitiveSelection","currentWorkflowKey",
          "automaticModel","automaticEffort","automaticRouting","automaticPreferences","previewWorkflowKey",
          "preview","routingOverrides","token","ticket","runBody","automaticEffortPreferences",
          "mergeRoutingPreferences","setPreview","setPreviewWorkflowKey","setPreviewError","setPreviewing",
          "apiPost","asError", effectSource);
        setup((fn,deps) => {{ callback=fn; dependencies=deps; }}, conv, "auto", false, key, true, effort,
          automaticRouting, automaticPreferences, "", null, {{}}, "fake-token", {{current:0}},
          (state) => ({{workflow_id:state.workflow.id,bundle:state.workflow.bundle,inputs:{{}}}}),
          (current, value) => Object.fromEntries((current?.steps || [])
            .filter((step) => step.step_id && step.status !== "function" && step.effort_options.includes(value))
            .map((step) => [step.step_id, {{effort:value}}])),
          (automatic, overrides) => ({{...automatic,...overrides}}), () => {{}}, () => {{}}, () => {{}}, () => {{}},
          async (path, token, body) => {{
            calls.push({{path,token,body}});
            return {{routing}};
          }}, (failure) => failure);
        callback();
        await new Promise((resolve) => setTimeout(resolve, 0));
        return {{calls, dependencies}};
      }};
      const confirm = await runPreview("high");
      const changedEffort = await runPreview("max");
      console.log(JSON.stringify({{
        confirmCalls: confirm.calls.length,
        confirmPreferences: confirm.calls[0]?.body.routing_preferences,
        changedEffortCalls: changedEffort.calls.length,
        changedEffortPreferences: changedEffort.calls[0]?.body.routing_preferences,
        dependencyCount: confirm.dependencies.length,
      }}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", effect_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "confirmCalls": 1,
        "confirmPreferences": {"answer": {"effort": "high"}},
        "changedEffortCalls": 1,
        "changedEffortPreferences": {"answer": {"effort": "max"}},
        "dependencyCount": 9,
    }


def test_gui4_t04_mode_selector_and_single_model_labels_remain_accessible():
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    block = css.split("/* GUI4-T04 */", 1)[1]
    assert 'class="ns-box-select ns-mode-select"' in source
    assert 'class="ns-box-select ns-office-select"' in source
    assert 'class="ns-box-select ns-project-select"' in source
    assert ".ns-composer-context #ns-mode-select { max-width: 11rem; }" in block
    assert ".ns-box-select.ns-mode-select > label, .ns-picker-slot .ns-model-select > label" in block
    assert ".ns-box-select.ns-office-select > label, .ns-box-select.ns-project-select > label" in block
    help_es = (ROOT / "multiagent" / "gui" / "static" / "i18n" / "es" / "shell.js").read_text(encoding="utf-8")
    assert "Tu mensaje se queda escrito" in help_es


@needs_node
def test_auto_effort_uses_existing_step_preferences_and_option_reason_precedence():
    script = f"""
      Object.defineProperty(globalThis, "navigator", {{value:{{language:"es-MX"}}, configurable:true}});
      const model = await import({json.dumps((JS / "new-session-model.js").as_uri())});
      const picker = await import({json.dumps((JS / "model-picker-model.js").as_uri())});
      const routing = {{steps:[
        {{step_id:"answer",profile_id:"eco",status:"catalog_default",effort_options:["medium","high","max"]}},
        {{step_id:"no_profile",profile_id:null,status:"catalog_default",effort_options:["medium","high","max"]}},
        {{step_id:"function",status:"function",effort_options:["medium","high","max"]}},
        {{step_id:"unsupported",status:"catalog_default",effort_options:["low"]}},
      ]}};
      const connections = {{connections:[
        {{id:"gemini",enabled:true,available:false,reason:"quota_paused"}},
        {{id:"openai",enabled:true,available:true}},
      ]}};
      const reasons = picker.pickerGroups(connections, {{options:[
        {{id:"gemini",kind:"cloud",selectable:false,reason:"no_access"}},
        {{id:"openai",kind:"cloud",selectable:false,reason:"no_access"}},
      ]}});
      const localOnly = picker.pickerGroups(connections, {{options:[
        {{id:"gemini",kind:"cloud",selectable:false,reason:"local_only"}},
      ]}});
      console.log(JSON.stringify({{
        medium:model.automaticEffortPreferences(routing,"medium"),
        high:model.automaticEffortPreferences(routing,"high"),
        max:model.automaticEffortPreferences(routing,"max"),
        invalid:model.automaticEffortPreferences(routing,"low"),
        preserved:reasons.cloud.find((item)=>item.id==="gemini").reason,
        supplied:reasons.cloud.find((item)=>item.id==="openai").reason,
        local:localOnly.cloud.find((item)=>item.id==="gemini").reason,
      }}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert output["medium"] == {"answer": {"effort": "medium"}}
    assert output["high"] == {"answer": {"effort": "high"}}
    assert output["max"] == {"answer": {"effort": "max"}}
    assert output["invalid"] == {}
    assert output["preserved"].startswith("Límite alcanzado")
    assert output["supplied"] == "Sin acceso."
    assert output["local"] == "No disponible en un área solo local."


# -------- GUI5-T27: «New session» as the start screen to resume a project folder --------

FOLDER_OFFICE_ROUTES = r"""
      api.routes["GET /gui/api/offices"] = () => reply({ offices: [{ id: "bakery-01", name: "Bakery" }] });
      api.routes["GET /gui/api/offices/bakery-01"] = () => reply({ id: "bakery-01", name: "Bakery",
        areas: [{ id: "front-desk", name: "Front desk" }] });
      api.routes["GET /gui/api/offices/bakery-01/scene"] = () => reply({ office: { id: "bakery-01" },
        areas: [{ data_class: "non_sensitive" }] });
      api.routes["GET /gui/api/offices/bakery-01/privacy"] = () => reply({ areas: [{ id: "front-desk",
        data_class: "non_sensitive", cloud_effective: true }] });
      const LONG = "D:\\Projects\\Clients\\Example\\quarterly-reports-and-shared-drafts-for-every-regional-office-2027";
      api.folders = [
        folder("fld-1", "site-web", { office_id: "bakery-01", area_id: "front-desk", project_name: "Spring menu", mode: "single" }),
        folder("fld-2", "old-drive", { path: "E:\\old-drive", available: false, unavailable_reason: "drive_or_folder_missing",
          mode: "orchestrator" }),
        folder("fld-3", "notes", { mode: "single-executor", project_name: "Notes" }),
        folder("fld-4", "archive", { office_id: "gone-office", mode: "orchestrator", path: LONG }),
      ];
      api.sessions["fld-1"] = [
        { id: "claude:abc123", source: "claude", surface: "cli", native_id: "abc123", title: "Fix the header", status: "idle",
          updated_at: "2026-12-07T10:00:00Z", parent_id: null },
        { id: "claude:abc123:agent-1", source: "claude", surface: "cli", native_id: "agent-1", title: "", status: "idle",
          updated_at: "2026-12-07T10:00:00Z", parent_id: "claude:abc123" },
        { id: "framework:run-7", source: "framework", surface: "framework", native_id: "run-7", title: "ask_once",
          project_name: "Spring menu", status: "completed", updated_at: "2026-12-07T09:00:00Z", parent_id: null },
      ];
      const cards = (root) => allByClass(root, "ns-folder-card");
      const card = (root, name) => cards(root).find((node) => node.textContent.includes(name));
"""


@needs_node
def test_one_click_on_a_recent_folder_restores_its_context_and_lists_its_sessions():
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(FOLDER_OFFICE_ROUTES + r"""
      const root = await mount("en");
      await waitUntil(() => cards(root).length === 4, 5000, "four recent folders");
      const listed = cards(root).map((node) => ({ title: node.getAttribute("title"), text: node.textContent,
        tag: node.localName, badge: allElements(node).find((item) => hasClass(item, "ns-folder-card-badge"))?.textContent }));
      const section = byClass(root, "ns-folders").textContent;
      const globalList = Boolean(byClass(root, "ns-recent"));
      const before = calls.length;
      // An unreachable folder is never chosen: nothing is sent and the screen keeps its context.
      click(card(root, "old-drive"));
      await waitUntil(() => Boolean(byClass(root, "ns-folders-note")), 5000, "unavailable note");
      const unavailable = { note: byClass(root, "ns-folders-note").textContent, label: label(root), hash: location.hash,
        sent: calls.slice(before).map((call) => call.method + " " + call.path) };
      // One click on a reachable folder brings back its office, area, project and mode. OFA-T17: an office shows no folder, so what
      // was done in it is listed on «New chat», where the folder stays chosen.
      const start = calls.length;
      click(card(root, "site-web"));
      await waitUntil(() => location.hash === "#new/office/bakery-01/front-desk" && Boolean(byClass(root, "ns-office-chat"))
        && byClass(root, "ns-where").textContent.includes("Front desk"), 5000, "resumed in the office area");
      const folderInOffice = Boolean(byClass(root, "ns-folder-bar")) || root.textContent.includes("site-web");
      const modeValue = byId(root, "ns-mode-select")?.value ?? "single";   // UX-T07: simple mode has no mode select; an office area is a single session
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(byId(root, "ns-project-select")), 5000, "project select");
      const inOffice = { project: byId(root, "ns-project-select").value, where: byClass(root, "ns-where").textContent };
      location.hash = "#new";
      await waitUntil(() => label(root) === "Folder: site-web", 5000, "the folder is still chosen on New chat");
      await waitUntil(() => allByClass(root, "ns-folder-session").length === 2, 5000, "the folder's sessions");
      const rows = allByClass(root, "ns-folder-session").map((node) => ({ href: node.getAttribute("href"), text: node.textContent }));
      const resumed = { rows, modeValue, ...inOffice, folderInOffice,
        recentFolders: cards(root).length, globalList: Boolean(byClass(root, "ns-recent")),
        sessions: calls.filter((call) => call.path.startsWith("/gui/api/sessions")).map((call) => call.path),
        folderCalls: folderCalls(start), launches: calls.filter((call) => call.method === "POST" && !call.path.endsWith("/preview")).length };   // UX-T07: the screen with a model reads its previews at once
      render(null, root);
      console.log(JSON.stringify({ listed, section, globalList, unavailable, resumed }));
    """)
    names = [card["text"] for card in out["listed"]]
    assert [card["title"] for card in out["listed"]] == [
        r"D:\Projects\Clients\Example\site-web", r"E:\old-drive", r"D:\Projects\Clients\Example\notes",
        r"D:\Projects\Clients\Example\quarterly-reports-and-shared-drafts-for-every-regional-office-2027"]
    assert all(card["tag"] == "button" for card in out["listed"])
    assert "site-web" in names[0] and "Bakery" in names[0] and "Single session" in names[0]
    assert [card["badge"] for card in out["listed"]] == ["Read only", "Unavailable", "Read only", "Read only"]
    # UX-T42: simple mode has no «Coordinator»; an office that is no longer installed is not «the whole office» either.
    assert "Chat with one app" in names[2] and "Coordinator" not in names[3] and "The whole office" not in names[3]
    assert "+ Choose folder…" in out["section"] and "Recent folders" in out["section"]
    # Simple mode shows no internal key or id: no folder id, no office id, no mode key.
    assert not re.search(r"fld-\d|bakery-01|gone-office|single-executor|orchestrator", out["section"]), out["section"]
    assert out["globalList"] is True
    assert out["unavailable"] == {
        "note": "old-drive cannot be reached now: its drive or folder is missing. Connect it, or choose another folder.",
        "label": "Folder: choose a project folder…", "hash": "#new", "sent": []}
    resumed = out["resumed"]
    assert resumed["folderCalls"] == [["PATCH", "/gui/api/project-folders/fld-1", {"touch": True}]]
    assert resumed["modeValue"] == "single" and resumed["project"] == "Spring menu" and resumed["folderInOffice"] is False
    assert resumed["sessions"] == ["/gui/api/sessions?folder_id=fld-1&limit=6"]
    assert [row["href"] for row in resumed["rows"]] == ["#sessions/claude%3Aabc123", "#new/run/run-7"]
    assert "Fix the header" in resumed["rows"][0]["text"] and "Claude" in resumed["rows"][0]["text"]
    assert "Spring menu" in resumed["rows"][1]["text"] and "ask_once" not in resumed["rows"][1]["text"]
    assert resumed["recentFolders"] == 0 and resumed["globalList"] is True
    assert "Bakery" in resumed["where"] and "Front desk" in resumed["where"]
    assert resumed["launches"] == 0


@needs_node
def test_a_resumed_executor_folder_chooses_no_executor_and_a_missing_office_degrades_to_new_session():
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(FOLDER_OFFICE_ROUTES + r"""
      api.connections = [{ id: "codex_cli", enabled: true, available: true }];
      api.executors = [{ executor_id: "codex_cli", available: true, models: ["gpt-test"], efforts: [] }];
      const executorRoot = await mount("en");
      await waitUntil(() => cards(executorRoot).length === 4, 5000, "four recent folders");
      click(card(executorRoot, "notes"));
      // GUI5-T36: Codex is a row of the executor menu, not a radio input; UX-T33: the chosen app is the current one of the list.
      const radio = () => allElements(executorRoot).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      await waitUntil(() => label(executorRoot) === "Folder: notes" && radio() && radio().getAttribute("aria-disabled") !== "true",
        5000, "executor session");
      const executor = { title: byClass(executorRoot, "ns-title").textContent, checked: radio().getAttribute("aria-current") === "true",
        hash: location.hash,
        posts: calls.filter((call) => call.method === "POST").map((call) => call.path) };
      render(null, executorRoot);
      const officeRoot = await mount("en");
      await waitUntil(() => cards(officeRoot).length === 4, 5000, "four recent folders again");
      click(card(officeRoot, "archive"));
      await waitUntil(() => label(officeRoot) === "Folder: archive", 5000, "archive chosen");
      await pause(60);
      const missing = { hash: location.hash, mode: byId(officeRoot, "ns-mode-select")?.value ?? (byId(officeRoot, "ns-executor-trigger") || byId(officeRoot, "ns-single-model-trigger") ? "orchestrator" : "none"),   // UX-T07: no office in simple mode is the app session, not the Coordinator
        notes: allElements(officeRoot).filter((node) => hasClass(node, "message")).map((node) => node.textContent) };
      render(null, officeRoot);
      console.log(JSON.stringify({ executor, missing }));
    """)
    assert out["executor"] == {"title": "New chat", "checked": True, "hash": "#new", "posts": []}   # UX-T07: the box opens on an app already chosen (not turned on: nothing was posted)
    assert out["missing"]["hash"] == "#new" and out["missing"]["mode"] == "orchestrator"
    assert "That office is no longer available." in out["missing"]["notes"]


@needs_node
def test_the_chosen_folder_is_remembered_by_its_id_after_a_reload_and_forgotten_once_removed():
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(r"""
      const memory = new Map();
      window.localStorage = { getItem: (key) => (memory.has(key) ? memory.get(key) : null),
        setItem: (key, value) => { memory.set(key, String(value)); }, removeItem: (key) => { memory.delete(key); } };
      api.folders = [folder("fld-1", "site-web")];
      const first = await mount("en");
      await waitUntil(() => allByClass(first, "ns-folder-card").length === 1, 5000, "one recent folder");
      click(allByClass(first, "ns-folder-card")[0]);
      await waitUntil(() => label(first) === "Folder: site-web", 5000, "chosen");
      const stored = [...memory.entries()];
      render(null, first);
      const second = await mount("en");
      await waitUntil(() => label(second) === "Folder: site-web", 5000, "the folder after a reload");
      const reloaded = { cards: allByClass(second, "ns-folder-card").length, where: byClass(second, "ns-where").textContent };
      render(null, second);
      api.folders = [];
      const third = await mount("en");
      // The list is read (empty now): the stored id is forgotten, never turned into a folder.
      await waitUntil(() => byClass(third, "ns-folders")?.textContent.includes("No folders yet."), 5000, "empty recent folders");
      await pause(60);
      const gone = { label: label(third), stored: [...memory.entries()] };
      render(null, third);
      console.log(JSON.stringify({ stored, reloaded, gone }));
    """)
    assert ["multiagent.gui.new-session-folder", "fld-1"] in out["stored"]
    assert not [value for _key, value in out["stored"] if "\\" in value or "site-web" in value]
    assert out["reloaded"]["cards"] == 0 and "Folder: site-web" in out["reloaded"]["where"]
    assert out["gone"]["label"] == "Folder: choose a project folder…"
    assert dict(out["gone"]["stored"]).get("multiagent.gui.new-session-folder", "") == ""


@needs_node
def test_a_folder_that_cannot_be_reached_is_never_chosen_after_a_reload_or_by_a_resume():
    # A folder kept by its id but unreachable at the reload is not chosen (the id stays, so it comes back once its drive is
    # connected); a folder that became unreachable after the list was read is not chosen by its card either.
    from tests.test_gui_project_folders import run_folder_scene

    out = run_folder_scene(r"""
      const memory = new Map([["multiagent.gui.new-session-folder", "fld-1"]]);
      window.localStorage = { getItem: (key) => (memory.has(key) ? memory.get(key) : null),
        setItem: (key, value) => { memory.set(key, String(value)); }, removeItem: (key) => { memory.delete(key); } };
      api.folders = [folder("fld-1", "old-drive", { path: "E:\\old-drive", available: false,
        unavailable_reason: "drive_or_folder_missing" })];
      const first = await mount("en");
      await waitUntil(() => allByClass(first, "ns-folder-card").length === 1, 5000, "the unreachable folder listed");
      await pause(60);
      const reload = { label: label(first), stored: memory.get("multiagent.gui.new-session-folder"),
        sessions: calls.filter((call) => call.path.startsWith("/gui/api/sessions")).length };
      render(null, first);
      api.folders = [folder("fld-2", "site-web")];
      api.routes["PATCH /gui/api/project-folders/fld-2"] = () => reply({ folder: folder("fld-2", "site-web",
        { available: false, unavailable_reason: "drive_or_folder_missing" }) });
      const second = await mount("en");
      await waitUntil(() => allByClass(second, "ns-folder-card").length === 1, 5000, "the reachable folder listed");
      click(allByClass(second, "ns-folder-card")[0]);
      await waitUntil(() => Boolean(byClass(second, "ns-folders-note")), 5000, "why it was not opened");
      await pause(60);
      const resumed = { label: label(second), note: byClass(second, "ns-folders-note").textContent, hash: location.hash,
        badge: byClass(second, "ns-folder-card-badge").textContent, stored: memory.get("multiagent.gui.new-session-folder") };
      render(null, second);
      console.log(JSON.stringify({ reload, resumed }));
    """)
    assert out["reload"] == {"label": "Folder: choose a project folder…", "stored": "fld-1", "sessions": 0}
    assert out["resumed"] == {
        "label": "Folder: choose a project folder…",
        "note": "site-web cannot be reached now: its drive or folder is missing. Connect it, or choose another folder.",
        "hash": "#new", "badge": "Unavailable", "stored": ""}   # fld-1 left the list; fld-2 was never stored


@needs_node
def test_a_launch_saves_the_context_it_used_on_the_folder():
    from tests.test_gui_project_folders import SINGLE_MODEL_SETUP, run_folder_scene

    out = run_folder_scene(SINGLE_MODEL_SETUP + r"""
      api.routes["POST /gui/api/runs"] = () => reply({ id: "run-1" });
      api.routes["POST /gui/api/executors/launch"] = () => reply({ task_id: "task-1", launch: { outcome: "started" },
        status: { task: { state: "submitted", status: "queued", sessions: [], attempts: [] } } });
      api.folders = [folder("fld-1", "site-web")];
      await chooseRow(root, 1, "site-web");
      type(root, "Write a summary");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });   // GUI5-T30: the box's ↑ (or Enter)
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "confirmation");
      windowListeners.get("hashchange")?.clear();     // the run thread is not part of this test
      const single = calls.length;
      click(buttonNamed(byClass(root, "ns-confirm"), "Launch"));
      await waitUntil(() => folderCalls(single).length > 0, 5000, "context saved after the single session");
      const singleCalls = folderCalls(single);
      click(byClass(root, "ns-plus"));
      await waitUntil(() => Boolean(buttonNamed(root, "Use an app")), 5000, "executor entry");   // UX-T07: plain name in simple mode
      click(buttonNamed(root, "Use an app"));
      // GUI5-T36: Codex is a row of the executor menu; its model is a radio in the panel the row opens.
      const radio = () => allElements(root).find((node) => node.getAttribute?.("data-executor") === "codex_cli");
      const codexModel = () => allElements(root).find((node) => node.getAttribute?.("data-kind") === "model"
        && node.getAttribute("data-value") === "gpt-test");
      await waitUntil(() => radio() && radio().getAttribute("aria-disabled") !== "true", 5000, "Codex can be chosen");
      click(radio());
      await waitUntil(() => Boolean(codexModel()), 5000, "Codex's models");
      click(codexModel());
      await waitUntil(() => byId(root, "ns-executor-trigger").textContent.includes("gpt-test"), 5000, "model");
      type(root, "Fix the page title");
      await pause();
      const executor = calls.length;
      // GUI5-T38: a read-only folder and nothing else that asks: «↑» is the approval and launches at once.
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });
      await waitUntil(() => folderCalls(executor).length > 0, 5000, "context saved after the executor launch");
      console.log(JSON.stringify({ singleCalls, executorCalls: folderCalls(executor) }));
      render(null, root);
    """)
    assert out["singleCalls"] == [["PATCH", "/gui/api/project-folders/fld-1",
                                   {"office_id": None, "area_id": None, "project_name": None, "mode": "single", "touch": True}]]
    assert out["executorCalls"] == [["PATCH", "/gui/api/project-folders/fld-1",
                                     {"office_id": None, "area_id": None, "mode": "single-executor", "touch": True}]]


@needs_node
def test_the_folder_says_it_only_groups_the_chat_in_coordinator_and_single_session():
    # Coordinator and Single session only link the conversation to the folder (gui/runs.py keeps folder_id as data): the
    # «Where» line and the single-session summary say so in English and Spanish; the executor summary keeps the permission.
    from tests.test_gui_project_folders import SINGLE_MODEL_SETUP, run_folder_scene

    out = run_folder_scene(r"""
      const where = {};
      for (const lang of ["en", "es"]) {
        api.folders = [folder("fld-1", "site-web", { permission: "write" })];
        const root = await mount(lang);
        await waitUntil(() => allByClass(root, "ns-folder-card").length === 1, 5000, "one folder in " + lang);
        click(allByClass(root, "ns-folder-card")[0]);
        await waitUntil(() => byClass(root, "ns-where").textContent.includes("site-web"), 5000, "where in " + lang);
        where[lang] = byClass(root, "ns-where").textContent;
        render(null, root);
      }
      console.log(JSON.stringify(where));
    """)
    assert "Folder: site-web (groups this conversation; agents do not work in it)" in out["en"]
    assert "Carpeta: site-web (agrupa esta conversación; los agentes no trabajan en ella)" in out["es"]
    assert "Can edit" not in out["en"] and "Puede editar" not in out["es"]
    summary = run_folder_scene(SINGLE_MODEL_SETUP + r"""
      api.folders = [folder("fld-1", "site-web", { permission: "write" })];
      await chooseRow(root, 1, "site-web");
      type(root, "Write a summary");
      await pause();
      byClass(root, "ns-composer").emit("submit", { target: byClass(root, "ns-composer") });   // GUI5-T30: the box's ↑ (or Enter)
      await waitUntil(() => Boolean(byClass(root, "ns-confirm")), 5000, "confirmation");
      console.log(JSON.stringify(paragraphs(byClass(root, "ns-confirm"))));
      render(null, root);
    """)
    assert "Folder: site-web (groups this conversation; agents do not work in it)" in summary


def test_folder_help_says_where_agents_work_in_each_mode():
    english = HELP_EN.read_text(encoding="utf-8")
    spanish = HELP_ES.read_text(encoding="utf-8")
    en_hint = re.search(r'"chat\.folder": \{\s*"title": "[^"]*",\s*"hint": "([^"]*)"', english)[1]
    es_hint = re.search(r'"help\.chat\.folder": \{\s*"title": "[^"]*",\s*"hint": "([^"]*)"', spanish)[1]
    assert en_hint == ("An app works here, read only until you allow edits; "
                       "Coordinator and Single session just group the chat.")
    assert es_hint == ("Aquí trabaja una app (solo lee si no permites editar); "
                       "Coordinador y Sesión única solo agrupan la charla.")
    assert "the folder agents work in" not in en_hint.lower() and len(en_hint) <= 110 and len(es_hint) <= 110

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
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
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


needs_edge = pytest.mark.skipif(not EDGE.is_file(), reason="Edge is required for browser geometry")


def test_home_composer_recent_cards_and_responsive_fit():
    view = (JS / "new-session.js").read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    assert 't("new_session.home_title")' in view
    assert '<${RecentConversations} recent=${recentRuns} />' in view
    assert 'href=${threadHref(run.id)}' in view and 't("new_session.continue_conversation")' in view
    assert 't("new_session.where")' in view and 't("new_session.test_run_no_cost")' in view
    assert 't("new_session.start_with_office")' in view and "onPick=${typing}" in view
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
    source = (JS / "new-session.js").read_text(encoding="utf-8")
    component = re.search(r"function RecentConversations\(\{ recent \}\) \{[\s\S]*?^\}", source, re.M)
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
      const render = (runs) => {{ nodes.length = 0; visit(RecentConversations({{recent:{{runs}}}})); return [...nodes]; }};
      const one = render([{{id:"run-1",title:"First",status:"completed"}}]);
      const oneCards = one.filter((node) => node.props?.class === "ns-recent-card");
      const two = render([{{id:"run-1",title:"First",status:"completed"}},{{id:"run-2",title:"Second",status:"completed"}}]);
      const twoCards = two.filter((node) => node.props?.class === "ns-recent-card");
      console.log(JSON.stringify({{
        oneHref:oneCards[0]?.props.href,
        twoHrefs:twoCards.map((node) => node.props.href),
        arrow:one.some((node) => node.props?.class === "ns-recent-arrow" && node.props?.["aria-hidden"] === "true"
          && node.props.children === "→"),
        viewAll:one.some((node) => node.type === "a" && node.props.href === "#runs"
          && node.props.children === "View all conversations"),
      }}));
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "oneHref": "#new/run/run-1",
        "twoHrefs": ["#new/run/run-1", "#new/run/run-2"],
        "arrow": True,
        "viewAll": True,
    }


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
          await send("Page.navigate", {url:"data:text/html," + encodeURIComponent(page)});
          for (let i = 0; i < 20; i++) {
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
        browser.kill();
      }
    """
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", script, str(CSS), str(EDGE), str(tmp_path / "edge-profile")],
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
    assert '<${Messages} messages=${conv.messages} />' in view
    assert 'conv.messages.length > 0 && html`<${Messages}' not in view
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
        {{step_id:"answer",status:"catalog_default",effort_options:["medium","high","max"]}},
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

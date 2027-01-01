# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The new-session composer keeps its context and controls usable at phone widths."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "multiagent" / "gui" / "static"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
from edge_gate import EDGE, EDGE_CLOSE_JS, needs_edge


@needs_node
def test_context_controls_and_help_reachable_in_both_modes_with_or_without_office():
    from tests.test_gui9_launch import DOM_PRELUDE

    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      const reply = payload => ({ok:true,status:200,json:async () => payload});
      const results = [];
      for (const mode of ["advanced"]) for (const office of [false, true]) {   // UX-T07: simple has no mode select; its box is in test_ux_t07
        setCurrentMode(mode);
        location._hash = "#new";
        globalThis.fetch = async path => {
          if (path === "/gui/api/offices") return reply({offices:office ? [{id:"bakery",name:"Bakery"}] : []});
          if (path === "/gui/api/bundles") return reply([]);
          if (path.startsWith("/gui/api/workflows")) return reply([]);
          if (path === "/gui/api/connections") return reply({connections:[]});
          if (path.startsWith("/gui/api/composer/options")) return reply({options:[]});
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => Boolean(allElements(root).find(node => hasClass(node,"ns-auto-trigger"))),
          5000, "model control");
        if (office) await waitUntil(() => Boolean(allElements(root).find(node => node.id === "ns-office-select")),
          5000, "office control");
        const shell = allElements(root).find(node => hasClass(node,"ns-composer-shell"));
        const context = allElements(shell).find(node => hasClass(node,"ns-composer-context"));
        const form = allElements(shell).find(node => hasClass(node,"ns-composer"));
        const bar = allElements(form).find(node => hasClass(node,"ns-box-controls"));
        const officeSelect = allElements(context).find(node => node.id === "ns-office-select");
        const modeSelect = allElements(context).find(node => node.id === "ns-mode-select");
        const plus = allElements(bar).find(node => hasClass(node,"ns-plus"));
        const model = allElements(bar).find(node => hasClass(node,"ns-auto-trigger"));
        const send = allElements(bar).find(node => hasClass(node,"ns-send"));
        const barControls = allElements(bar).filter(node => ["button","select"].includes(node.localName));
        const slots = allElements(bar).filter(node => hasClass(node,"ns-control-slot"));
        // UX-T04: the «?» of the box sit in one row under it, no longer under each control.
        const helpButtons = allElements(allElements(shell).find(node => hasClass(node,"ns-composer-help")))
          .filter(node => hasClass(node,"help-toggle"));
        const slotOrder = slots.map(slot => allElements(slot).filter(node =>
          ["button","select"].includes(node.localName) && !node.closest?.(".ns-plus-menu"))
          .map(node => hasClass(node,"help-toggle") ? "help" : "control"));
        results.push({mode,office,contextCount:context.childNodes.filter(node => node.nodeType === 1).length,
          officePresent:Boolean(officeSelect),modeNative:modeSelect?.localName === "select",
          officeNative:officeSelect?.localName === "select",barCount:barControls.length,
          plusNative:plus?.localName === "button",modelNative:model?.localName === "button",
          sendNative:send?.localName === "button",helpCount:helpButtons.length,slotOrder,
          described:[plus,model,send,modeSelect,officeSelect].filter(Boolean)
            .every(node => Boolean(node.getAttribute("aria-describedby")))});
        render(null,root);
      }
      console.log(JSON.stringify(results));
    """.replace("__GUI_MODE__", json.dumps((STATIC / "js" / "gui-mode.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((STATIC / "js" / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True,
                            text=True, encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    assert len(cases) == 2
    for case in cases:
        assert case["contextCount"] == (2 if case["office"] else 1)
        assert case["officePresent"] is case["office"]
        assert case["modeNative"] and case["plusNative"] and case["modelNative"] and case["sendNative"]
        assert case["officeNative"] is case["office"]
        assert case["barCount"] == 3 and case["helpCount"] == 4 and case["described"]
        assert case["slotOrder"] == [["control"]] * 3


# Opens headless Edge with the GUI style sheets (arguments: app.css, new-session.css, Edge, a profile folder) and hands the
# body `send` and `evaluate` (DevTools protocol), `resize`, `load` and an empty `cases` list; the end prints `cases` as JSON.
# `resize(width, height)` sets the viewport; its first call opens the one page that holds the style sheets, since parsing
# them again for a new page took about 0.3 s per case. `load(markup, selector)` gives each case a new <body> with its markup,
# so nothing of the case before stays on the page, and its text keeps its accents and symbols.
EDGE_BOOT = EDGE_CLOSE_JS + r"""
      import { spawn } from "node:child_process";
      import { readFileSync } from "node:fs";
      import { createServer } from "node:net";
      const [appFile, boxFile, edge, profile] = process.argv.slice(1);
      const css = readFileSync(appFile, "utf8") + readFileSync(boxFile, "utf8");
      const port = await new Promise(resolve => {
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
        let ready;
        for (let i = 0; i < 150 && !ready; i++) {
          try { ready = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); }
          catch { await new Promise(resolve => setTimeout(resolve, 100)); }
        }
        if (!ready) throw new Error("Edge did not open its debugging port");
        const target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, {method:"PUT"})).json();
        ws = new WebSocket(target.webSocketDebuggerUrl);
        await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
        let next = 0;
        const pending = new Map();
        ws.onmessage = ({data}) => {
          const message = JSON.parse(data);
          if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
        };
        const send = (method, params = {}) => new Promise(resolve => {
          const id = ++next; pending.set(id, resolve); ws.send(JSON.stringify({id, method, params}));
        }).then(message => {
          if (message.error) throw new Error(`${method}: ${message.error.message}`);
          return message.result;
        });
        const evaluate = async expression => (await send("Runtime.evaluate", {expression, returnByValue:true})).result.value;
        await send("Page.enable");
        await send("Runtime.enable");
        // The same structure as help.js.
        const help = '<div class="help-block compact"><div class="hint-row"><span class="hint-text" hidden>Short hint.</span><button type="button" class="help-toggle">?</button></div><div class="help-more" hidden>More.</div></div>';
        const cases = [];
        let opened = false;
        const resize = async (width, height) => {
          await send("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:width < 600});
          if (opened) return;
          const page = `<meta name="viewport" content="width=device-width,initial-scale=1"><title>styles</title><style>${css}</style>`;
          await send("Page.navigate", {url:"data:text/html;charset=utf-8," + encodeURIComponent(page)});
          for (let i = 0; i < 1200; i++) {
            opened = await evaluate(`document.title === "styles" && document.readyState !== "loading"`);
            if (opened) return;
            await new Promise(resolve => setTimeout(resolve, 25));
          }
          throw new Error("Edge did not open the page with the style sheets");
        };
        const load = async (markup, selector) => {
          await evaluate(`(() => { const body = document.createElement("body"); body.innerHTML = ${JSON.stringify(markup)};
            document.body.replaceWith(body); })()`);
          for (let i = 0; i < 1200; i++) {
            if (await evaluate(`Boolean(document.querySelector(${JSON.stringify(selector)}))`)) break;
            await new Promise(resolve => setTimeout(resolve, 25));
          }
        };
"""
EDGE_END = r"""
        console.log(JSON.stringify(cases));
      } finally { ws?.close(); await closeEdge(browser, port); }
"""


def run_edge(body, tmp_path):
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END, str(STATIC / "app.css"),
         str(STATIC / "new-session.css"), str(EDGE), str(tmp_path / "edge-profile")],
        capture_output=True, text=True, encoding="utf-8", timeout=90, env=os.environ.copy(),
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
@needs_edge
def test_composer_control_widths_in_edge(tmp_path):
    # Measure the actual Edge font, select arrows, CSS, and compact help targets.
    # The same structure as ModelPicker's no-model chip and ComposerSendButton.
    body = r"""
        for (const [width, height] of [[375,812],[390,844],[1280,800]]) {
          await resize(width, height);
          for (const lang of ["en", "es"]) for (const office of [false,true]) for (const helpOn of [false,true]) {
            const mode = lang === "es" ? "Sesión única" : "Single session";
            const model = lang === "es" ? "Modelos sin comprobar" : "Models not checked";
            const officeNode = office ? `<div class="ns-box-select ns-office-select"><label class="sr-only" for="ns-office-select">Office</label><select id="ns-office-select"><option>Example Café</option></select>${help}</div>` : "";
            const modeNode = `<div class="ns-box-select ns-mode-select"><label class="sr-only" for="ns-mode-select">Mode</label><select id="ns-mode-select"><option>${mode}</option></select>${help}</div>`;
            const plus = `<div class="ns-control-slot ns-plus-slot"><div class="ns-plus-wrap"><button type="button" class="ns-plus">＋</button><div class="ns-plus-menu"><button type="button">Project</button></div></div></div>`;
            const picker = `<div class="ns-control-slot ns-model-slot"><div class="ns-picker-slot"><div class="ns-model-select"><label id="ns-model-label">Model</label><button type="button" class="ns-auto-trigger ns-no-model-chip">${model}</button></div></div></div>`;
            const sendButton = `<div class="ns-control-slot ns-send-slot"><button type="submit" class="btn ns-send"><span aria-hidden="true">↑</span></button></div>`;
            const context = `<div class="ns-composer-context">${officeNode}${modeNode}</div>`;
            const controls = `<div class="ns-box-controls">${plus}${picker}${sendButton}</div>`;
            const form = `<form class="ns-composer"><div class="ns-composer-head"><label class="sr-only" for="ns-composer-input">Message</label></div><textarea id="ns-composer-input"></textarea>${controls}</form>`;
            // UX-T04: the four «?» of the box (message, «＋», model, «↑») sit in one row under it.
            const composer = `<div class="ns-composer-shell">${context}${form}<div class="ns-composer-help">${help}${help}${help}${help}</div></div>`;
            await load(`<main class="content"><div class="ns">${composer}</div></main>`, ".ns-box-controls");
            const result = await evaluate(`(() => {
              document.body.dataset.help = ${JSON.stringify(helpOn ? "on" : "off")};
              const bar = document.querySelector('.ns-box-controls');
              const visible = [...bar.children].filter(el => getComputedStyle(el).display !== 'none');
              const center = el => { const r = el.getBoundingClientRect(); return (r.top+r.bottom)/2; };
              const context = document.querySelector('.ns-composer-context');
              const targets = [...bar.querySelectorAll('.ns-plus, .ns-auto-trigger, .ns-send'),
                ...(context ? context.querySelectorAll('select') : [])];
              const helpTargets = [...document.querySelectorAll('.ns-composer-help .help-toggle')]
                .filter(el => getComputedStyle(el).display !== 'none' && getComputedStyle(el.closest('.help-block')).display !== 'none');
              const formBottom = document.querySelector('.ns-composer').getBoundingClientRect().bottom;
              const helpBelow = helpTargets.map(el => el.getBoundingClientRect().top - formBottom);
              // The touch target of a help button is its 24 px circle grown by the ::after inset (app.css), as in the rest of the app.
              const target = el => { const r = el.getBoundingClientRect(); const grow = Math.max(0, -parseFloat(getComputedStyle(el, '::after').top) || 0);
                return {left:r.left-grow, right:r.right+grow, top:r.top-grow, bottom:r.bottom+grow}; };
              const overlaps = (a, b) => !!b && a.left < b.right - .5 && b.left < a.right - .5 && a.top < b.bottom - .5 && b.top < a.bottom - .5;
              const modelButton = bar.querySelector('.ns-auto-trigger');
              const plusButton = bar.querySelector('.ns-plus');
              const plusMenu = bar.querySelector('.ns-plus-menu');
              const menuGap = plusButton.getBoundingClientRect().top - plusMenu.getBoundingClientRect().bottom;
              // An open office or mode help drops under its select instead of squeezing it.
              let openShrink = 0, openScroll = 0;
              for (const id of ['ns-mode-select', 'ns-office-select']) {
                const select = document.getElementById(id);
                if (!select || !${JSON.stringify(helpOn)}) continue;
                const block = select.parentElement.querySelector('.help-block');
                const closed = select.getBoundingClientRect().width;
                block.classList.add('open');
                block.querySelectorAll('[hidden]').forEach(el => { el.hidden = false; });
                openShrink = Math.max(openShrink, closed - select.getBoundingClientRect().width);
                openScroll = Math.max(openScroll, document.documentElement.scrollWidth - innerWidth);
                block.classList.remove('open');
                block.querySelectorAll('.hint-text, .help-more').forEach(el => { el.hidden = true; });
              }
              return {openShrink, openScroll, menuGap, available:bar.clientWidth, widths:visible.map(el => +el.getBoundingClientRect().width.toFixed(1)),
                helpBelow, centers:targets.slice(0, 3).map(center), row:Math.max(...targets.slice(0, 3).map(center))-Math.min(...targets.slice(0, 3).map(center)),
                scroll:document.documentElement.scrollWidth-innerWidth,
                contextScroll:context ? context.scrollWidth-context.clientWidth : 0,
                contextRow:context && context.children.length > 1 ?
                  Math.max(...[...context.children].map(center))-Math.min(...[...context.children].map(center)) : 0,
                targetMin:Math.min(...targets.map(el => Math.min(el.getBoundingClientRect().width, el.getBoundingClientRect().height))),
                helpTargetMin:helpTargets.length ? Math.min(...helpTargets.map(el => { const r = target(el); return Math.min(r.right-r.left, r.bottom-r.top); })) : 44,
                helpCircleMax:helpTargets.length ? Math.max(...helpTargets.map(el => el.getBoundingClientRect().width)) : 24,
                helpOverlap:helpTargets.some((el, i) => [...helpTargets.slice(i+1), ...targets].some(other => overlaps(target(el), other === el ? null : target(other)))),
                modelFull:modelButton.scrollWidth <= modelButton.clientWidth,
                sticky:getComputedStyle(document.querySelector('.ns-composer-shell') || document.querySelector('.ns-composer')).position,
                // Text scrolling under the anchored box must not show between the pills: the wrapper paints the page background.
                shellBackground:getComputedStyle(document.querySelector('.ns-composer-shell') || document.querySelector('.ns-composer')).backgroundColor,
                font:getComputedStyle(bar).fontFamily};
            })()`);
            cases.push({width,lang,office,helpOn,...result});
          }
        }
    """
    cases = run_edge(body, tmp_path)
    assert len(cases) == 24
    failures = [case for case in cases if case["row"] > 4 or case["scroll"] > 0
                or (case["helpOn"] and (len(case["helpBelow"]) != 4 or min(case["helpBelow"]) < 0))
                or case["contextScroll"] > 0 or case["contextRow"] > 4
                or case["targetMin"] < 44 or case["helpTargetMin"] < 44 or case["helpCircleMax"] > 25 or case["helpOverlap"]
                or abs(case["menuGap"] - 4) > 1
                or not case["modelFull"] or case["sticky"] != "sticky" or case["shellBackground"] in ("transparent", "rgba(0, 0, 0, 0)")
                or case["openShrink"] > 1 or case["openScroll"] > 0]
    assert not failures, json.dumps(failures, ensure_ascii=False)


@needs_node
@needs_edge
def test_folder_row_stays_on_one_row_above_the_context_in_edge(tmp_path):
    # GUI5-T26: the «Folder» row (FolderBar in new-session.js) with no folder, a short name, a long name that can edit and an
    # unreachable folder, in English and Spanish, help on and off, at both phone widths and the desktop.
    body = r"""
        const long = "quarterly-reports-and-shared-drafts-for-every-regional-office-2027";
        const texts = {
          en:{none:"Folder: choose a project folder…", label:"Folder: ", read:"Read only", write:"Can edit", gone:"Unavailable", mode:"Single session"},
          es:{none:"Carpeta: elige una carpeta de proyecto…", label:"Carpeta: ", read:"Solo lectura", write:"Puede editar", gone:"No disponible", mode:"Sesión única"}};
        const folderRow = (text, kind) => {
          const name = kind === "long" ? long : kind === "gone" ? "old-drive" : "site-web";
          const path = "D:\\Projects\\Example\\" + name;
          const label = kind === "none" ? text.none : text.label + name;
          const pill = kind === "none" ? "" : kind === "gone" ? `<span class="ns-perm-pill unavailable">${text.gone}</span>`
            : `<button type="button" class="ns-perm-pill${kind === "long" ? " write" : ""}">${kind === "long" ? text.write : text.read}</button>`;
          const pathText = kind === "none" ? "" : `<span class="sr-only">${path}</span>`;
          return `<div class="ns-folder"><div class="ns-folder-bar"><div class="ns-folder-wrap"><button type="button" class="ns-folder-btn" aria-expanded="false"><span class="ns-folder-btn-label">${label}</span>${pathText}<span class="ns-folder-chevron" aria-hidden="true"></span></button></div>${pill}${help}</div></div>`;
        };
        for (const [width, height] of [[375,812],[390,844],[1280,800]]) {
          await resize(width, height);
          for (const lang of ["en", "es"]) for (const kind of ["none", "short", "long", "gone"]) for (const helpOn of [false, true]) {
            const text = texts[lang];
            const context = `<div class="ns-composer-context"><div class="ns-box-select ns-office-select"><label class="sr-only" for="ns-office-select">Office</label><select id="ns-office-select"><option>Example Café</option></select>${help}</div><div class="ns-box-select ns-mode-select"><label class="sr-only" for="ns-mode-select">Mode</label><select id="ns-mode-select"><option>${text.mode}</option></select>${help}</div></div>`;
            const form = `<form class="ns-composer"><div class="ns-composer-head"><label class="sr-only" for="ns-composer-input">Message</label>${help}</div><textarea id="ns-composer-input"></textarea></form>`;
            const page = `<main class="content"><div class="ns"><div class="ns-composer-shell">${folderRow(text, kind)}${context}${form}</div></div></main>`;
            await load(page, ".ns-folder-bar");
            const result = await evaluate(`(() => {
              document.body.dataset.help = ${JSON.stringify(helpOn ? "on" : "off")};
              const bar = document.querySelector('.ns-folder-bar');
              const shown = el => getComputedStyle(el).display !== 'none';
              const parts = [...bar.children].filter(shown);
              const box = el => el.getBoundingClientRect();
              const center = el => { const r = box(el); return (r.top+r.bottom)/2; };
              const button = bar.querySelector('.ns-folder-btn');
              const label = bar.querySelector('.ns-folder-btn-label');
              const pill = bar.querySelector('.ns-perm-pill');
              const targets = [button, ...(pill && pill.localName === 'button' ? [pill] : [])];
              const helpTargets = [...bar.querySelectorAll('.help-toggle')].filter(el => shown(el) && shown(el.closest('.help-block')));
              // The touch target of a help button is its 24 px circle grown by the ::after inset (app.css).
              const target = el => { const r = box(el); const grow = Math.max(0, -parseFloat(getComputedStyle(el, '::after').top) || 0);
                return {left:r.left-grow, right:r.right+grow, top:r.top-grow, bottom:r.bottom+grow}; };
              const overlaps = (a, b) => !!b && a.left < b.right - .5 && b.left < a.right - .5 && a.top < b.bottom - .5 && b.top < a.bottom - .5;
              const boxes = parts.map(box);
              const context = document.querySelector('.ns-composer-context');
              const barBox = box(bar);
              // An open help drops under the row; the folder button and the pill stay side by side.
              let openRow = 0, openBelow = true, openScroll = 0;
              const block = bar.querySelector('.help-block');
              if (${JSON.stringify(helpOn)}) {
                block.classList.add('open');
                block.querySelectorAll('[hidden]').forEach(el => { el.hidden = false; });
                const row = [button, ...(pill ? [pill] : [])];
                openRow = Math.max(...row.map(center)) - Math.min(...row.map(center));
                openBelow = box(block).top >= Math.max(...row.map(el => box(el).bottom)) - .5;
                openScroll = Math.max(document.documentElement.scrollWidth - innerWidth, bar.scrollWidth - bar.clientWidth);
                block.classList.remove('open');
                block.querySelectorAll('.hint-text, .help-more').forEach(el => { el.hidden = true; });
              }
              return {available:bar.clientWidth, widths:boxes.map(r => +r.width.toFixed(1)),
                inside:boxes.every(r => r.left >= barBox.left - .5 && r.right <= barBox.left + bar.clientWidth + .5),
                barScroll:bar.scrollWidth - bar.clientWidth,
                row:Math.max(...parts.map(center)) - Math.min(...parts.map(center)),
                overlap:parts.some((el, i) => parts.slice(i+1).some(other => overlaps(box(el), box(other)))),
                targetMin:Math.min(...targets.map(el => Math.min(box(el).width, box(el).height))),
                pillMin:pill ? Math.min(box(pill).width, box(pill).height) : 44,
                helpTargetMin:helpTargets.length ? Math.min(...helpTargets.map(el => { const r = target(el); return Math.min(r.right-r.left, r.bottom-r.top); })) : 44,
                helpOverlap:helpTargets.some(el => targets.concat(pill ? [pill] : []).some(other => overlaps(target(el), box(other)))),
                helpCount:helpTargets.length,
                clipped:label.scrollWidth > label.clientWidth, ellipsis:getComputedStyle(label).textOverflow,
                labelInside:box(label).right <= box(button).right + .5,
                pillWhole:pill ? pill.scrollWidth <= pill.clientWidth : true,
                above:barBox.bottom <= box(context).top + .5,
                contextScroll:context.scrollWidth - context.clientWidth,
                contextRow:Math.max(...[...context.children].map(center)) - Math.min(...[...context.children].map(center)),
                scroll:document.documentElement.scrollWidth - innerWidth, openRow, openBelow, openScroll};
            })()`);
            cases.push({width,lang,kind,helpOn,...result});
          }
        }
    """
    cases = run_edge(body, tmp_path)
    assert len(cases) == 48
    failures = [case for case in cases if not case["inside"] or case["barScroll"] > 0 or case["row"] > 4 or case["overlap"]
                or case["targetMin"] < 44 or case["pillMin"] < 44 or case["helpTargetMin"] < 44 or case["helpOverlap"]
                or case["helpCount"] != (1 if case["helpOn"] else 0)
                or case["ellipsis"] != "ellipsis" or not case["labelInside"] or not case["pillWhole"] or not case["above"]
                or case["contextScroll"] > 0 or case["contextRow"] > 4 or case["scroll"] > 0
                or case["openRow"] > 4 or not case["openBelow"] or case["openScroll"] > 0]
    assert not failures, json.dumps(failures, ensure_ascii=False)
    # A long folder name is shortened at phone widths instead of pushing the pill or the help onto a second row.
    assert all(case["clipped"] for case in cases if case["kind"] == "long" and case["width"] < 600)
    assert not any(case["clipped"] for case in cases if case["kind"] == "short")


@needs_node
@needs_edge
def test_coordinator_single_and_executor_keep_one_bar_row_and_the_box_in_place_in_edge(tmp_path):
    # GUI5-T30: switching «Coordinator» -> «Single session» -> executor keeps the same screen (the structure new-session.js
    # draws in simple mode): one bar row with «＋», the pill and «↑», no overflow, 44 px targets, the box at the same place and
    # «Where» under it; the pill's popover (models, executors, effort, status, «Connect another…») opens inside the screen.
    body = r"""
        const texts = {
          en:{title:{coordinator:"What can I help with?", single:"Single session", executor:"Single session with executor"},
            pill:{coordinator:"Auto", single:"Ollama · Local default model", executor:"Codex · gpt-5.1-codex-max · high"},
            mode:{coordinator:"Coordinator", single:"Single session", executor:"Single session"},
            folder:"Folder: choose a project folder…", where:"Where:", none:"None", local:"On your PC (local)",
            cloud:"Cloud services", apps:"Apps on your PC", connect:"Connect another… (1 unavailable)", link:"Apps & agents ›",
            back:"Back to single session with model", model:"Model", effort:"Effort", executor:"Executor", status:"Not checked"},
          es:{title:{coordinator:"¿En qué te ayudo?", single:"Sesión única", executor:"Sesión única con ejecutor"},
            pill:{coordinator:"Automático", single:"Ollama · Modelo local predeterminado", executor:"Codex · gpt-5.1-codex-max · high"},
            mode:{coordinator:"Coordinador", single:"Sesión única", executor:"Sesión única"},
            folder:"Carpeta: elige una carpeta de proyecto…", where:"Dónde:", none:"Ninguna", local:"En tu PC (local)",
            cloud:"Servicios en la nube", apps:"Apps en tu PC", connect:"Conectar otro… (1 sin conectar)", link:"Apps y agentes ›",
            back:"Volver a Sesión única con modelo", model:"Modelo", effort:"Esfuerzo", executor:"Ejecutor", status:"Sin comprobar"}};
        const option = (title, note, quota = "") => `<button type="button" class="ns-auto-option"><span><strong>${title}</strong>${note ? `<small>${note}</small>` : ""}</span>${quota ? `<span class="ns-auto-quota">${quota}</span>` : ""}</button>`;
        const connect = x => `<div class="ns-row"><button type="button" class="ns-auto-connect"><span><strong>${x.connect}</strong></span><span>${x.link}</span></button>${help}</div>`;
        const popovers = {
          coordinator: () => "",
          single: x => `<section class="ns-auto-group"><h3>${x.local}</h3>${option(x.pill.single, x.status)}</section>`
            + `<section class="ns-auto-group"><h3>${x.cloud}</h3>${option("Gemini · cloud_fast", x.status)}</section>`
            + `<section class="ns-auto-group"><h3>${x.apps}</h3>${option("Codex", x.executor, "80 %")}</section>`
            + `<div class="ns-box-select ns-single-model-select"><label class="sr-only" for="ns-single-model">${x.model}</label><select id="ns-single-model"><option>${x.pill.single}</option></select></div>`
            + `<div class="ns-picker-details"><section class="ns-single-model-details"><p class="muted small">Gemini · ${x.status}</p><p class="muted small ns-row">${x.status} ${help}</p></section>${connect(x)}</div>`,
          executor: x => `<section class="ns-auto-group"><h3>${x.apps}</h3><div class="ns-executor-picker" role="radiogroup">`
            + `<label class="ns-executor-choice"><input type="radio" name="single-executor"><span class="ns-executor-facts"><strong>Codex</strong><span class="muted small">80 %</span></span></label></div></section>`
            + `<div class="ns-executor-fields"><label>${x.model}<select id="ns-executor-model"><option>gpt-5.1-codex-max</option></select></label>`
            + `<label>${x.effort}<select id="ns-executor-effort"><option>high</option></select></label></div>`
            + `<section class="ns-auto-group"><h3>${x.mode.single}</h3>${option(x.back, "")}</section>`
            + `<div class="ns-picker-details">${connect(x)}</div>`};
        const slot = (kind, inner) => `<div class="ns-control-slot ${kind}">${inner}<div class="ns-control-help">${help}</div></div>`;
        for (const [width, height] of [[375,812],[390,844],[1280,800]]) {
          await resize(width, height);
          for (const lang of ["en", "es"]) for (const helpOn of [false, true]) for (const kind of ["coordinator", "single", "executor"]) {
            const x = texts[lang];
            const heading = kind === "coordinator" ? `<h1 class="ns-title">${x.title[kind]}</h1>` : `<h2 class="ns-title">${x.title[kind]}</h2><p class="sr-only">Lead.</p>`;
            const intro = `<div class="ns-intro">${heading}<svg class="ns-home-mark" viewBox="0 0 80 80" role="img" aria-label="logo"><circle cx="40" cy="40" r="26" fill="none" stroke="currentColor" /></svg>${help}</div>`;
            const folder = `<div class="ns-folder"><div class="ns-folder-bar"><div class="ns-folder-wrap"><button type="button" class="ns-folder-btn"><span class="ns-folder-btn-label">${x.folder}</span><span class="ns-folder-chevron" aria-hidden="true"></span></button></div>${help}</div></div>`;
            const context = `<div class="ns-composer-context"><div class="ns-box-select ns-mode-select"><label class="sr-only" for="ns-mode-select">Mode</label><select id="ns-mode-select"><option>${x.mode[kind]}</option></select>${help}</div></div>`;
            const popover = popovers[kind](x);
            const pickerClass = kind === "coordinator" ? "ns-picker-slot" : "ns-picker-slot ns-single-picker";
            const picker = `<div class="${pickerClass}"><div class="ns-model-select"><button type="button" class="ns-auto-trigger" aria-expanded="false">${x.pill[kind]}</button>`
              + (popover ? `<div class="ns-auto-popover popover-surface" role="dialog" hidden>${popover}</div>` : "") + `</div></div>`;
            const plus = `<div class="ns-plus-wrap"><button type="button" class="ns-plus">＋</button></div>`;
            const sendButton = `<button type="submit" class="btn ns-send"><span aria-hidden="true">↑</span></button>`;
            const controls = `<div class="ns-box-controls">${slot("ns-plus-slot", plus)}${slot("ns-model-slot", picker)}${slot("ns-send-slot", sendButton)}</div>`;
            const form = `<form class="ns-composer"><div class="ns-composer-head"><label class="sr-only" for="ns-composer-input">Message</label>${help}</div><textarea id="ns-composer-input"></textarea>${controls}</form>`;
            const where = `<div class="ns-where" role="status"><span><strong>${x.where}</strong> ${x.none}</span></div>`;
            const page = `<main class="content"><div class="ns ns-welcome">${intro}<div class="ns-composer-shell">${folder}${context}${form}</div>${where}</div></main>`;
            await load(page, ".ns-box-controls");
            const result = await evaluate(`(() => {
              document.body.dataset.help = ${JSON.stringify(helpOn ? "on" : "off")};
              const box = el => el.getBoundingClientRect();
              const center = el => { const r = box(el); return (r.top+r.bottom)/2; };
              const shell = document.querySelector('.ns-composer-shell');
              const bar = shell.querySelector('.ns-box-controls');
              const controls = [...bar.querySelectorAll('.ns-plus, .ns-auto-trigger, .ns-send')];
              const trigger = bar.querySelector('.ns-auto-trigger');
              const targets = [...controls, shell.querySelector('.ns-folder-btn'), shell.querySelector('#ns-mode-select')];
              const where = document.querySelector('.ns-where');
              const pop = bar.querySelector('.ns-auto-popover');
              let popover = null;
              if (pop) {
                pop.hidden = false;
                const r = box(pop);
                const items = [...pop.querySelectorAll('button:not(.help-toggle), select, .ns-executor-choice')];
                popover = {inside:r.left >= -.5 && r.right <= innerWidth + .5 && r.top >= -.5,
                  targetMin:Math.min(...items.map(el => Math.min(box(el).width, box(el).height))),
                  scroll:document.documentElement.scrollWidth - innerWidth, popScroll:pop.scrollWidth - pop.clientWidth};
                pop.hidden = true;
              }
              return {row:Math.max(...controls.map(center)) - Math.min(...controls.map(center)),
                scroll:document.documentElement.scrollWidth - innerWidth, barScroll:bar.scrollWidth - bar.clientWidth,
                targetMin:Math.min(...targets.map(el => Math.min(box(el).width, box(el).height))),
                triggerInside:box(trigger).right <= box(bar).right + .5,
                cut:trigger.scrollWidth > trigger.clientWidth, ellipsis:getComputedStyle(trigger).textOverflow,
                shellTop:+box(shell).top.toFixed(1), shellHeight:+box(shell).height.toFixed(1),
                whereBelow:box(where).top >= box(shell).bottom - .5, popover};
            })()`);
            cases.push({width,lang,helpOn,kind,...result});
          }
        }
    """
    cases = run_edge(body, tmp_path)
    assert len(cases) == 36
    failures = [case for case in cases if case["row"] > 4 or case["scroll"] > 0 or case["barScroll"] > 0
                or case["targetMin"] < 44 or not case["triggerInside"] or not case["whereBelow"]
                or (case["cut"] and case["ellipsis"] != "ellipsis")
                or (case["kind"] != "coordinator" and (not case["popover"]["inside"] or case["popover"]["targetMin"] < 44
                                                      or case["popover"]["scroll"] > 0 or case["popover"]["popScroll"] > 0))]
    assert not failures, json.dumps(failures, ensure_ascii=False)
    # The box does not jump: in each width, language and help setting the three modes put it at the same place and height.
    for width in (375, 390, 1280):
        for lang in ("en", "es"):
            for help_on in (False, True):
                group = [case for case in cases if (case["width"], case["lang"], case["helpOn"]) == (width, lang, help_on)]
                assert len(group) == 3
                assert max(case["shellTop"] for case in group) - min(case["shellTop"] for case in group) <= 1, group
                assert max(case["shellHeight"] for case in group) - min(case["shellHeight"] for case in group) <= 1, group


@needs_node
def test_single_executor_and_office_area_boxes_keep_context_above_and_only_their_own_help():
    # Single session, the executor box and an office area route share the context row; each control owns its help.
    from tests.test_gui9_launch import DOM_PRELUDE

    script = DOM_PRELUDE + r"""
      const { setCurrentMode } = await import(__GUI_MODE__);
      const { setLanguage } = await import(__I18N__);
      const { render, html } = await import(__PREACT__);
      const { NewSession } = await import(__NEW_SESSION__);
      setLanguage("en");
      const reply = payload => ({ok:true,status:200,json:async () => payload});
      const visible = node => { for (let item = node; item; item = item.parentNode) if (item.hidden) return false; return true; };
      const byId = (root, id) => allElements(root).find(node => node.id === id);
      const scene = root => {
        const shell = allElements(root).find(node => hasClass(node,"ns-composer-shell"));
        const part = name => allElements(shell).find(node => hasClass(node,name));
        return {
          context:allElements(part("ns-composer-context") || {childNodes:[]}).map(node => node.id).filter(id => id.startsWith("ns-")),
          bar:allElements(part("ns-box-controls")).filter(node => ["button","select"].includes(node.localName)
            && !hasClass(node,"help-toggle") && visible(node))
            .map(node => node.id || node.getAttribute("class")),
          help:allElements(part("ns-composer-help")).filter(node => hasClass(node,"hint-text")).map(node => node.id)};
      };
      const results = {};
      for (const mode of ["advanced"]) for (const office of [false,true]) {   // UX-T07: simple has no mode select (test_ux_t07)
        setCurrentMode(mode);
        location._hash = "#new";
        globalThis.fetch = async path => {
          if (path === "/gui/api/offices") return reply({offices:office ? [{id:"bakery",name:"Bakery"}] : []});
          if (path === "/gui/api/bundles") return reply([]);
          if (path.startsWith("/gui/api/workflows")) return reply([]);
          if (path === "/gui/api/connections") return reply({connections:[]});
          if (path.startsWith("/gui/api/composer/options")) return reply({options:[]});
          if (path === "/gui/api/composer/executors") return reply({executors:[]});
          if (path === "/gui/api/runs/preview") return reply({routing:{steps:[]}});
          if (path.startsWith("/gui/api/runs")) return reply([]);
          throw new Error("Unexpected fake API request: " + path);
        };
        const root = document.createElement("div");
        render(html`<${NewSession} token="fake" mock=${true} />`, root);
        await waitUntil(() => Boolean(byId(root, "ns-mode-select")), 5000, "mode control");
        if (office) await waitUntil(() => Boolean(byId(root, "ns-office-select")), 5000, "office control");
        const modeSelect = byId(root, "ns-mode-select");
        modeSelect.value = "single";
        modeSelect.emit("change", {target:modeSelect, currentTarget:modeSelect});
        await waitUntil(() => Boolean(byId(root, "ns-single-model-trigger")), 5000, "single session box");
        const single = scene(root);
        const plus = allElements(root).find(node => hasClass(node,"ns-plus"));
        plus.emit("click", {target:plus});
        const executorButton = () => {
          const menu = allElements(root).find(node => hasClass(node,"ns-plus-menu"));
          return menu ? allElements(menu).find(node => node.localName === "button"
            && (node.getAttribute("aria-describedby") || "").split(" ").includes("help-chat-executor-launch-hint")) : null;
        };
        await waitUntil(() => Boolean(executorButton()), 5000, "executor entry");
        executorButton().emit("click", {target:executorButton()});
        await waitUntil(() => Boolean(byId(root, "ns-executor-trigger")), 5000, "executor box");
        results[mode + (office ? "-office" : "")] = {single, executor:scene(root)};
        render(null, root);
      }
      setCurrentMode("simple");
      location._hash = "#new/office/bakery/front";
      globalThis.fetch = async path => {
        if (path === "/gui/api/offices") return reply({offices:[{id:"bakery",name:"Bakery"}]});
        if (path === "/gui/api/offices/bakery") return reply({id:"bakery",name:"Bakery",areas:[{id:"front",name:"Front"}]});
        if (path === "/gui/api/offices/bakery/scene") return reply({office:{id:"bakery"},areas:[{data_class:"non_sensitive"}]});
        if (path === "/gui/api/offices/bakery/privacy") return reply({areas:[{id:"front",data_class:"non_sensitive",cloud_effective:true}]});
        if (path === "/gui/api/connections") return reply({connections:[]});
        if (path.startsWith("/gui/api/workflows")) return reply([]);
        if (path.startsWith("/gui/api/composer/options")) return reply({options:[]});
        if (path.startsWith("/gui/api/runs")) return reply([]);
        throw new Error("Unexpected fake API request: " + path);
      };
      const root = document.createElement("div");
      render(html`<${NewSession} token="fake" mock=${true} />`, root);
      await waitUntil(() => allElements(root).find(node => hasClass(node,"ns-where"))?.textContent.includes("Front"), 5000, "area route");
      const above = allElements(root).some(node => hasClass(node,"ns-composer-context"));
      results.officeArea = {...scene(root), above};
      const plus = allElements(root).find(node => hasClass(node,"ns-plus"));
      plus.emit("click", {target:plus});
      await waitUntil(() => Boolean(byId(root, "ns-office-select")), 5000, "the office in the menu");
      results.officeArea.menu = allElements(allElements(root).find(node => hasClass(node,"ns-plus-menu")))
        .filter(node => ["button","select"].includes(node.localName) && !hasClass(node,"help-toggle")).map(node => node.id || node.textContent);
      render(null, root);
      console.log(JSON.stringify(results));
    """.replace("__GUI_MODE__", json.dumps((STATIC / "js" / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((STATIC / "js" / "i18n.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((STATIC / "js" / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True,
                            text=True, encoding="utf-8", timeout=60, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    cases = json.loads(result.stdout)
    for key in ("advanced", "advanced-office"):
        context = ["ns-office-select", "ns-mode-select"] if key.endswith("office") else ["ns-mode-select"]
        single, executor = cases[key]["single"], cases[key]["executor"]
        assert single["context"] == context and executor["context"] == context, key
        # GUI5-T30: the same bar as the Coordinator: «＋», the pill (its popover is closed) and one «↑».
        assert single["bar"] == ["ns-plus", "ns-single-model-trigger", "btn ns-send"], key
        assert executor["bar"] == ["ns-plus", "ns-executor-trigger", "btn ns-send"], key
        assert single["help"] == ["help-chat-composer-hint", "help-chat-box-menu-hint", "help-chat-single-model-hint",
                                  "help-chat-single-task-hint"], key
        assert executor["help"] == ["help-chat-composer-hint", "help-chat-box-menu-hint", "help-chat-executor-launch-picker-hint",
                                    "help-chat-executor-launch-hint"], key
    area = cases["officeArea"]
    # OFA-T17: nothing is above the box of an office; the office is chosen in «＋». UX-T07: simple mode has no mode select.
    # OFA-T26: and «＋» adds the texts of the person.
    assert area["above"] is False and area["context"] == []
    assert area["menu"] == ["ns-office-select", "Add texts", "Resume previous work", "Help"]
    # OFA-T19: the bar of an office says who does the work, with its own help.
    assert area["bar"] == ["ns-plus", "ns-who-trigger", "btn ns-send"]
    assert area["help"] == ["help-chat-composer-hint", "help-chat-box-menu-hint", "help-chat-office-office-who-hint", "help-chat-send-hint"]

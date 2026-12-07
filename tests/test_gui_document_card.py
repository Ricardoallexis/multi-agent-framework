# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ARR3-T06: the result document card of the run thread. The pure model and the card body run under Node."""
from __future__ import annotations
from tests.gui_text import ui_text

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parents[1] / "multiagent" / "gui" / "static" / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def run_node(script: str, data: dict | None = None):
    prelude = (f"import * as model from {json.dumps((JS / 'document-model.js').as_uri())};\n"
               f"import * as card from {json.dumps((JS / 'document-card.js').as_uri())};\n"
               "const DATA = JSON.parse(process.env.DATA || 'null');\n"
               "globalThis.fetch = () => { throw new Error('the card used the network'); };\n"
               "const walk = (n, out = []) => { if (n && typeof n === 'object') { if (Array.isArray(n)) n.forEach((c) => walk(c, out));"
               " else { out.push(n); walk(n.props && n.props.children, out); } } return out; };\n")
    done = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env={**os.environ, "DATA": json.dumps(data)})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_card_shows_pre_text():
    hostile = "# Título\n\n&lt;script&gt;alert(1)&lt;/script&gt; <b>x</b>"
    result = run_node("""
      const view = card.DocumentView({payload: {markdown: DATA}, onSave() {}});
      const pre = walk(view).filter((n) => n.type === 'pre');
      console.log(JSON.stringify({pres: pre.length, text: pre[0].props.children, cls: pre[0].props.class,
        html: walk(view).some((n) => n.props && ('dangerouslySetInnerHTML' in n.props))}));
    """, hostile)
    assert result == {"pres": 1, "text": hostile, "cls": "document-text", "html": False}
    for name in ("document-card.js", "document-model.js"):
        assert not re.search(r"innerHTML|dangerouslySetInnerHTML|insertAdjacentHTML|outerHTML", ui_text((JS / name)))


@needs_node
def test_save_uses_blob():
    result = run_node("""
      const calls = []; let link;
      const doc = {createElement: (tag) => (link = {tag, click() { calls.push('click'); }}),
                   body: {appendChild: () => calls.push('append'), removeChild: () => calls.push('remove')}};
      let blob;
      const urls = {createObjectURL: (b) => { blob = b; calls.push('create'); return 'blob:fake'; },
                    revokeObjectURL: (u) => calls.push('revoke ' + u)};
      model.downloadMarkdown({markdown: '# Hola ñ', filename: 'resumen-3f2a9c1b.md'}, doc, urls);
      const made = model.markdownBlob('# Hola ñ');
      console.log(JSON.stringify({label: model.SAVE_LABEL, type: blob.type, size: blob.size, same: made.size === blob.size,
        text: await blob.text(), tag: link.tag, href: link.href, download: link.download, calls,
        fallback: model.documentFilename({}), fallbackNull: model.documentFilename(null)}));
    """)
    assert result["label"] == "Guardar como Markdown"
    assert result["type"] == "text/markdown;charset=utf-8" and result["text"] == "# Hola ñ"
    assert result["tag"] == "a" and result["href"] == "blob:fake" and result["download"] == "resumen-3f2a9c1b.md"
    assert result["calls"] == ["create", "append", "click", "remove", "revoke blob:fake"]
    assert result["fallback"] == "documento.md" == result["fallbackNull"]


@needs_node
def test_save_button_calls_the_handler_with_the_label():
    result = run_node("""
      let saved = 0;
      const view = card.DocumentView({payload: {markdown: '# T'}, onSave() { saved += 1; }});
      const button = walk(view).find((n) => n.type === 'button');
      button.props.onClick();
      console.log(JSON.stringify({label: button.props.children, saved, describedby: button.props['aria-describedby']}));
    """)
    assert result == {"label": "Guardar como Markdown", "saved": 1, "describedby": "help-thread-document_save-hint".replace("_", "-")}


@needs_node
def test_no_card_without_document():
    result = run_node("""
      const fail = (status, reason) => ({status, details: {reason}});
      console.log(JSON.stringify({
        noResult: model.documentState(null, fail(409, 'no_result')),
        notCompleted: model.documentState(null, fail(409, 'run_not_completed')),
        other409: model.documentState(null, fail(409, 'something_else')),
        server: model.documentState(null, fail(500, undefined)),
        network: model.documentState(null, {status: 0, details: {}}),
        ready: model.documentState({markdown: '# T'}, null),
        empty: model.documentState({markdown: ''}, null),
        missing: model.documentState(null, null)}));
    """)
    assert result == {"noResult": "none", "notCompleted": "none", "other409": "error", "server": "error",
                      "network": "error", "ready": "ready", "empty": "none", "missing": "none"}


def test_card_in_both_modes():
    # The card depends on the run alone: the current final ThreadCard mounts it for a completed run in simple or advanced mode.
    thread = ui_text((JS / "thread.js"))
    cards = ui_text((JS / "thread-cards.js"))
    assert "<${DocumentCard}" not in thread
    assert 'entry.kind === "final" && status === "completed"' in cards
    assert 'html`<${DocumentCard} token=${token} runId=${runId} />`' in cards
    assert 'mode=${currentMode()}' in ui_text((JS / "document-card.js"))
    # The card chooses its disclosure state at render time; ThreadCard passes no mode prop to DocumentCard.
    mount = next(line for line in cards.splitlines() if "<${DocumentCard}" in line)
    assert not re.search(r"\bmode\b|showRawOutput|data-mode", mount), mount
    assert '"/gui/api/runs/"' not in ui_text((JS / "document-card.js"))  # the path comes from runPath


@needs_node
def test_document_card_lives_inside_current_final_bubble_and_works_in_both_modes():
    from tests.test_gui9_launch import DOM_PRELUDE

    static_dir = JS.parent
    preact = json.dumps((static_dir / "vendor" / "htm-preact-standalone.module.js").as_uri())
    thread_uri = json.dumps((JS / "thread.js").as_uri())
    gui_mode_uri = json.dumps((JS / "gui-mode.js").as_uri())
    i18n_uri = json.dumps((JS / "i18n.js").as_uri())
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({gui_mode_uri});
      const {{ setLanguage }} = await import({i18n_uri});
      const {{ render, html }} = await import({preact});
      const {{ RunThread }} = await import({thread_uri});
      document.hidden = false;
      document.scrollingElement = {{ scrollTop: 0, clientHeight: 100, scrollHeight: 100 }};
      document.addEventListener = () => {{}};
      document.removeEventListener = () => {{}};
      const byId = (root, id) => allElements(root).find((node) => node.id === id) || null;
      const downloads = [];
      const createdUrls = [];
      const revokedUrls = [];
      const origCreateElement = document.createElement.bind(document);
      document.createElement = (name) => {{
        const node = origCreateElement(name);
        if (name === "a") {{
          node.click = () => downloads.push({{ href: node.href, download: node.download, rel: node.rel }});
        }}
        return node;
      }};
      URL.createObjectURL = (blob) => {{
        createdUrls.push(blob);
        return "blob:doc-" + createdUrls.length;
      }};
      URL.revokeObjectURL = (url) => revokedUrls.push(url);
      const reply = (payload, status = 200) => ({{ ok: status >= 200 && status < 300, status, json: async () => payload }});
      const page = {{
        status: "completed",
        cursor: 4,
        stream_cursor: 4,
        entries: [
          {{ seq: 1, kind: "launched", workflow_id: "demo_flow", project_name: "Kitchen", conversation_title: "Kitchen" }},
          {{ seq: 2, kind: "final", status: "completed", text: "Run completed", output: "Older draft" }},
          {{ seq: 3, kind: "step", step_id: "finish", step_title: "Finalize.", text: "finish completed", status: "completed" }},
          {{ seq: 4, kind: "final", status: "completed", text: "Run completed", output: {{ answer: "Final result" }} }},
        ],
      }};
      let docFetches = 0;
      globalThis.fetch = async (path) => {{
        const value = String(path);
        if (value.startsWith("/gui/api/stream")) return reply({{}}, 400);
        if (value === "/gui/api/inbox/policy") return reply({{ enabled: false, reason: "off" }});
        if (value.startsWith("/gui/api/threads/runs/")) return reply(page);
        if (value === "/gui/api/runs/run-1/document") {{
          docFetches += 1;
          return reply({{ filename: "result-run-1.md", markdown: "# Final Report\\n\\nReady." }});
        }}
        throw new Error("Unexpected fetch: " + value);
      }};

      setLanguage("en");
      const root = document.createElement("div");
      document.getElementById = (id) => byId(root, id);
      location._hash = "#new/run/run-1";
      const summary = {{}};

      for (const mode of ["simple", "advanced"]) {{
        docFetches = 0;
        downloads.length = 0;
        createdUrls.length = 0;
        revokedUrls.length = 0;
        setCurrentMode(mode);
        render(html`<${{RunThread}} token="fake" runId="run-1" />`, root);
        await waitUntil(() => allElements(root).some((n) => hasClass(n, "document-card")), 5000, mode + " document card");

        const section = root.childNodes[0];
        const list = section.childNodes.find((n) => n.localName === "ol" && hasClass(n, "thread-list"));
        const afterList = section.childNodes.slice(section.childNodes.indexOf(list) + 1);
        const finals = allElements(list).filter((n) => n.localName === "li" && hasClass(n, "thread-final"));
        const oldFinal = finals[0];
        const currentFinal = finals[1];
        const docCard = allElements(currentFinal).find((n) => hasClass(n, "document-card")) || null;
        const details = docCard ? allElements(docCard).find((n) => n.localName === "details" && hasClass(n, "document-source")) : null;
        const saveBtn = docCard ? allElements(docCard).find((n) => n.localName === "button" && n.textContent.includes("Save as Markdown")) : null;
        const docHint = docCard ? allElements(docCard).find((n) => n.id === "help-thread-document-hint") : null;
        const docMore = docCard ? allElements(docCard).find((n) => n.id === "help-thread-document-more") : null;
        const docHelp = docCard ? allElements(docCard).find((n) => n.localName === "button" && n.getAttribute("aria-controls") === "help-thread-document-more") : null;
        const detailsElements = details ? allElements(details) : [];
        const docHelpInsideDetails = Boolean(docHelp && detailsElements.includes(docHelp));
        const initialOpen = details ? details.hasAttribute("open") : null;
        let helpOpenedWhileClosed = null;
        if (docHelp) {{
          docHelp.emit("click", {{ target: docHelp, currentTarget: docHelp }});
          await waitUntil(() => docHelp.getAttribute("aria-expanded") === "true" && !docMore.hidden, 5000, mode + " help open");
          helpOpenedWhileClosed = Boolean(details && !details.hasAttribute("open"));
        }}
        if (details && !initialOpen) details.setAttribute("open", "");
        saveBtn?.emit("click", {{ target: saveBtn, currentTarget: saveBtn }});

        summary[mode] = {{
          docFetches,
          finalCount: finals.length,
          oldFinalHasDoc: allElements(oldFinal).some((n) => hasClass(n, "document-card")),
          currentFinalHasDoc: Boolean(docCard),
          afterListClasses: afterList.map((n) => n.getAttribute?.("class") || n.localName),
          afterListHasDoc: afterList.some((n) => hasClass(n, "document-card") || allElements(n).some((c) => hasClass(c, "document-card"))),
          afterListHasSaveOrSource: afterList.some((n) => n.textContent.includes("Save as Markdown") || n.textContent.includes("Document source")),
          currentFinalHasSource: Boolean(details),
          initialOpen,
          helpOpenedWhileClosed,
          docHelpInsideDetails,
          saveBtnClass: saveBtn ? saveBtn.getAttribute("class") || "" : "",
          saveInsideDetails: Boolean(details && saveBtn && detailsElements.includes(saveBtn)),
          saveDescribedBy: saveBtn ? saveBtn.getAttribute("aria-describedby") || "" : "",
          summaryDescribedBy: details ? detailsElements.find((n) => n.localName === "summary")?.getAttribute("aria-describedby") || "" : "",
          preText: details ? detailsElements.find((n) => n.localName === "pre" && hasClass(n, "document-text"))?.textContent || "" : "",
          docHelpExpanded: docHelp ? docHelp.getAttribute("aria-expanded") : null,
          docHintVisible: Boolean(docHint && !docHint.hidden && docHint.textContent.includes("Markdown source")),
          docMoreVisible: Boolean(docMore && !docMore.hidden && docMore.textContent.includes("plain text")),
          downloads: [...downloads],
          blobText: createdUrls[0] ? await createdUrls[0].text() : "",
          revoked: [...revokedUrls],
        }};
        render(null, root);
      }}
      console.log(JSON.stringify(summary));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", cwd=static_dir, timeout=60)
    assert completed.returncode == 0, completed.stderr
    data = json.loads(completed.stdout)
    for mode, expected_open in (("simple", False), ("advanced", True)):
        entry = data[mode]
        assert entry["docFetches"] == 1
        assert entry["finalCount"] == 2
        assert entry["oldFinalHasDoc"] is False
        assert entry["currentFinalHasDoc"] is True
        assert entry["afterListHasDoc"] is False
        assert entry["afterListClasses"] == ["thread-end", "thread-composer"]
        assert entry["afterListHasSaveOrSource"] is False
        assert entry["currentFinalHasSource"] is True
        assert entry["initialOpen"] is expected_open
        assert entry["helpOpenedWhileClosed"] is (not expected_open)
        assert entry["docHelpInsideDetails"] is False
        assert "btn" in entry["saveBtnClass"].split() and (
            "small" in entry["saveBtnClass"].split() or "text" in entry["saveBtnClass"].split()
        )
        assert entry["saveInsideDetails"] is False
        assert entry["saveDescribedBy"] == "help-thread-document-save-hint"
        assert entry["summaryDescribedBy"] == "help-thread-document-hint"
        assert entry["preText"] == "# Final Report\n\nReady."
        assert entry["docHelpExpanded"] == "true" and entry["docHintVisible"] is True and entry["docMoreVisible"] is True
        assert entry["downloads"] == [{"href": "blob:doc-1", "download": "result-run-1.md", "rel": "noopener"}]
        assert entry["blobText"] == "# Final Report\n\nReady."
        assert entry["revoked"] == ["blob:doc-1"]


@needs_node
def test_simple_document_source_is_closed_and_save_is_outside_it():
    result = run_node("""
      const view = card.DocumentView({payload: {markdown: '# Result'}, onSave() {}, mode: 'simple'});
      const nodes = walk(view);
      const details = nodes.find((n) => n.type === 'details');
      const actions = nodes.find((n) => n.props && n.props.class === 'document-actions');
      console.log(JSON.stringify({open: details.props.open === true, source: details.props.children.some((n) => n.type === 'pre'),
        saveOutside: !walk(details).some((n) => n.type === 'button') && walk(actions).some((n) => n.type === 'button')}));
    """)
    assert result == {"open": False, "source": True, "saveOutside": True}


@needs_node
def test_document_help_sits_outside_closed_details_in_simple_mode():
    result = run_node("""
      const view = card.DocumentView({payload: {markdown: '# Result'}, onSave() {}, mode: 'simple'});
      const nodes = walk(view);
      const details = nodes.find((n) => n.type === 'details' && n.props?.class === 'document-source');
      const disclosure = nodes.find((n) => n.props && n.props.class === 'document-disclosure');
      const isDocHelp = (n) => typeof n.type === 'function' && n.props?.topic === 'thread.document';
      console.log(JSON.stringify({
        open: details.props.open === true,
        helpInDetails: walk(details).some(isDocHelp),
        helpInDisclosure: Boolean(disclosure && walk(disclosure).some(isDocHelp)),
        helpInCard: nodes.some(isDocHelp),
      }));
    """)
    assert result == {"open": False, "helpInDetails": False, "helpInDisclosure": True, "helpInCard": True}


@needs_node
def test_advanced_document_source_stays_open():
    result = run_node("""
      const open = (props) => walk(card.DocumentView({payload: {markdown: '# Result'}, onSave() {}, ...props}))
        .find((n) => n.type === 'details').props.open;
      console.log(JSON.stringify({advanced: open({mode: 'advanced'}), fallback: open({})}));
    """)
    assert result == {"advanced": True, "fallback": True}

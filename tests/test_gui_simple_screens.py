# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SIM-T03: the thread, the session, «Nueva sesión» and «Apps y agentes» in simple mode. Advanced mode stays as it was.

The pure models and the components that have no hooks (``ThreadCard``, ``ReviewBody``, ``Item``) run in Node (skipped without
it). A small walker reads the Preact tree they return: it collects the text and the links, and expands the pure components.
No server, no browser."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.gui_text import ui_text
from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
APPS = STATIC_DIR / "extensions" / "apps"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

WALK = """
const flat = (v) => {
  const out = {text: [], hrefs: []};
  const walk = (n) => {
    if (n === null || n === undefined || n === false || n === true) return;
    if (Array.isArray(n)) { n.forEach(walk); return; }
    if (typeof n !== "object") { out.text.push(String(n)); return; }
    const props = n.props || {};
    if (props.href) out.hrefs.push(props.href);
    if (typeof n.type === "function") { if (["ReadableValue", "FunctionContext", "Message"].includes(n.type.name)) walk(n.type(props)); return; }
    walk(props.children);
  };
  walk(v);
  return {text: out.text.join(" "), hrefs: out.hrefs};
};
"""

# Only what shows without opening a disclosure: a closed <details> contributes its <summary> and nothing else.
OPEN_WALK = """
const openText = (v) => {
  const out = [];
  const walk = (n, closed) => {
    if (n === null || n === undefined || n === false || n === true) return;
    if (Array.isArray(n)) { n.forEach((c) => walk(c, closed)); return; }
    if (typeof n !== "object") { if (!closed) out.push(String(n)); return; }
    const props = n.props || {};
    if (typeof n.type === "function") { if (["ReadableValue", "FunctionContext", "Message"].includes(n.type.name)) walk(n.type(props), closed); return; }
    if (n.type === "details" && !props.open) { [].concat(props.children).forEach((c) => walk(c, closed || !(c && c.type === "summary"))); return; }
    walk(props.children, closed);
  };
  walk(v, false);
  return out.join(" ");
};
"""


def read(path) -> str:
    return ui_text(path)


def node(imports: dict[str, object], body: str):
    """Run ``body`` with the modules as ``m0``, ``m1``... and the walker ``flat``; the last console line is the JSON result."""
    lines = [f"import * as m{i} from {json.dumps(path.as_uri())};" for i, path in enumerate(imports)]
    result = subprocess.run([NODE, "--input-type=module", "-e", "\n".join(lines) + WALK + OPEN_WALK + body], capture_output=True,
                            text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


CARDS = JS / "thread-cards.js"
THREAD_MODEL = JS / "thread-model.js"
NS_MODEL = JS / "new-session-model.js"
APPS_MODEL = APPS / "model.js"
ITEMS = JS / "session-items.js"
DETAIL = JS / "session-detail.js"

ARTIFACT = {"data": {"answer": "hola", "score": 3}}
COUNTERS = {"model_calls": 2, "max_model_calls": 9}


@needs_node
def test_raw_output_only_in_advanced():
    result = node({THREAD_MODEL: 0}, """
      console.log(JSON.stringify({simple: m0.showRawOutput("simple"), advanced: m0.showRawOutput("advanced"),
        links: [m0.threadLinksFor({task_href: "#plans"}, "simple"), m0.threadLinksFor({task_href: "#plans"}, "advanced"),
                m0.threadLinksFor({}, "advanced")]}));
    """)
    assert result["simple"] is False and result["advanced"] is True
    assert result["links"] == [{"detail": False, "related": False}, {"detail": True, "related": True},
                               {"detail": True, "related": False}]


@needs_node
def test_review_output_simple_folds_json_and_hides_calls():
    result = node({CARDS: 0}, """
      const props = {artifact: %s, counters: %s, steps: ["draft"], earlier: null, loading: false, loadError: false,
        showEarlier() {}};
      console.log(JSON.stringify({simple: flat(m0.ReviewBody({...props, mode: "simple"})).text,
                                  simpleOpen: openText(m0.ReviewBody({...props, mode: "simple"})),
                                  advanced: flat(m0.ReviewBody({...props, mode: "advanced"})).text,
                                  fallback: flat(m0.ReviewBody({...props})).text}));
    """ % (json.dumps(ARTIFACT), json.dumps(COUNTERS)))
    shown = result["simpleOpen"]
    assert "Datos completos" not in shown and "answer" not in shown and "hola" in shown   # UX-T10: no JSON fold in simple
    assert '"answer"' not in shown and "{" not in shown       # the JSON text stays inside the closed disclosure
    simple = result["simple"]
    assert "Salida para revisar" in simple and "answer" not in simple and "hola" in simple
    assert "Llamadas a modelo" not in simple
    assert "Datos completos" not in simple and "Ver pasos anteriores" not in simple
    assert "Datos completos" in result["advanced"] and "Ver pasos anteriores" in result["advanced"]
    assert "Llamadas a modelo" not in result["advanced"]      # EJC-T01: no mode shows the model-call counter
    assert result["fallback"] == result["advanced"]   # no mode is advanced


@needs_node
def test_review_output_advanced_lists_the_earlier_steps():
    result = node({CARDS: 0}, """
      const earlier = [{stepId: "draft", attempts: [{attempt: 1, output: {text: "viejo"}}]}];
      console.log(JSON.stringify({simple: flat(m0.ReviewBody({artifact: %s, counters: null, steps: ["draft"], earlier,
          loading: false, loadError: true, showEarlier() {}, mode: "simple"})).text,
        advanced: flat(m0.ReviewBody({artifact: %s, counters: null, steps: ["draft"], earlier, loading: false,
          loadError: true, showEarlier() {}, mode: "advanced"})).text}));
    """ % (json.dumps(ARTIFACT), json.dumps(ARTIFACT)))
    assert "Intento" not in result["simple"] and "draft" not in result["simple"]
    assert "No se pudieron leer" not in result["simple"]
    # the summary is one translated string now ("Intento 1"), not the two pieces the old flattening joined with a space
    assert "Intento 1" in result["advanced"] and "draft" in result["advanced"] and "No se pudieron leer" in result["advanced"]


@needs_node
def test_final_object_output_readable_in_simple():
    result = node({CARDS: 0}, """
      const entry = {kind: "final", seq: 4, text: "Terminó", output: {answer: "hola", items: [{n: 1}]}};
      const card = (mode) => flat(m0.ThreadCard({entry, status: "completed", runId: "run-1", token: "t", reviewView: null,
        busy: false, onAction() {}, mode}));
      console.log(JSON.stringify({simple: card("simple"), advanced: card("advanced"),
        simpleOpen: openText(m0.ThreadCard({entry, status: "completed", runId: "run-1", token: "t", reviewView: null,
          busy: false, onAction() {}, mode: "simple"}))}));
    """)
    shown = result["simpleOpen"]
    assert "answer" not in shown and "hola" in shown and "Salida completa" in shown
    assert '"answer"' not in shown and "{" not in shown       # the JSON text stays inside the closed disclosure
    simple = result["simple"]["text"]
    assert "answer" in simple and "hola" in simple
    assert "Salida completa" in simple and '"answer"' in simple  # complete JSON remains inside the closed disclosure
    assert '"answer": "hola"' in result["advanced"]["text"]   # advanced keeps the JSON text


@needs_node
def test_final_text_and_error_do_not_change_in_simple():
    result = node({CARDS: 0}, """
      const card = (entry, mode) => flat(m0.ThreadCard({entry, status: "failed", runId: "r", token: "t", reviewView: null,
        busy: false, onAction() {}, mode})).text;
      console.log(JSON.stringify({text: card({kind: "final", seq: 1, output: "listo"}, "simple"),
                                  error: card({kind: "final", seq: 1, error: "falló"}, "simple")}));
    """)
    assert "listo" in result["text"] and "falló" in result["error"]


@needs_node
def test_simple_final_has_readable_text_and_full_output_in_a_closed_disclosure():
    result = node({CARDS: 0}, """
      const draw = (output) => {
        const view = m0.ThreadCard({entry: {kind: "final", seq: 4, output}, status: "completed", runId: "r", token: "t",
          reviewView: null, busy: false, onAction() {}, mode: "simple"});
        const nodes = (n, out = []) => { if (n && typeof n === 'object') { if (Array.isArray(n)) n.forEach((v) => nodes(v, out));
          else { out.push(n); nodes(n.props?.children, out); } } return out; };
        const parts = nodes(view);
        const disclosure = parts.find((n) => n.type === "details" && n.props.class === "thread-json");
        const full = disclosure ? nodes(disclosure).find((n) => n.type === "pre") : null;
        return {text: parts.find((n) => n.props?.class === "thread-final-text")?.props.children,
          hasDisclosure: Boolean(disclosure),
          open: disclosure ? disclosure.props.open === true : null,
          visiblePre: parts.filter((n) => n.type === "pre" && n !== full).length};
      };
      // A string saved as a JSON string literal is decoded (Full output stays); identical plain text omits Full output.
      console.log(JSON.stringify({encoded: draw(JSON.stringify("Line one\\nLine two")),
        path: draw("Saved to C:\\\\new\\\\notes.txt")}));
    """)
    assert result["encoded"] == {"text": "Line one\nLine two", "hasDisclosure": True, "open": False, "visiblePre": 0}
    assert result["path"] == {"text": "Saved to C:\\new\\notes.txt", "hasDisclosure": False, "open": None, "visiblePre": 0}


@needs_node
def test_simple_final_keeps_full_output_only_when_it_adds_detail():
    result = node({CARDS: 0}, """
      const draw = (entry, mode = "simple") => {
        const view = m0.ThreadCard({entry: {kind: "final", seq: 4, status: entry.error ? "failed" : "completed", ...entry},
          status: entry.error ? "failed" : "completed", runId: "r", token: "t", reviewView: null, busy: false, onAction() {}, mode});
        const nodes = (n, out = []) => { if (n && typeof n === 'object') { if (Array.isArray(n)) n.forEach((v) => nodes(v, out));
          else { out.push(n); nodes(n.props?.children, out); } } return out; };
        const parts = nodes(view);
        const disclosure = parts.find((n) => n.type === "details" && n.props.class === "thread-json");
        return {
          hasDisclosure: Boolean(disclosure),
          text: parts.find((n) => n.props?.class === "thread-final-text")?.props.children ?? null,
          rawOutput: parts.find((n) => n.type === "pre" && n.props?.class === "thread-output")?.props.children ?? null,
        };
      };
      console.log(JSON.stringify({
        plain: draw({output: "All done."}),
        jsonString: draw({output: JSON.stringify("All done.")}),
        jsonObject: draw({output: '{"answer": "All done."}'}),
        number: draw({output: 42}),
        failedWithOutput: draw({error: "Step failed", output: "Partial text"}),
        object: draw({output: {answer: "All done."}}),
        boolean: draw({output: true}),
        empty: draw({output: ""}),
        advanced: draw({output: "All done."}, "advanced"),
      }));
    """)
    assert result["plain"] == {"hasDisclosure": False, "text": "All done.", "rawOutput": None}
    assert result["jsonString"] == {"hasDisclosure": True, "text": "All done.", "rawOutput": None}
    assert result["jsonObject"] == {"hasDisclosure": True, "text": None, "rawOutput": None}
    assert result["number"] == {"hasDisclosure": True, "text": None, "rawOutput": None}
    assert result["failedWithOutput"] == {"hasDisclosure": True, "text": "Step failed", "rawOutput": None}
    assert result["object"] == {"hasDisclosure": True, "text": None, "rawOutput": None}
    assert result["boolean"] == {"hasDisclosure": True, "text": None, "rawOutput": None}
    assert result["empty"] == {"hasDisclosure": True, "text": None, "rawOutput": None}
    # Advanced mode is unchanged: no disclosure, the output itself in its own block.
    assert result["advanced"] == {"hasDisclosure": False, "text": None, "rawOutput": "All done."}


@needs_node
def test_simple_final_reads_a_json_string_output_as_fields():
    result = node({CARDS: 0}, """
      const entry = {kind: "final", seq: 4, status: "completed", text: "Run completed", output: '{"answer": "hola"}'};
      const view = m0.ThreadCard({entry, status: "completed", runId: "r", token: "t", reviewView: null, busy: false,
        onAction() {}, mode: "simple"});
      const open = [], helps = [];
      const walk = (n, closed) => {
        if (n === null || n === undefined || n === false || n === true) return;
        if (Array.isArray(n)) { n.forEach((v) => walk(v, closed)); return; }
        if (typeof n !== "object") { if (!closed) open.push(String(n)); return; }
        const props = n.props || {};
        if (typeof n.type === "function") { if (n.type.name === "ReadableValue") walk(n.type(props), closed);
          else if (props.topic) helps.push(props.topic); return; }
        if (n.type === "details" && !props.open) { [].concat(props.children).forEach((k) => walk(k, closed || !(k && k.type === "summary"))); return; }
        walk(props.children, closed);
      };
      walk(view, false);
      console.log(JSON.stringify({open: open.join(" "), helps}));
    """)
    assert "answer" not in result["open"] and "hola" in result["open"] and "Salida completa" in result["open"]
    assert '"answer"' not in result["open"] and "{" not in result["open"]
    assert "thread.output_full" in result["helps"]


@needs_node
def test_simple_thread_projects_values_and_keeps_exact_json():
    result = node({CARDS: 0}, """
      const render = (entry, mode) => m0.ThreadCard({entry, status: "running", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, mode});
      const review = (mode) => m0.ReviewBody({artifact: {data: {step_id: "internal-step-42", answer: "hola",
        rows: [{step_id: "internal-step-42", answer: "fila"}]}}, steps: [], earlier: null,
        loading: false, loadError: false, showEarlier() {}, mode});
      const context = {kind: "waiting", reason: "function_review", text: "Waiting: function_review",
        inputs: {topic: "Cats", platform: "Instagram", extra: "Plain", step_id: "internal-step-42"},
        input_labels: {topic: "Topic", platform: "Platform"},
        prior_outputs: {draft: {step_id: "internal-step-42", answer: "hola", hook: "Try this"}}, decision: null};
      const initial = {kind: "user_message", message_kind: "initial", text: "Cats\\n\\nInstagram\\n\\nPlain",
        inputs: {topic: "Cats", platform: "Instagram", extra: "Plain"},
        input_labels: {topic: "Topic", platform: "Platform"}};
      const output = {step_id: "internal-step-42", title: "Weekly menu", menu: "Monday: soup", hook: "Try this"};
      const one = {kind: "final", output: '{"answer":"hola"}'};
      const paragraphs = (tree) => {
        const found = [];
        const walk = (n) => {
          if (!n || typeof n !== "object") return;
          if (Array.isArray(n)) { n.forEach(walk); return; }
          if (typeof n.type === "function") { if (n.type.name === "ReadableValue") walk(n.type(n.props)); return; }
          if (n.type === "div" && n.props?.class === "thread-final-prose") {
            found.push(...[].concat(n.props.children).filter((child) => child?.type === "p"));
          }
          walk(n.props?.children);
        };
        walk(tree);
        return found.length;
      };
      console.log(JSON.stringify({
        one: openText(render(one, "simple")), final: openText(render({kind: "final", output}, "simple")),
        finalParagraphs: paragraphs(render({kind: "final", output}, "simple")),
        finalAll: flat(render({kind: "final", output}, "simple")).text,
        finalAdvanced: flat(render({kind: "final", output}, "advanced")).text,
        review: openText(review("simple")), reviewAll: flat(review("simple")).text,
        reviewAdvanced: flat(review("advanced")).text,
        context: openText(render(context, "simple")), contextAll: flat(render(context, "simple")).text,
        contextAdvanced: flat(render(context, "advanced")).text,
        initial: openText(render(initial, "simple")), initialAdvanced: flat(render(initial, "advanced")).text,
      }));
    """)
    for field in ("one", "final", "review", "context", "initial"):
        assert "internal-step-42" not in result[field]
        assert "step_id" not in result[field]
    assert "answer" not in result["one"] and "hola" in result["one"]
    assert "title" not in result["final"] and "hook" not in result["final"] and "menu Monday" not in result["final"]
    assert result["final"].index("Weekly menu") < result["final"].index("Monday: soup") < result["final"].index("Try this")
    assert result["finalParagraphs"] == 3
    assert "Part 1" not in result["final"] and "Parte 1" not in result["final"]
    assert all(key not in result["review"] for key in ("answer", "rows"))
    assert "hola" in result["review"] and "fila" in result["review"]
    context_words = " ".join(result["context"].split())
    assert "Topic Cats" in context_words and "Platform Instagram" in context_words
    assert "Plain" in result["context"] and "extra" not in result["context"]
    assert "Try this" in result["context"] and "draft" not in result["context"] and "hook" not in result["context"]
    initial_words = " ".join(result["initial"].split())
    assert "Topic Cats" in initial_words and "Platform Instagram" in initial_words
    assert "Plain" in result["initial"] and "extra" not in result["initial"]
    for field in ("finalAll", "finalAdvanced", "reviewAdvanced", "contextAdvanced"):
        assert "step_id" in result[field] and "internal-step-42" in result[field]
    for field in ("reviewAll", "contextAll"):   # UX-T10: the review and the function inputs have no JSON fold in simple mode
        assert "step_id" not in result[field] and "internal-step-42" not in result[field]
    assert "topic" in result["initialAdvanced"]


@needs_node
def test_simple_review_and_function_context_keep_long_text_folded_with_help_on_each_json_fold():
    # GUI5-T05 keeps long review text folded; the simple projection does not change that. A single input of the person's
    # request still reads as its value alone, even with a declared label.
    result = node({CARDS: 0}, """
      const long = "Long draft. ".repeat(30);
      const review = m0.ReviewBody({artifact: {data: {answer: long, note: "Short note"}}, steps: [], earlier: null,
        loading: false, loadError: false, showEarlier() {}, mode: "simple"});
      const render = (entry) => m0.ThreadCard({entry, status: "running", runId: "r", token: "t", reviewView: null,
        busy: false, onAction() {}, mode: "simple"});
      const context = render({kind: "waiting", reason: "function_review", text: "Waiting: function_review",
        inputs: {topic: "Cats"}, input_labels: {topic: "Topic"}, prior_outputs: {draft: {answer: long}}, decision: null});
      const initial = render({kind: "user_message", message_kind: "initial", text: "Cats", inputs: {topic: "Cats"},
        input_labels: {topic: "Topic"}});
      const jsonHelps = (tree) => {
        const found = [];
        const walk = (n, inJson) => {
          if (!n || typeof n !== "object") return;
          if (Array.isArray(n)) { n.forEach((c) => walk(c, inJson)); return; }
          if (typeof n.type === "function") {
            if (n.type.name === "Help") { if (inJson) found.push(n.props.topic); return; }
            if (["ReadableValue", "FunctionContext"].includes(n.type.name)) walk(n.type(n.props), inJson);
            return;
          }
          walk(n.props?.children, inJson || (n.type === "details" && n.props?.class === "thread-json"));
        };
        walk(tree, false);
        return found;
      };
      console.log(JSON.stringify({reviewOpen: openText(review), reviewAll: flat(review).text,
        contextOpen: openText(context), contextAll: flat(context).text, contextHelps: jsonHelps(context),
        initial: openText(initial)}));
    """)
    assert "Long draft." not in result["reviewOpen"] and "Short note" in result["reviewOpen"]
    assert "Long draft." in result["reviewAll"]
    assert "Long draft." not in result["contextOpen"] and "Long draft." in result["contextAll"]
    assert "Cats" in result["contextOpen"] and "Topic" in result["contextOpen"]
    assert result["contextHelps"] == []   # UX-T10: no JSON fold, so no help inside one
    assert "Cats" in result["initial"] and "Topic" not in result["initial"] and "topic" not in result["initial"]


@needs_node
def test_simple_initial_request_keeps_inputs_named_like_ids():
    # The person's own request has no metadata: an input named like an ID keeps its value, with its declared label if any.
    result = node({CARDS: 0}, """
      const render = (inputs, input_labels) => openText(m0.ThreadCard({entry: {kind: "user_message", message_kind: "initial",
        text: Object.values(inputs).join("\\n\\n"), inputs, input_labels}, status: "running", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, mode: "simple"}));
      console.log(JSON.stringify({labelled: render({ticket_id: "TCK-1", note: "Urgent"}, {ticket_id: "Ticket"}),
        onlyIds: render({order_id: "ORD-7", customer_uuid: "C-9"}, {})}));
    """)
    labelled = " ".join(result["labelled"].split())
    assert "Ticket TCK-1" in labelled and "Urgent" in labelled
    assert "ORD-7" in result["onlyIds"] and "C-9" in result["onlyIds"]
    for shown in (result["labelled"], result["onlyIds"]):
        assert all(key not in shown for key in ("ticket_id", "note", "order_id", "customer_uuid"))


@needs_node
def test_simple_thread_hides_camel_case_ids_and_keeps_business_words():
    result = node({CARDS: 0}, """
      const output = {stepId: "secret-step", runUUID: "secret-run", userUuid: "secret-user",
        sessionID: "secret-session", valid: true, grid: "2x2", void: false, paid: true,
        android: "phone", summary: "Ready", ID: "secret-upper", RUN_UUID: "secret-snake", Order_Id: "secret-mixed"};
      const entry = {kind: "final", seq: 4, status: "completed", output};
      const card = (mode) => m0.ThreadCard({entry, status: "completed", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, mode});
      console.log(JSON.stringify({simple: openText(card("simple")), full: flat(card("simple")).text,
        advanced: flat(card("advanced")).text}));
    """)
    for secret in ("secret-step", "secret-run", "secret-user", "secret-session", "secret-upper", "secret-snake", "secret-mixed"):
        assert secret not in result["simple"]
        assert secret in result["full"] and secret in result["advanced"]
    for visible in ("true", "2x2", "false", "phone", "Ready"):
        assert visible in result["simple"]


@needs_node
def test_simple_thread_omits_empty_nested_values_and_marks_id_only_root():
    result = node({CARDS: 0}, """
      const render = (output) => m0.ThreadCard({entry: {kind: "final", seq: 4, status: "completed", text: "Run completed", output},
        status: "completed", runId: "r", token: "t", reviewView: null, busy: false, onAction() {}, mode: "simple"});
      const inspect = (output) => {
        const tree = render(output);
        const empty = [];
        const walk = (n) => {
          if (n === null || n === undefined || typeof n !== "object") return;
          if (Array.isArray(n)) { n.forEach(walk); return; }
          if (typeof n.type === "function") { if (n.type.name === "ReadableValue") walk(n.type(n.props)); return; }
          if (["p", "li"].includes(n.type) && !openText(n).trim()) empty.push(n.type);
          walk(n.props?.children);
        };
        walk(tree);
        return {open: openText(tree), full: flat(tree).text, empty};
      };
      console.log(JSON.stringify({only: inspect({run_id: "secret-run", stepId: "secret-step"}),
        nested: inspect({meta: {run_id: "secret-nested"}, title: "Minutes",
          rows: [{taskId: "secret-row"}, {text: "Present"}], empty: [{userUuid: "secret-list"}]}),
        deep: inspect({outer: {middle: {deep: {runUUID: "secret-deep"}, list: [{stepId: "secret-list-deep"}]}}})}));
    """)
    assert result["only"]["open"].count("—") == 1
    assert result["only"]["empty"] == []
    assert "secret-run" in result["only"]["full"] and "secret-step" in result["only"]["full"]
    assert "Minutes" in result["nested"]["open"] and "Present" in result["nested"]["open"]
    assert result["nested"]["empty"] == []
    assert all(secret not in result["nested"]["open"] for secret in ("secret-nested", "secret-row", "secret-list"))
    assert "{Objeto}" in result["deep"]["open"] and "[Lista]" in result["deep"]["open"]
    assert result["deep"]["empty"] == []
    assert "secret-deep" not in result["deep"]["open"] and "secret-list-deep" not in result["deep"]["open"]


@needs_node
def test_simple_projection_keeps_camel_case_ids_in_request_inputs():
    result = node({CARDS: 0}, """
      const entry = {kind: "user_message", message_kind: "initial", text: "Own values",
        inputs: {stepId: "my-step", runUUID: "my-run"}};
      const tree = m0.ThreadCard({entry, status: "running", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, mode: "simple"});
      console.log(JSON.stringify({open: openText(tree)}));
    """)
    assert "my-step" in result["open"] and "my-run" in result["open"]


@needs_node
def test_simple_final_shows_a_multiline_field_without_opening_a_fold():
    # The result of the 2026-12-04 capture: a JSON string whose main field has several lines is read in the open.
    result = node({CARDS: 0}, """
      const output = JSON.stringify({title: "Weekly menu", menu: "Monday: soup\\nTuesday: pasta"}, null, 2);
      const entry = {kind: "final", seq: 9, status: "completed", text: "Run completed", output};
      console.log(JSON.stringify({open: openText(m0.ThreadCard({entry, status: "completed", runId: "r", token: "t",
        reviewView: null, busy: false, onAction() {}, mode: "simple"}))}));
    """)
    assert "Monday: soup\nTuesday: pasta" in result["open"]
    assert "Weekly menu" in result["open"] and '"menu"' not in result["open"]


@needs_node
def test_thread_card_simple_hides_detail_links_and_step_model():
    result = node({CARDS: 0}, """
      const card = (entry, mode) => flat(m0.ThreadCard({entry, status: "running", runId: "run-1", token: "t",
        reviewView: null, busy: false, onAction() {}, mode}));
      const step = {kind: "step", seq: 2, step_id: "draft", text: "Listo", executor: {provider: "local", model: "gpt-x"}};
      const launched = {kind: "launched", seq: 1, workflow_id: "wf", task_id: "T1", task_href: "#plans/T1",
        team: {team_id: "eq"}, team_href: "#teams/eq"};
      console.log(JSON.stringify({stepSimple: card(step, "simple"), stepAdvanced: card(step, "advanced"),
        launchedSimple: card(launched, "simple"), launchedAdvanced: card(launched, "advanced")}));
    """)
    assert "Ver detalle" not in result["stepSimple"]["text"] and result["stepSimple"]["hrefs"] == []
    assert "draft" not in result["stepSimple"]["text"] and "Modelo local (gpt-x)" in result["stepSimple"]["text"]
    assert "Ver detalle" in result["stepAdvanced"]["text"] and result["stepAdvanced"]["hrefs"] == ["#runs/run-1"]
    assert "gpt-x" in result["stepAdvanced"]["text"]
    assert result["launchedSimple"]["hrefs"] == [] and "Ver plan" not in result["launchedSimple"]["text"]
    assert result["launchedAdvanced"]["hrefs"] == ["#runs/run-1", "#plans/T1", "#teams/eq"]


@needs_node
def test_simple_thread_uses_people_and_safe_text_for_unknown_reasons():
    result = node({CARDS: 0}, """
      const card = (entry, mode) => flat(m0.ThreadCard({entry, status: "waiting_human", runId: "run-secret", token: "t",
        reviewView: null, busy: false, onAction() {}, mode}));
      const entries = [
        {kind: "launched", workflow_id: "weekly_menu", text: "Started weekly_menu", execution_mode: "auto", project_name: "Kitchen"},
        {kind: "step", step_id: "draft_menu", text: "draft_menu completed", executor: {kind: "model", provider: "local", model: "qwen3 8B"}},
        {kind: "waiting", reason: "secret_reason", step_id: "draft_menu", text: "Waiting: secret_reason",
          decision: {type: "secret_reason", actions: ["approve"]}},
      ];
      console.log(JSON.stringify({simple: entries.map((e) => card(e, "simple")), advanced: entries.map((e) => card(e, "advanced"))}));
    """)
    simple = " ".join(card["text"] for card in result["simple"])
    for secret in ("run-secret", "weekly_menu", "draft_menu", "auto", "secret_reason", "Run started", "Step"):
        assert secret not in simple
    assert "Kitchen" in simple and "Coordinador" in simple
    advanced = " ".join(card["text"] for card in result["advanced"])
    assert "weekly_menu" in advanced and "draft_menu" in advanced and "secret_reason" in advanced


@needs_node
def test_simple_thread_names_the_real_local_provider_and_reads_descriptions_as_one_sentence():
    # The engine logs a local model with the provider "ollama" (bootstrap.py); a workflow declares only a description, which
    # already ends in a period.
    result = node({CARDS: 0}, """
      const card = (entry) => flat(m0.ThreadCard({entry, status: "running", runId: "run-1", token: "t",
        reviewView: null, busy: false, onAction() {}, mode: "simple"}));
      console.log(JSON.stringify({
        local: card({kind: "step", seq: 2, step_id: "draft", text: "draft completed",
          step_title: "Writes the post and waits for your review.", executor: {kind: "model", provider: "ollama", model: "qwen3:8b"}}),
        launched: card({kind: "launched", seq: 1, workflow_id: "wf", text: "Started wf", conversation_title: "Summarize a document."}),
      }));
    """)
    assert "Modelo local (qwen3:8b)" in result["local"]["text"]
    assert "Terminado: Writes the post and waits for your review." in result["local"]["text"]
    assert "Comenzó Summarize a document." in result["launched"]["text"]
    assert all(".." not in card["text"] for card in result.values())


@needs_node
def test_simple_initial_user_message_hides_raw_keys_and_launched_noise_while_advanced_keeps_both():
    result = node({CARDS: 0}, """
      const ask = {kind: "user_message", seq: 1, message_id: "initial:r1:1", text: "Explain photosynthesis.",
        inputs: {task: "Explain photosynthesis."}};
      const social = {kind: "user_message", seq: 1, message_id: "initial:r2:1", text: "Cats\\n\\n7 of 10 queries",
        inputs: {topic: "Cats", research_context: "7 of 10 queries"}};
      const launchedWithReq = {kind: "launched", seq: 1, workflow_id: "social_post", project_name: "Social",
        has_request: true, task_id: "T1", task_href: "#plans/T1", team: {team_id: "eq"}, team_href: "#teams/eq"};
      const launchedPlain = {kind: "launched", seq: 1, workflow_id: "social_post", project_name: "Social"};
      const draw = (entry, mode) => {
        const rendered = m0.ThreadCard({entry, status: "running", runId: "run-1", token: "t",
          reviewView: null, busy: false, onAction() {}, mode});
        return rendered === null ? null : flat(rendered);
      };
      console.log(JSON.stringify({
        askSimple: draw(ask, "simple"),
        askAdvanced: draw(ask, "advanced"),
        socialSimple: draw(social, "simple"),
        socialAdvanced: draw(social, "advanced"),
        launchedWithReqSimple: draw(launchedWithReq, "simple"),
        launchedWithReqAdvanced: draw(launchedWithReq, "advanced"),
        launchedPlainSimple: draw(launchedPlain, "simple"),
      }));
    """)
    assert "Explain photosynthesis." in result["askSimple"]["text"]
    assert "Tú" in result["askSimple"]["text"] and "task" not in result["askSimple"]["text"]
    assert "task" in result["askAdvanced"]["text"] and "Explain photosynthesis." in result["askAdvanced"]["text"]
    assert "Cats" in result["socialSimple"]["text"] and "7 of 10 queries" in result["socialSimple"]["text"]
    assert "topic" not in result["socialSimple"]["text"] and "research_context" not in result["socialSimple"]["text"]
    assert "topic" in result["socialAdvanced"]["text"] and "research_context" in result["socialAdvanced"]["text"]
    assert "#runs/run-1" in result["socialAdvanced"]["hrefs"]
    assert result["launchedWithReqSimple"] is None
    assert "social_post" in result["launchedWithReqAdvanced"]["text"]
    assert result["launchedWithReqAdvanced"]["hrefs"] == ["#runs/run-1", "#plans/T1", "#teams/eq"]
    assert "Comenzó Social." in result["launchedPlainSimple"]["text"]


def test_decision_attempt_is_an_advanced_detail():
    # Decision has hooks, so this reads its source: the attempt number is gated by showRawOutput.
    assert 'entry.attempt && showRawOutput(mode) ? " · " + t("thread.reason.attempt"' in read(CARDS)


@needs_node
def test_plus_menu_has_no_form_in_simple():
    result = node({NS_MODEL: 0}, """
      const entry = {id: "wf", bundle: "pack"};
      console.log(JSON.stringify({simple: m0.plusMenuEntries("simple"), advanced: m0.plusMenuEntries("advanced"),
        originSimple: m0.cardOrigin(entry, "simple"), originAdvanced: m0.cardOrigin(entry, "advanced"),
        builtIn: m0.cardOrigin({id: "wf"}, "advanced"), label: m0.originLabel(entry)}));
    """)
    assert result["simple"] == ["executor"] and result["advanced"] == ["executor", "form"]
    assert result["originSimple"] == ""
    assert result["originAdvanced"] == result["label"] == "Bundle «pack»"
    assert result["builtIn"] == "Incluido con el framework"


def test_new_session_draws_the_origin_and_the_menu_from_the_mode():
    source = read(JS / "new-session.js")
    assert "plusMenuEntries(currentMode())" in source and "cardOrigin(entry, currentMode())" in source
    assert 'Usar un ejecutor' in source and 'Usar un modelo en vez de una app' in source   # UX-T07: plain names in simple mode, «Usar un ejecutor» in advanced
    assert 'plusMenuEntries(currentMode()).includes("form")' in source


def _row(**extra):
    return {"id": "codex_cli", "available": False, **extra}


@needs_node
def test_apps_simple_hides_copy_lines():
    result = node({APPS_MODEL: 0}, """
      const status = {plans: {}};
      const cases = {
        executor: m0.missingAction(%s, "executor", status, "simple"),
        agy: m0.missingAction(%s, "executor", status, "simple"),
        model: m0.missingAction({id: "openai", available: false, missing_step: "enable"}, "model", status, "simple"),
        acp: m0.missingAction({id: "codex_acp", available: false, missing_step: "install"}, "executor", status, "simple"),
        key: m0.missingAction({id: "gemini", available: false, missing_step: "key"}, "model", status, "simple"),
        invalid: m0.missingAction({id: "gemini", available: false, reason: "key_invalid"}, "model", status, "simple"),
      };
      console.log(JSON.stringify({cases, text: m0.advancedStepText()}));
    """ % (json.dumps(_row(missing_step="enable")), json.dumps(_row(id="antigravity_cli", missing_step="enable"))))
    assert result["text"] == "Este paso se hace en modo avanzado"
    for name, action in result["cases"].items():
        if name in ("executor", "agy"):   # EJE-T02: «Activar» is not a file edit, so an executor keeps its button in simple mode
            assert action["kind"] == "enable_executor", name
            assert not {"copyText", "catalogLines", "envLines", "manualText"} & set(action), name
            continue
        if name in ("key", "invalid"):
            assert action["kind"] == "key", name
            assert set(action) == {"kind", "title", "detail"}, name
            assert not any(token in action["detail"] for token in
                           ("GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_ENABLED", ".local/.env", ".env")), name
            continue
        if name == "acp":
            assert action["kind"] == "console" and action["step"] == "install" and "commandText" not in action
            continue
        assert action["kind"] == "advanced_only", name
        assert action["title"] and action["text"], name
        assert action["text"] == result["text"], name
        assert set(action) == {"kind", "title", "text"}, name   # no copyText, catalogLines, envLines, line, setting or detail


@needs_node
def test_apps_simple_keeps_console_without_command():
    result = node({APPS_MODEL: 0}, """
      const status = {plans: {codex_cli: {install: {command: ["npm", "i", "-g", "x"], source: "docs"},
                                          login: {command: ["codex", "login"]}}}};
      const install = {id: "codex_cli", available: false, missing_step: "install"};
      const login = {id: "codex_cli", available: false, missing_step: "session"};
      console.log(JSON.stringify({install: m0.missingAction(install, "executor", status, "simple"),
        login: m0.missingAction(login, "executor", status, "simple"),
        advanced: m0.missingAction(install, "executor", status, "advanced")}));
    """)
    for name in ("install", "login"):
        action = result[name]
        assert action["kind"] == "console" and "commandText" not in action
        assert action["step"] in {"install", "login"} and action["title"] and action["detail"]
    assert result["advanced"]["commandText"] == "npm i -g x"


@needs_node
def test_apps_advanced_unchanged():
    """Without a mode, and with "advanced", missingAction answers exactly what it answered before SIM-T03."""
    result = node({APPS_MODEL: 0}, """
      const status = {plans: {codex_cli: {install: {command: ["npm", "i", "-g", "x"], source: "docs", source_date: "2026-01-01"}}}};
      const rows = [
        [{id: "codex_cli", available: false, missing_step: "enable"}, "executor"],
        [{id: "antigravity_cli", available: false, missing_step: "enable", notice_accepted: false}, "executor"],
        [{id: "openai", available: false, missing_step: "enable"}, "model"],
        [{id: "gemini", available: false, missing_step: "key"}, "model"],
        [{id: "gemini", available: false, reason: "key_invalid"}, "model"],
        [{id: "codex_cli", available: false, missing_step: "install"}, "executor"],
        [{id: "codex_cli", available: false, reason: "limit_reached"}, "executor"],
        [{id: "codex_cli", available: true}, "executor"],
      ];
      console.log(JSON.stringify(rows.map(([row, kind]) => [m0.missingAction(row, kind, status),
        m0.missingAction(row, kind, status, "advanced")])));
    """)
    for default, advanced in result:
        assert default == advanced
    kinds = [pair[0] and pair[0]["kind"] for pair in result]
    assert kinds == ["enable_executor", "enable_executor", "enable_model", "key", "key", "console", "info", None]
    # EJE-T02: an executor has no lines to paste any more (its manual way is one sentence)
    assert not {"catalogLines", "copyText", "envLines"} & set(result[0][0]) and "manualText" in result[0][0]
    assert not {"catalogLines", "copyText", "envLines"} & set(result[1][0])
    assert result[2][0]["copyText"] == "OPENAI_ENABLED=true" and result[3][0]["setting"] == "GEMINI_API_KEY"
    assert result[5][0]["commandText"] == "npm i -g x" and result[5][0]["sourceDate"] == "2026-01-01"


@needs_node
def test_apps_view_passes_the_mode_and_keeps_certificate_and_probe_in_both():
    result = node({APPS_MODEL: 0}, """
      const payload = {connections: [
        {id: "codex_cli", available: false, missing_step: "enable", installed: true},
        {id: "openai", available: false, reason: "tls_certificate", tls_fix: {trust: "system", label: "Usar los certificados de Windows"}},
      ]};
      const brief = (mode) => { const v = m0.buildAppsView(payload, null, mode);
        return {action: v.executors[0].action.kind, canProbe: v.models[0].canProbe, tls: v.models[0].tlsFix}; };
      console.log(JSON.stringify({simple: brief("simple"), advanced: brief("advanced"),
        none: m0.buildAppsView(payload).executors[0].action.kind}));
    """)
    assert result["simple"]["action"] == result["advanced"]["action"] == result["none"] == "enable_executor"   # EJE-T02
    for mode in ("simple", "advanced"):
        assert result[mode]["canProbe"] is True and result[mode]["tls"] == {"trust": "system", "label": "Usar los certificados de Windows"}


def test_apps_view_reads_the_mode_and_draws_the_advanced_step():
    index = read(APPS / "index.js")
    assert "buildAppsView(connections, setupStatus, currentMode(), activations, activationsLoaded)" in index   # GUI5-T46
    assert 'action.kind === "advanced_only"' in index and 'topic="apps.advanced_step"' in index
    assert '"apps.advanced_step": {' in read(APPS / "help.js")


@needs_node
def test_session_hides_tokens_per_message_in_simple():
    result = node({ITEMS: 0}, """
      const item = {kind: "assistant_message", text: "Hola", usage: {input: 10, output: 5, total: 15}};
      console.log(JSON.stringify({simple: flat(m0.Item({item, mode: "simple"})).text,
        advanced: flat(m0.Item({item, mode: "advanced"})).text, none: flat(m0.Item({item})).text}));
    """)
    assert "Hola" in result["simple"] and "Tokens de este mensaje" not in result["simple"]
    assert "Tokens de este mensaje" in result["advanced"] and result["none"] == result["advanced"]


@needs_node
def test_a_run_event_without_known_text_is_its_type_in_simple():
    result = node({DETAIL: 0}, """
      const event = {id: 7, type: "step_started", ts: "2026-11-21T10:00:00Z", payload: {step_id: "draft", attempt: 2}};
      const known = {id: 8, type: "context_warning", payload: {step_id: "draft", ratio: 0.5}};
      console.log(JSON.stringify({simple: m0.frameworkItem(event, "simple").text, advanced: m0.frameworkItem(event, "advanced").text,
        none: m0.frameworkItem(event).text, known: m0.frameworkItem(known, "simple").text}));
    """)
    assert result["simple"] == "step_started"
    assert result["advanced"] == result["none"] == 'step_started {"step_id":"draft","attempt":2}'
    assert result["known"].startswith("Aviso de contexto")


def test_the_views_read_the_mode_with_currentmode():
    for path in (JS / "thread.js", JS / "session-detail.js", JS / "new-session.js", APPS / "index.js"):
        source = read(path)
        assert "currentMode" in source and "gui-mode.js" in source, path.name
    assert "mode=${currentMode()}" in read(JS / "thread.js")

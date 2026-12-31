# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T40: importing or updating an office in simple mode never shows technical words; security warnings and updates stay."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services.offices import OFFICE_NOTICE
from tests.test_gui9_launch import DOM_PRELUDE
from tests.test_ofa_t10 import IMPORT, PATHS, STAGED

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
EXT = STATIC_DIR / "extensions" / "offices"
ALL_PATHS = {**PATHS, "__HELP__": EXT / "help.js", "__EXTENSIONS__": STATIC_DIR / "js" / "extensions.js",
             "__ASSISTANT_MODEL__": EXT / "import-assistant-model.js"}
FORBIDDEN = re.compile(
    r"\b(?:workflows?|yaml|contratos?|contracts?|esquemas?|schemas?|prompts?|functions\.py|contracts\.py|file_tools_root|register_function)\b",
    re.I,
)

PLAIN_CARD = {
    "stage_id": "s_plain", "approval_id": "ap_plain", "fingerprint": "f_plain", "level": "data", "notice": OFFICE_NOTICE,
    "office": {"id": "bakery", "name": "Bakery"}, "risk_ack_required": False, "file_tools_configured": True,
    "import_checks": {"rehearsal_required": False}, "file_changes": [],
    "scan": {"state": "not_installed", "areas": {"menu_area": {"state": "not_installed"}}},
    "code": {"present": False, "files": [], "functions": [], "functions_unverified": False, "python_contracts": [],
             "python_contracts_unverified": False},
    "areas": [
        {"id": "menu_area", "name": "Menu", "sensitivity": "normal", "members": [],
         "requires": {"covered": True, "text": "x"},
         "declares": {"workflows": ["weekly_menu"], "contracts": [], "roles": []},
         "workflow_declarations": [{"id": "weekly_menu", "roles": [], "file_tools": []}]},
        {"id": "shop", "name": "Shopping", "sensitivity": "sensitive", "members": [],
         "requires": {"covered": True, "text": "x"}, "declares": {}, "workflow_declarations": []},
    ],
}

UPDATE_CARD = {
    **STAGED,
    "stage_id": "s_upd", "approval_id": "ap_upd", "fingerprint": "f_upd",
    "file_changes": [{"area": "Menu", "path": "notes/menu.md", "change": "changed"}],
    "areas": [
        {**STAGED["areas"][0], "change": "changed"},
        {**STAGED["areas"][1], "change": "unchanged"},
    ],
}


def run_node(body: str, **values):
    for key, path in ALL_PATHS.items():
        body = body.replace(key, json.dumps(path.as_uri()))
    for key, value in values.items():
        body = body.replace(f"__{key}__", json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


BASE_SETUP = IMPORT.split('  const root = document.createElement("div");')[0] + r"""
  const { t } = await import(__I18N__);
  const { HELP } = await import(__HELP__);
  const { registerHelp } = await import(__EXTENSIONS__);
  const { OfficeSourceUpdate } = await import(__IMPORT__);
  try { registerHelp(HELP, "offices"); } catch (_) {}
  const root = document.createElement("div");
"""

# Read every text node in the subtree, including <details> and hidden .help-more blocks when `folds` is true.
READERS = r"""
  const textOf = (node, folds = false) => {
    if (node.nodeType === 3) return node.data;
    const closedFold = (node.localName === "details" && !node.hasAttribute("open"))
      || (TECHNICAL.some((name) => hasClass(node, name)) && !(node.localName === "details" && node.hasAttribute("open")));
    if (!folds && (node.hidden || closedFold)) return "";
    return node.childNodes.map((child) => textOf(child, folds)).join(" ");
  };
  const allHelpTopics = (node) => allElements(node)
    .filter((el) => hasClass(el, "hint-text") && el.id)
    .map((el) => el.id);
"""


def mount_card(card_data, *, language="en", mode="simple", reimport=None, review_changes=False, body=""):
    script = BASE_SETUP + READERS + r"""
      render(html`<${ImportOffice} token="token" reimport=${__REIMPORT__} reviewChanges=${__REVIEW__}
        initialCard=${__CARD__} onDone=${() => {}} />`, root);
      await waitUntil(() => find(root, "offices-import-card").length > 0);
      await new Promise((resolve) => setTimeout(resolve, 30));
      const shell = find(root, "offices-import-card")[0];
    """ + body
    return run_node(
        script,
        CFG={"language": language, "mode": mode, "offices": []},
        CARD=card_data,
        REIMPORT=reimport,
        REVIEW=review_changes,
    )


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_mode_import_card_with_code_and_missing_folder(language):
    out = mount_card(STAGED, language=language, mode="simple", body=r"""
      const technical = find(shell, "offices-import-technical")[0];
      console.log(JSON.stringify({
        seen: flat(textOf(shell, false)),
        all: flat(textOf(root, true)),
        technical: flat(textOf(technical, true)),
        topics: allHelpTopics(root),
      }));
      render(null, root);
    """)
    assert not FORBIDDEN.search(out["all"]), (language, FORBIDDEN.findall(out["all"]), out["all"])
    assert any("import-card-simple" in topic for topic in out["topics"]), out["topics"]
    assert not any(topic.startswith("help-offices-card-") for topic in out["topics"]), out["topics"]

    if language == "en":
        for warning in (
            "This office includes custom code.",
            "the file was not run",
            "have not been verified before approval",
            "No office scanner is available",
            "I accept the risks",
            "Someone else wrote the instructions in this office",
            "Installing also approves the teams in these areas",
        ):
            assert warning in out["seen"], warning
        assert "needs a folder" in out["seen"] and "will not work" in out["seen"] and "advanced mode" in out["seen"]
        assert "will not work" in out["technical"] and "advanced mode" in out["technical"]
        assert "set it in advanced mode" not in out["all"]              # no mode has a field for that folder: advanced mode says how
    else:
        for warning in (
            "La oficina trae código propio.",
            "no se ejecutó el archivo",
            "no están verificadas antes de aprobar",
            "No hay escáner de oficinas disponible",
            "Asumo los riesgos",
            "Otra persona escribió las instrucciones de esta oficina",
            "Al instalar se aprueban los equipos de estas áreas",
        ):
            assert warning in out["seen"], warning
        assert "necesita una carpeta" in out["seen"] and "no funcionarán" in out["seen"] and "modo avanzado" in out["seen"]
        assert "no funcionarán" in out["technical"] and "modo avanzado" in out["technical"]


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_mode_text_only_card_and_scan_running_and_zip_form(language):
    plain = mount_card(PLAIN_CARD, language=language, mode="simple", body=r"""
      console.log(JSON.stringify({ seen: flat(textOf(shell, false)), all: flat(textOf(root, true)) }));
      render(null, root);
    """)
    assert not FORBIDDEN.search(plain["all"]), (language, FORBIDDEN.findall(plain["all"]), plain["all"])

    running = mount_card({**STAGED, "scan": {"state": "running", "areas": {}}}, language=language, mode="simple", body=r"""
      console.log(JSON.stringify({ all: flat(textOf(root, true)), topics: allHelpTopics(root) }));
      render(null, root);
    """)
    assert not FORBIDDEN.search(running["all"]), (language, FORBIDDEN.findall(running["all"]), running["all"])
    assert not any(topic.startswith("help-offices-card-") for topic in running["topics"]), running["topics"]

    form = run_node(BASE_SETUP + READERS + r"""
      render(html`<${ImportOffice} token="token" onDone=${() => {}} />`, root);
      await waitUntil(() => find(root, "offices-import-form").length > 0);
      console.log(JSON.stringify({
        all: flat(textOf(root, true)),
        inputs: allElements(root).filter((el) => el.localName === "input").map((el) => el.type || el.getAttribute("type")),
      }));
      render(null, root);
    """, CFG={"language": language, "mode": "simple", "offices": []})
    assert form["inputs"] == ["file"]
    assert not FORBIDDEN.search(form["all"]), (language, FORBIDDEN.findall(form["all"]), form["all"])


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_mode_office_update_keeps_changes_open_and_has_no_forbidden_words(language):
    out = mount_card(UPDATE_CARD, language=language, mode="simple", reimport="demo", review_changes=True, body=r"""
      const technical = find(shell, "offices-import-technical")[0];
      console.log(JSON.stringify({
        open: technical.hasAttribute("open"),
        seen: flat(textOf(shell, false)),
        all: flat(textOf(root, true)),
      }));
      render(null, root);
    """)
    assert out["open"] is True
    assert "notes/menu.md" in out["seen"]
    assert not FORBIDDEN.search(out["all"]), (language, FORBIDDEN.findall(out["all"]), out["all"])

    source_update = run_node(BASE_SETUP + READERS + r"""
      globalThis.fetch = async (path) => {
        if (String(path).endsWith("/stage-source-update")) return ok(__CARD__);
        return ok({});
      };
      render(html`<${OfficeSourceUpdate} token="token" officeId="demo" onDone=${() => {}} />`, root);
      const btn = allElements(root).find((el) => el.localName === "button");
      btn.emit("click");
      await waitUntil(() => find(root, "offices-import-card").length > 0);
      await new Promise((resolve) => setTimeout(resolve, 30));
      const technical = find(root, "offices-import-technical")[0];
      console.log(JSON.stringify({
        open: technical.hasAttribute("open"),
        all: flat(textOf(root, true)),
      }));
      render(null, root);
    """, CFG={"language": language, "mode": "simple", "offices": []}, CARD=UPDATE_CARD)
    assert source_update["open"] is True
    assert not FORBIDDEN.search(source_update["all"]), (language, FORBIDDEN.findall(source_update["all"]))


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_mode_explain_and_rehearsal_have_no_forbidden_words(language):
    report = {
        "stage_id": "s1", "source": "model", "reason": "",
        "areas": [
            {"id": "menu_area", "name": "Menu", "workflows": [{"id": "cafe__menu", "description": "Prepares the menu."}]},
            {"id": "empty_area", "name": "Empty", "workflows": []},
        ],
        "tools": [
            {"area": "menu_area", "workflow": "cafe__menu", "step": "write_it", "tool": "file.write", "title": "Write file",
             "known": True, "impact": "write", "permission": "each_call",
             "reads": [{"argument": "path", "path": None, "from_input": "topic"}],
             "writes": [{"argument": "path", "path": "notes/menu.md", "from_input": None}]},
        ],
        "inputs": [
            {"area": "menu_area", "workflow": "cafe__menu", "unverified": True, "reason": "function_step"},
            {"area": "menu_area", "workflow": "cafe__menu", "unverified": True, "reason": "prompt_not_in_package"},
            {"area": "menu_area", "workflow": "cafe__menu", "unverified": True, "reason": "workflow_unreadable"},
        ],
        "inputs_unasked": [{"area": "menu_area", "workflow": "cafe__menu", "inputs": ["spare"]}],
        "inputs_missing": [{"area": "menu_area", "workflow": "cafe__menu", "inputs": ["ghost"]}],
        "needs_file_tools_root": [{"area": "menu_area", "workflow": "cafe__menu"}],
        "code": {"files": ["areas/menu/functions.py"], "checked": False, "run_in_rehearsal": False},
        "findings": [{"path": "areas/menu/README.md", "line": 4, "type": "email"}],
        "unverified": ["areas/menu/logo.png"],
        "explanation": {
            "summary": "This office prepares a weekly menu.",
            "areas": [{"area": "menu_area", "text": "Menu prepares the weekly list."}],
            "tools": [{"tool": "file.write", "text": "Saves the list after approval."}],
            "answer": "It writes notes/menu.md.",
        },
    }
    trial = {
        "state": "finished", "folder_deleted": True, "flows_omitted": 1,
        "files": [{"path": "notes/menu.md", "size": 20}],
        "flows": [
            {"area": "menu_area", "workflow": "cafe__menu", "status": "completed", "reason": "",
             "steps": [{"id": "write_it", "state": "ran"}],
             "inputs": {"synthetic": ["topic"], "missing": ["ghost"]}, "files": [{"path": "notes/menu.md", "size": 20}]},
            {"area": "menu_area", "workflow": "broken_job", "status": "not_rehearsed", "reason": "workflow_unreadable", "steps": []},
        ],
    }

    out = run_node(BASE_SETUP + READERS + r"""
      const am = await import(__ASSISTANT_MODEL__);
      const im = await import(__IMPORT_MODEL__);
      globalThis.fetch = async (path) => {
        const url = String(path).split("?")[0];
        if (url.endsWith("/checks")) return ok(__REPORT__);
        if (url.endsWith("/explain")) return ok(__REPORT__);
        if (url.endsWith("/rehearse")) return ok(__TRIAL__);
        return ok({});
      };
      render(html`<${ImportOffice} token="token" initialCard=${__CARD__} onDone=${() => {}} />`, root);
      await waitUntil(() => find(root, "offices-import-card").length > 0);
      const explainEntry = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.ia.entry"));
      explainEntry.emit("click");
      await waitUntil(() => find(root, "offices-ia-report").length > 0);
      const askBtn = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.ia.explain"));
      const form = allElements(root).find((el) => el.localName === "form" && hasClass(el, "offices-ia-form"));
      form.emit("submit");
      await waitUntil(() => flat(textOf(find(root, "offices-ia-report")[0], true)).includes("It writes notes/menu.md."));
      const tryBtn = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.ia.rehearse"));
      tryBtn.emit("click");
      await waitUntil(() => find(root, "offices-ia-result").length > 0);

      const pauses = [
        { reason: "cloud_confirmation_required", model: "cloud_fast", receives: ["a.md"] },
        { reason: "secret_review_required", approval_id: "ap1" },
        { reason: "budget_cut" },
        { reason: "refused" },
        { reason: "limit_reached", limit: { resets_at: null } },
        { reason: "cloud_not_allowed" },
        { reason: "other_pause" },
      ].map((p) => am.pauseView(p));

      const simpleReport = am.reportView(im.plainReport(__REPORT__), { advanced: false });
      const simpleTrial = am.rehearsalView(im.plainTrial(__TRIAL__), { advanced: false });
      console.log(JSON.stringify({
        mountedAll: flat(textOf(root, true)),
        pauses,
        simpleReport,
        simpleTrial,
      }));
      render(null, root);
    """, CFG={"language": language, "mode": "simple", "offices": []}, CARD=STAGED, REPORT=report, TRIAL=trial)

    def all_strings(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [item for row in value for item in all_strings(row)]
        if isinstance(value, dict):
            return [item for val in value.values() for item in all_strings(val)]
        return []

    assert not FORBIDDEN.search(out["mountedAll"]), (language, FORBIDDEN.findall(out["mountedAll"]), out["mountedAll"])
    pauses_text = " ".join(all_strings(out["pauses"]))
    assert not FORBIDDEN.search(pauses_text), (language, FORBIDDEN.findall(pauses_text), pauses_text)
    report_text = " ".join(all_strings(out["simpleReport"]))
    assert not FORBIDDEN.search(report_text), (language, FORBIDDEN.findall(report_text), report_text)
    trial_text = " ".join(all_strings(out["simpleTrial"]))
    assert not FORBIDDEN.search(trial_text), (language, FORBIDDEN.findall(trial_text), trial_text)


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_mode_server_errors_have_no_forbidden_words(language):
    errors = [
        {"status": 409, "code": "invalid_state", "message": "Workflow YAML failed", "details": {"reason": "office_has_code"}},
        {"status": 409, "code": "invalid_state", "message": "Workflow expired", "details": {"reason": "office_stage_expired"}},
        {"status": 409, "code": "invalid_state", "message": "Workflow changed", "details": {"reason": "office_changed_since_card"}},
        {"status": 413, "code": "too_large", "message": "Too large", "details": {}},
        {"status": 409, "code": "busy", "message": "Busy", "details": {"reason": "bundle_busy"}},
        {"status": 409, "code": "exists", "message": "Exists", "details": {"reason": "office_area_exists"}},
        {"status": 409, "code": "not_approved", "message": "Not approved", "details": {"reason": "office_install_not_approved"}},
        {"status": 409, "code": "unavailable", "message": "Unavailable", "details": {"reason": "office_source_unavailable"}},
        {"status": 409, "code": "changed", "message": "Changed", "details": {"reason": "office_source_changed"}},
        {"status": 409, "code": "unchanged", "message": "Unchanged", "details": {"reason": "office_source_unchanged"}},
        {"status": 422, "code": "risk", "message": "Risk", "details": {"reason": "risk_ack_required"}},
        {"status": 409, "code": "adv", "message": "Advanced", "details": {"reason": "advanced_mode_required", "action": "install_code"}},
        {"status": 409, "code": "adv", "message": "Advanced", "details": {"reason": "advanced_mode_required", "action": "install_folder"}},
        {"status": 422, "code": "zip", "message": "Invalid", "details": {"reason": "zip_invalid"}},
        {"status": 422, "code": "zip", "message": "Unsafe", "details": {"reason": "zip_unsafe_entry"}},
        {"status": 401, "code": "session", "message": "No session", "details": {"reason": "approval_session_unavailable"}},
        {"status": 409, "code": "click", "message": "Click", "details": {"reason": "user_click_required"}},
        {"status": 409, "code": "rehearsal_required", "message": "Try this office in Mock", "details": {"reason": "office_rehearsal_required"}},
        {"status": 500, "code": "unknown_err", "message": "Workflow YAML schema prompt FILE_TOOLS_ROOT functions.py contracts.py register_function", "details": {"reason": "some_unmapped_reason"}},
    ]
    rehearse_errors = [
        {"status": 409, "code": "invalid_state", "message": "Busy", "details": {"reason": "office_rehearsal_busy"}},
        {"status": 409, "code": "invalid_state", "message": "Unsafe", "details": {"reason": "office_rehearsal_folder_unsafe"}},
        {"status": 422, "code": "invalid_request", "message": "The package has no workflow to rehearse", "details": {"reason": "office_rehearsal_no_workflows"}},
        {"status": 422, "code": "invalid_request", "message": "That area or workflow is not in the package", "details": {"reason": "office_rehearsal_unknown_flow"}},
        {"status": 409, "code": "invalid_state", "message": "Expired", "details": {"reason": "office_stage_expired"}},
        {"status": 422, "code": "invalid_request", "message": "Invalid proposal", "details": {"reason": "office_import_invalid_explanation"}},
        {"status": 422, "code": "invalid_request", "message": "Bad question", "details": {"field": "question"}},
        {"status": 0, "code": "network_error", "message": "x", "details": {}},
        {"status": 401, "code": "unauthorized", "message": "Missing workflow token", "details": {}},
        {"status": 500, "code": "http_500", "message": "Workflow YAML schema prompt FILE_TOOLS_ROOT functions.py contracts.py register_function", "details": {}},
    ]

    out = run_node(BASE_SETUP + READERS + r"""
      const am = await import(__ASSISTANT_MODEL__);
      let nextStageErr = null;
      let nextRehearseErr = null;
      globalThis.fetch = async (path) => {
        const url = String(path).split("?")[0];
        if (url.endsWith("/stage-zip") && nextStageErr) {
          const e = nextStageErr; nextStageErr = null;
          return { ok: false, status: e.status, json: async () => ({ detail: { code: e.code, message: e.message, details: e.details } }) };
        }
        if (url.endsWith("/rehearse") && nextRehearseErr) {
          const e = nextRehearseErr; nextRehearseErr = null;
          return { ok: false, status: e.status, json: async () => ({ detail: { code: e.code, message: e.message, details: e.details } }) };
        }
        return ok({});
      };

      const stageAlerts = [];
      for (const err of __ERRORS__) {
        nextStageErr = err;
        render(html`<${ImportOffice} token="token" onDone=${() => {}} />`, root);
        await waitUntil(() => find(root, "offices-import-form").length > 0);
        const input = allElements(root).find((el) => el.localName === "input" && (el.type || el.getAttribute("type")) === "file");
        input.emit("change", { target: { files: [{ name: "x.zip", size: 4, arrayBuffer: async () => new Uint8Array([1, 2, 3, 4]).buffer }], value: "" } });
        await waitUntil(() => find(root, "offices-import-file").length > 0);
        const reviewBtn = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.import.review"));
        reviewBtn.emit("click");
        await waitUntil(() => allElements(root).some((el) => el.getAttribute("role") === "alert"));
        const alert = allElements(root).find((el) => el.getAttribute("role") === "alert");
        stageAlerts.push(flat(textOf(alert, true)));
        render(null, root);
      }

      const rehearseAlerts = [];
      for (const err of __REHEARSE_ERRORS__) {
        nextRehearseErr = err;
        render(html`<${ImportOffice} token="token" initialCard=${__CARD__} onDone=${() => {}} />`, root);
        await waitUntil(() => find(root, "offices-import-card").length > 0);
        const tryBtn = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.ia.rehearse"));
        tryBtn.emit("click");
        await waitUntil(() => allElements(root).some((el) => el.getAttribute("role") === "alert"));
        const alert = allElements(root).find((el) => el.getAttribute("role") === "alert");
        rehearseAlerts.push(flat(textOf(alert, true)));
        render(null, root);
      }

      const directAssistant = __REHEARSE_ERRORS__.map((err) => am.failureView(err, { advanced: false }).text);
      console.log(JSON.stringify({ stageAlerts, rehearseAlerts, directAssistant }));
    """, CFG={"language": language, "mode": "simple", "offices": []}, CARD=STAGED, ERRORS=errors, REHEARSE_ERRORS=rehearse_errors)

    for bucket in ("stageAlerts", "rehearseAlerts", "directAssistant"):
        assert len(out[bucket]) >= 8
        for msg in out[bucket]:
            assert msg and not FORBIDDEN.search(msg), (language, bucket, msg)
    # a lost connection and a closed session keep their own sentence; only the rest is «try again»
    offline, closed, unknown = out["directAssistant"][-3:]
    assert len({offline, closed, unknown}) == 3
    assert unknown == ("This could not be done. Try again." if language == "en" else "No se pudo hacer. Inténtalo de nuevo.")


@needs_node
def test_simple_help_texts_for_import_and_explain_have_no_forbidden_words():
    out = run_node("""
      const { HELP } = await import(__HELP__);
      const { default: dict } = await import(__EXT_I18N__);
      const topics = [
        "offices.import_office",
        "offices.import_card_simple",
        "offices.install",
        "offices.import_assistant",
        "offices.import_assistant_question",
        "offices.import_assistant_cloud",
        "offices.rehearse",
        "offices.create_use",
      ];
      console.log(JSON.stringify({
        en: Object.fromEntries(topics.map((topic) => [topic, HELP[topic]])),
        es: Object.fromEntries(topics.map((topic) => [topic, dict.es["help." + topic]])),
      }));
    """)
    for lang in ("en", "es"):
        for topic, entry in out[lang].items():
            assert entry, (lang, topic)
            joined = " ".join([entry["title"], entry["hint"], *entry["more"]])
            assert not FORBIDDEN.search(joined), (lang, topic, FORBIDDEN.findall(joined), joined)
    en_card = " ".join(out["en"]["offices.import_card_simple"]["more"]).lower()
    es_card = " ".join(out["es"]["offices.import_card_simple"]["more"]).lower()
    assert "without running them" in en_card and "limited scope" in en_card and "no scan was done" in en_card and "approves the teams" in en_card
    assert "sin ejecutarlos" in es_card and "alcance limitado" in es_card and "no se hizo la revisión" in es_card and "aprueban los equipos" in es_card


@needs_node
def test_advanced_mode_keeps_technical_texts_and_author_or_model_texts_are_untouched():
    adv = mount_card(STAGED, language="en", mode="advanced", body=r"""
      const technical = find(shell, "offices-import-technical")[0];
      console.log(JSON.stringify({
        seen: flat(textOf(shell, false)),
        technical: flat(textOf(technical, true)),
        topics: allHelpTopics(root),
      }));
      render(null, root);
    """)
    assert "contracts.py was not run" in adv["seen"]
    assert "functions.py" in adv["seen"]
    assert "YAML contracts with a valid schema" in adv["technical"]
    assert "Workflows:" in adv["technical"] and "FILE_TOOLS_ROOT" in adv["technical"]
    assert "register_function IDs" in adv["technical"]
    assert any(topic.startswith("help-offices-card-") for topic in adv["topics"]), adv["topics"]

    author_card = {
        **PLAIN_CARD,
        "office": {"id": "custom", "name": "Workflow Studio"},
        "areas": [{**PLAIN_CARD["areas"][0], "name": "YAML Team"}],
    }
    author_report = {
        "stage_id": "s_plain", "source": "model", "reason": "",
        "areas": [{"id": "menu_area", "name": "YAML Team", "workflows": [{"id": "weekly_menu", "description": "Reads your prompt."}]}],
        "tools": [], "inputs": [], "inputs_unasked": [], "inputs_missing": [], "needs_file_tools_root": [],
        "code": {"files": []}, "findings": [], "unverified": [],
        "explanation": {"summary": "Uses YAML contracts.", "areas": [{"area": "menu_area", "text": "Handles prompt."}], "tools": [], "answer": "Answers prompt."},
    }
    simple_author = run_node(BASE_SETUP + READERS + r"""
      globalThis.fetch = async (path) => String(path).endsWith("/checks") ? ok(__REPORT__) : ok({});
      render(html`<${ImportOffice} token="token" initialCard=${__CARD__} onDone=${() => {}} />`, root);
      await waitUntil(() => find(root, "offices-import-card").length > 0);
      const explainEntry = allElements(root).find((el) => el.localName === "button" && el.textContent.trim() === t("ext.offices.ia.entry"));
      explainEntry.emit("click");
      await waitUntil(() => find(root, "offices-ia-report").length > 0);
      console.log(JSON.stringify(flat(textOf(root, true))));
      render(null, root);
    """, CFG={"language": "en", "mode": "simple", "offices": []}, CARD=author_card, REPORT=author_report)
    for kept in ("Workflow Studio", "YAML Team", "Reads your prompt.", "Uses YAML contracts.", "Handles prompt."):
        assert kept in simple_author, kept

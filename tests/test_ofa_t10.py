# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T10: each office says one thing about its state, in plain words, with one next step; codes stay inside «Details»."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from multiagent.services.offices import OFFICE_NOTICE
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions" / "offices"
PATHS = {"__VIEW__": EXT / "index.js", "__IMPORT__": EXT / "import.js", "__MODEL__": EXT / "model.js",
         "__IMPORT_MODEL__": EXT / "import-model.js", "__EXT_I18N__": EXT / "i18n.js", "__I18N__": JS / "i18n.js",
         "__MODE__": JS / "gui-mode.js", "__PREACT__": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"}
CODES = ["team_not_approved", "requirement_missing", "installed_bundle_changed", "menu_writer", "cafe__menu", "codex_cli",
         "ollama:llama3", "menu_area"]


def run_node(body: str, **values):
    for key, path in PATHS.items():
        body = body.replace(key, json.dumps(path.as_uri()))
    for key, value in values.items():
        body = body.replace(f"__{key}__", json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-e", body], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# --- the one state -------------------------------------------------------------------------------------------------------

TEAM = {"code": "team_not_approved", "fix": {"label": "x", "href": "#new/team/v1", "action": None}}
APP = {"code": "requirement_missing", "fix": {"label": "x", "href": "#apps", "action": None}}
CHANGED = {"code": "installed_bundle_changed", "fix": {"label": "x", "href": None, "action": "reimport"}}


def area(ident, name, *degraded, state="idle", members=()):
    return {"id": ident, "name": name, "state": state, "members": list(members), "degraded": list(degraded)}


def scene(*areas, orchestrator="idle", plan=None, state="ok"):
    return {"office": {"id": "o", "name": "O", "state": state}, "orchestrator": {"state": orchestrator, "plan": plan}, "areas": list(areas)}


def statuses(language, cases):
    return run_node("""
      const ui = await import(__I18N__); await import(__EXT_I18N__); ui.setLanguage(__LANG__);
      const m = await import(__MODEL__);
      console.log(JSON.stringify(__CASES__.map((c) => m.officeStatus(c.office, c.scene, c.detail, { offline: c.offline }))));
    """, LANG=language, CASES=[{"office": {"id": "o", "name": "O", "state": "ok"}, "detail": None, "offline": False, **case} for case in cases])


@needs_node
def test_each_state_and_the_order_between_them():
    three = [area("menu", "Menú", TEAM), area("shop", "Compras", TEAM), area("news", "Avisos", TEAM)]
    cases = [
        {"scene": scene(*three), "offline": True},
        {"scene": None, "offline": True},
        {"scene": None},
        {"scene": scene(area("menu", "Menú", TEAM, state="doing"), area("shop", "Compras"))},
        {"scene": scene(area("menu", "Menú", members=[{"id": "a", "state": "doing"}]))},
        {"scene": scene(area("menu", "Menú"), orchestrator="doing")},
        {"scene": scene(area("menu", "Menú", state="ready"))},
        {"scene": scene(*three)},
        {"scene": scene(area("menu", "Menú", TEAM, APP), area("shop", "Compras", CHANGED))},
        {"scene": scene(area("menu", "Menú", TEAM), state="degraded")},
        {"scene": scene(area("menu", "Menú", APP), area("shop", "Compras", APP))},
        {"scene": scene(area("menu", "Menú", APP), area("shop", "Compras", CHANGED))},
        {"scene": scene(area("menu", "Menú", state="review"))},
        {"scene": scene(area("menu", "Menú"), state="degraded")},
        {"scene": scene(area("menu", "Menú", state="done"))},
        {"scene": scene()},
    ]
    out = statuses("es", cases)
    assert [row["kind"] for row in out] == ["offline", "offline", "loading", "working", "working", "working", "ready", "approve",
                                            "approve", "approve", "step", "step", "step", "step", "ready", "ready"]
    labels = [row["label"] for row in out]
    assert labels[3] == "Trabajando" and labels[7] == "Falta aprobar 3 equipos" and labels[8] == "Falta aprobar 1 equipo"
    assert labels[10] == "Falta 1 paso" and labels[11] == "Faltan 2 pasos" and labels[14] == "Lista para trabajar"
    # what is missing travels with the state, also while the office works
    assert [team["name"] for team in out[3]["teams"]] == ["Menú"]
    assert [team["href"] for team in out[7]["teams"]] == ["#new/team/v1"] * 3
    assert [step["code"] for step in out[8]["steps"]] == ["requirement_missing", "installed_bundle_changed"]
    # one next step: the first missing thing, or asking for a job
    assert [row["next"] for row in out[7:9]] == ["approve", "approve"] and out[10]["next"] == "step" and out[14]["next"] == "ask"
    assert out[0]["next"] == "" and out[2]["next"] == "" and out[3]["next"] == "ask"


@needs_node
def test_it_never_says_ready_with_a_team_that_is_not_approved():
    detail = {"areas": [{"id": "menu", "name": "Menú", "team": {"status": "proposed", "version_id": "v 9"}},
                        {"id": "news", "name": "Avisos", "team": {"status": None, "version_id": None}}]}
    states = ["idle", "done", "cancelled", "failed", "review", "changes", "doing", "todo", "blocked", "ready"]
    cases = [{"scene": scene(area("menu", "Menú", {"code": "team_not_approved"}, state=state))} for state in states]
    cases += [{"scene": scene(), "detail": detail}, {"scene": scene(area("menu", "Menú")), "detail": detail}]
    out = statuses("en", cases)
    assert all(row["kind"] != "ready" and row["teams"] for row in out[:-1]), out
    # an area the scene does not carry is read from the detail; for one it does carry, the scene is the newer read
    assert out[-2]["teams"] == [{"areaId": "menu", "name": "Menú", "href": "#new/team/v%209"}] and out[-2]["label"] == "1 team to approve"
    assert out[-1]["kind"] == "ready"


@needs_node
def test_rows_say_the_team_is_missing_and_never_that_the_area_is_free():
    out = {}
    for language in ("en", "es"):
        out[language] = run_node("""
          const ui = await import(__I18N__); await import(__EXT_I18N__); ui.setLanguage(__LANG__);
          const m = await import(__MODEL__);
          const rows = m.officeRows(__SCENE__, null, "simple");
          console.log(JSON.stringify(rows.map((row) => [row.title, row.label])));
        """, LANG=language, SCENE=scene(area("menu_area", "menu_area", TEAM, members=[{"id": "menu_writer", "name": "menu_writer"}]),
                                         area("shop", "Compras")))
    assert out["es"] == [["Coordinación", "Sin trabajo ahora"], ["Menu area", "Falta aprobar su equipo"],
                         ["Menu writer", "Sin trabajo ahora"], ["Compras", "Sin trabajo ahora"]]
    assert [label for _, label in out["en"]] == ["Not working now", "Its team needs your approval", "Not working now", "Not working now"]


# --- the card ------------------------------------------------------------------------------------------------------------

CARD = DOM_PRELUDE + r"""
  document.addEventListener = () => {}; document.removeEventListener = () => {};
  const { setLanguage } = await import(__I18N__);
  const { setCurrentMode } = await import(__MODE__);
  const { render, html } = await import(__PREACT__);
  const { OfficesView } = await import(__VIEW__);
  const cfg = __CFG__;
  setLanguage(cfg.language); setCurrentMode(cfg.mode);
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  globalThis.fetch = async (path) => {
    const url = String(path).split("?")[0];
    if (url === "/gui/api/offices") return ok({ offices: cfg.offices });
    if (url.endsWith("/scene")) return ok(cfg.scene);
    if (url.endsWith("/privacy")) return ok({ areas: [] });
    return ok({ ...cfg.offices[0], ...cfg.detail });
  };
  const find = (root, cls) => allElements(root).filter((n) => hasClass(n, cls));
  const TECHNICAL = ["offices-details", "offices-import-technical", "offices-ia-technical"];
  const seen = (node, folds = false) => node.nodeType === 3 ? node.data : node.hidden || (!folds && TECHNICAL.some((name) => hasClass(node, name))) ? ""
    : node.childNodes.map((child) => seen(child, folds)).join(" ");
  const flat = (text) => text.replace(/\s+/g, " ").replace(/ ([:,.])/g, "$1").trim();
  const isPrimary = (n) => ["a", "button"].includes(n.localName) && hasClass(n, "btn") && !hasClass(n, "secondary");
  const root = document.createElement("div");
  render(html`<${OfficesView} token="token" route=${null} />`, root);
"""

DETAIL = {"requirements": {"areas": [{"id": "menu_area", "covered": True, "text": "You can cover this with codex_cli.",
                                       "by": [{"id": "codex_cli", "kind": "executor", "label": "codex_cli"}]}]}, "areas": []}
WORKER = {"id": "menu_writer", "kind": "agent", "name": "menu_writer", "state": "idle", "worker": "ollama:llama3"}


def card(language="en", mode="simple", offices=None, body="", **kwargs):
    config = {"language": language, "mode": mode, "offices": [{"id": "demo_office", "name": "Demo", "state": "ok"}] if offices is None else offices,
              "detail": DETAIL, "scene": kwargs.get("scene")}
    return run_node(CARD + body, CFG=config)


READ_CARD = r"""
  await waitUntil(() => find(root, "offices-area").length > 0);
  await new Promise((resolve) => setTimeout(resolve, 30));
  const notices = find(root, "offices-degraded");
  const area = find(root, "offices-area")[0];
  const out = {
    state: flat(seen(find(root, "offices-office-state")[0])), notices: notices.map((n) => flat(seen(n))),
    links: notices.flatMap((n) => allElements(n)).filter((n) => ["a", "button"].includes(n.localName) && hasClass(n, "btn"))
      .map((n) => [n.localName, flat(seen(n)), n.getAttribute("href"), isPrimary(n)]),
    primary: allElements(root).filter(isPrimary).map((n) => flat(seen(n))),
    ask: allElements(root).filter((n) => n.localName === "a" && (n.getAttribute("href") || "").startsWith("#new/office/")).map((n) => [flat(seen(n)), n.getAttribute("href")]),
    open: find(root, "offices-area").map((n) => [n.localName, n.hasAttribute("open")]),
    seen: flat(seen(root)), all: flat(seen(root, true)), details: find(root, "offices-details").length,
    directButtons: allElements(root).filter((n) => n.localName === "button" && hasClass(n, "btn")).map((n) => flat(seen(n))),
    includeCode: find(root, "offices-include-code").length,
  };
  out.menus = [];
  for (const more of find(root, "offices-more")) {
    more.emit("click");
    await waitUntil(() => find(root, "offices-menu").length === 1);
    out.menus.push(allElements(find(root, "offices-menu")[0]).filter((n) => n.getAttribute("role") === "menuitem").map((n) => flat(seen(n))));
    more.emit("click");
    await waitUntil(() => find(root, "offices-menu").length === 0);
  }
  console.log(JSON.stringify(out));
  render(null, root);
"""
MISSING = scene(area("menu_area", "Menú", TEAM, members=[WORKER]), area("shop", "Compras", TEAM), area("news", "Avisos", {**TEAM, "fix": None}, APP))


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_one_notice_lists_everything_missing_with_one_link_per_team(mode):
    out = card("es", mode, scene=MISSING, body=READ_CARD)
    assert out["state"] == "Falta aprobar 3 equipos"
    assert len(out["notices"]) == 1
    assert "Falta aprobar 3 equipos: Menú, Compras y Avisos" in out["notices"][0]
    assert "Falta conectar una app: Avisos" in out["notices"][0]
    # one link per team that has one (nothing approves several at once), and only the first is the main action of the page
    assert out["links"] == [["a", "Revisar y aprobar Menú", "#new/team/v1", True], ["a", "Revisar y aprobar Compras", "#new/team/v1", False],
                            ["a", "Conectar una app", "#apps", False]]
    assert out["primary"] == ["Revisar y aprobar Menú"]
    assert out["ask"][0] == ["Pedirle un trabajo", "#new/office/demo_office"]          # still there, as the second choice
    for word in ("Libre", "Lista", "Funciona a medias"):
        assert not re.search(rf"\b{word}\b", out["seen"]), word


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_areas_are_folded_codes_are_in_details_and_no_action_is_lost(mode):
    out = card("en", mode, scene=MISSING, body=READ_CARD)
    assert out["open"] == [["details", False]] * 3
    assert not [code for code in CODES if code in out["seen"]], out["seen"]
    assert out["menus"][-1] == ["Export office", "Prepare the export with the assistant", "Import again", "Privacy", "Remove"]
    assert out["menus"][:-1] == [["Export area", "Remove"]] * 3
    assert "Add an area" in out["directButtons"]
    assert not {"Export office", "Export area", "Remove", "Privacy"} & set(out["directButtons"])
    assert "Can work with: Codex" in out["seen"]
    if mode == "advanced":
        assert out["includeCode"] == 1 and out["details"] == 3
        for code in ("team_not_approved", "menu_writer", "menu_area", "codex_cli", "ollama:llama3"):
            assert code in out["all"], code
    else:
        assert out["includeCode"] == 0 and out["details"] == 0


@needs_node
def test_a_ready_office_offers_a_job_first_and_a_working_one_says_so():
    ready = card("en", scene=scene(area("shop", "Shopping")), body=READ_CARD)
    assert ready["state"] == "Ready to work" and ready["notices"] == []
    assert ready["primary"] == ["Ask for a job"]
    assert "Not working now" in ready["seen"] and "Available" not in ready["seen"]
    working = card("en", scene=scene(area("shop", "Shopping", state="doing")), body=READ_CARD)
    assert working["state"] == "Working" and working["notices"] == [] and working["primary"] == ["Ask for a job"]


@needs_node
def test_a_changed_office_offers_to_import_it_again_from_the_notice():
    out = card("en", scene=scene(area("shop", "Shopping", CHANGED), area("news", "News", CHANGED)), body=r"""
      await waitUntil(() => find(root, "offices-degraded").length > 0);
      const notice = find(root, "offices-degraded")[0];
      const button = allElements(notice).find((n) => n.localName === "button" && hasClass(n, "btn"));
      const before = { state: flat(seen(find(root, "offices-office-state")[0])), text: flat(seen(notice)), label: flat(seen(button)) };
      button.emit("click");
      await waitUntil(() => find(root, "offices-importer").length > 0);
      console.log(JSON.stringify({ ...before, title: flat(seen(find(root, "offices-import-title")[0])) }));
      render(null, root);
    """)
    assert out["state"] == "1 step missing" and "Changed since your review: Shopping and News" in out["text"]
    assert out["label"] == "Reimport the office" and out["title"] == "Import the office again"


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_without_offices_the_page_says_what_one_is_and_nothing_opens_by_itself(mode):
    out = card("es", mode, offices=[], body=r"""
      await waitUntil(() => find(root, "offices-empty").length > 0);
      await new Promise((resolve) => setTimeout(resolve, 60));
      console.log(JSON.stringify({ empty: flat(seen(find(root, "offices-empty")[0])), importer: find(root, "offices-importer").length,
        primary: allElements(root).filter(isPrimary).map((n) => flat(seen(n))) }));
      render(null, root);
    """)
    assert out["empty"].startswith("Todavía no tienes oficinas") and "Una oficina reúne áreas" in out["empty"]
    assert out["importer"] == 0 and out["primary"] == ["Crear una oficina"]    # OFA-T11: creating one comes first


# --- the import card -----------------------------------------------------------------------------------------------------

STAGED = {
    "stage_id": "s1", "approval_id": "ap1", "fingerprint": "f1", "level": "code", "notice": OFFICE_NOTICE, "office": {"name": "Demo"},
    "risk_ack_required": True, "file_tools_configured": False, "import_checks": {"rehearsal_required": False},
    "scan": {"state": "off", "areas": {"menu_area": {"state": "not_installed"}}},
    "code": {"present": True, "files": ["areas/menu/functions.py"], "functions": ["cafe.menu.register"], "functions_unverified": True,
             "python_contracts": ["PrivateOutput"], "python_contracts_unverified": True},
    "areas": [
        {"id": "menu_area", "name": "Menu", "data_class": "restricted", "members": [{"id": "menu_writer", "kind": "agent", "name": "menu_writer"}],
         "requires": {"covered": True, "text": "You can cover this with codex_cli.", "by": [{"id": "codex_cli", "kind": "executor"}]},
         "declares": {"workflows": ["cafe__menu"], "contracts": [], "roles": ["menu_writer"]},
         "workflow_declarations": [{"id": "cafe__menu", "roles": ["menu_writer"], "file_tools": ["file.write"]}]},
        {"id": "shop", "name": "Shopping", "data_class": "non_sensitive", "members": [], "requires": {"covered": False, "missing": ["files"], "text": "x"}},
    ],
}
IMPORT = CARD.split("  const root = document")[0] + r"""
  const { ImportOffice } = await import(__IMPORT__);
  const calls = [];
  globalThis.fetch = async (path, options = {}) => {
    calls.push([String(path).split("?")[0], options.body ? JSON.parse(options.body) : null]);
    if (String(path).endsWith("/challenge")) return ok({ code: "once", sha256: "f1" });
    return ok({});
  };
  const root = document.createElement("div");
  let done = 0;
  render(html`<${ImportOffice} token="token" initialCard=${__CARD__} onDone=${() => { done += 1; }} />`, root);
  await waitUntil(() => find(root, "offices-import-card").length > 0);
  await new Promise((resolve) => setTimeout(resolve, 30));
  const shell = find(root, "offices-import-card")[0];
"""


def staged(body, language="en", mode="simple", card_data=STAGED):
    return run_node(IMPORT + body, CFG={"language": language, "mode": mode, "offices": []}, CARD=card_data)


READ_IMPORT = r"""
  const technical = find(shell, "offices-import-technical")[0];
  console.log(JSON.stringify({ summary: find(shell, "offices-import-summary").flatMap((n) => n.childNodes).map((n) => flat(seen(n))),
    first: shell.childNodes.filter((n) => n.nodeType === 1).slice(0, 2).map((n) => n.getAttribute("class")),
    primary: allElements(shell).filter(isPrimary).map((n) => flat(seen(n))), seen: flat(seen(shell)), technical: flat(seen(technical, false) || technical.childNodes.map((n) => seen(n)).join(" ")),
    fold: [technical.localName, technical.hasAttribute("open")], risk: find(shell, "offices-risk-ack").length }));
  render(null, root);
"""


@needs_node
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_the_import_card_starts_with_three_lines_and_has_one_main_button(mode):
    out = staged(READ_IMPORT, mode=mode)
    assert out["first"] == ["offices-import-title", "offices-import-summary"]
    assert out["summary"] == ["What it is: Includes custom code", "Areas it brings: Menu and Shopping",
                              "Data it touches: Menu (Local only) and Shopping (Normal)"]
    assert out["primary"] == ["Install office"]
    assert out["fold"] == ["details", False]
    # what changes the decision stays in sight, in both modes
    contracts_warning = "contracts.py was not run" if mode == "advanced" else "have not been verified before approval"
    for warning in ("This office includes custom code.", "the file was not run", contracts_warning, "No office scanner is available",
                    "I accept the risks", "Installing also approves the teams in these areas", "Someone else wrote the instructions in this office",
                    "needs a folder", "An app is not connected: Shopping"):
        assert warning in out["seen"], warning
    assert out["risk"] == 1
    assert not [code for code in [*CODES, "file.write", "functions.py ("] if code in out["seen"]], out["seen"]
    # the rest is one press away, and the raw names only in advanced mode
    if mode == "advanced":
        assert "Workflow" in out["technical"] and "FILE_TOOLS_ROOT" in out["technical"]
    else:
        assert "Workflow" not in out["technical"] and "FILE_TOOLS_ROOT" not in out["technical"]
        assert "advanced mode" in out["technical"]
    raw = [code for code in ("cafe__menu", "menu_writer", "codex_cli", "file.write") if code in out["technical"]]
    assert raw == (["cafe__menu", "menu_writer", "codex_cli", "file.write"] if mode == "advanced" else [])


@needs_node
def test_while_the_scan_waits_the_only_main_button_is_the_scan():
    data = {**STAGED, "scan": {"state": "pending", "approval_id": "scan1"}}
    assert staged(READ_IMPORT, card_data=data)["primary"] == ["Allow the scan"]


@needs_node
def test_installing_asks_the_same_approval_as_before():
    out = staged(r"""
      const install = () => allElements(shell).find((n) => n.localName === "button" && n.textContent.trim() === "Install office");
      const blocked = install().disabled;
      const box = allElements(find(shell, "offices-risk-ack")[0]).find((n) => n.localName === "input");
      box.checked = true; box.emit("change");
      await waitUntil(() => !install().disabled);
      const before = calls.length;
      install().emit("click");
      await waitUntil(() => done === 1);
      console.log(JSON.stringify({ blocked, calls: calls.slice(before) }));
      render(null, root);
    """)
    assert out["blocked"] is True
    assert out["calls"] == [["/gui/api/approvals/ap1/challenge", {}],
                            ["/gui/api/approvals/ap1/decision", {"code": "once", "decision": "approve", "risk_ack": True}],
                            ["/gui/api/offices/stage/s1/install", {"approval_id": "ap1"}]]


@needs_node
def test_the_origin_notice_is_said_in_the_language_of_the_page_and_an_unknown_one_is_kept():
    out = run_node("""
      const ui = await import(__I18N__); await import(__EXT_I18N__); const m = await import(__IMPORT_MODEL__);
      const read = (language) => { ui.setLanguage(language); return m.originNotice(__NOTICE__); };
      console.log(JSON.stringify({ en: read("en"), es: read("es"), other: m.originNotice("Another notice."), none: m.originNotice("") }));
    """, NOTICE=OFFICE_NOTICE)
    assert out["en"] == "Someone else wrote the instructions in this office. An active app follows them within its working directory."
    assert out["es"].startswith("Otra persona escribió las instrucciones de esta oficina.") and "app" in out["es"]
    assert out["other"] == "Another notice." and out["none"] == ""


@needs_node
def test_the_explanation_names_workflows_and_steps_in_plain_words():
    report = {"stage_id": "s", "areas": [{"id": "menu_area", "name": "Menu", "workflows": [{"id": "cafe__menu", "description": "x"}]}],
              "tools": [{"area": "menu_area", "workflow": "cafe__menu", "step": "write_it", "tool": "file.write", "reads": [{"from_input": "main_topic"}]}],
              "inputs_missing": [{"area": "menu_area", "workflow": "cafe__menu", "inputs": ["main_topic"]}],
              "explanation": {"areas": [{"area": "menu_area", "text": "Writes."}]}}
    trial = {"state": "finished", "flows": [{"area": "menu_area", "workflow": "cafe__menu", "steps": [{"id": "write_it", "state": "ran"}],
                                             "inputs": {"synthetic": ["main_topic"], "missing": []}}]}
    out = run_node("const m = await import(__IMPORT_MODEL__); console.log(JSON.stringify([m.plainReport(__A__), m.plainTrial(__B__), m.plainReport(null)]));",
                   A=report, B=trial)
    text = json.dumps(out)
    for raw in ("menu_area", "cafe__menu", "write_it", "main_topic"):
        assert raw not in text, raw
    assert out[0]["areas"][0]["id"] == out[0]["explanation"]["areas"][0]["area"] == "Menu"          # the model's words still find their area
    assert out[0]["tools"][0]["tool"] == "file.write" and out[1]["flows"][0]["workflow"] == "Cafe menu" and out[2] is None


# --- texts ---------------------------------------------------------------------------------------------------------------

def test_english_and_spanish_have_the_same_keys_and_the_glossary_words():
    text = (EXT / "i18n.js").read_text(encoding="utf-8")
    en, es = re.split(r"\nconst es = ", text, maxsplit=1)
    keys = lambda block: re.findall(r'^  "(ext\.offices\.[a-z0-9_.]+)":', block, re.M)  # noqa: E731
    assert sorted(keys(en)) == sorted(keys(es)) and len(set(keys(en))) == len(keys(en))
    for gone in ('"Available"', "Needs attention", '"Libre"', "Funciona a medias", "funciona a medias", "Pídele algo a la oficina"):
        assert gone not in text + (EXT / "help.js").read_text(encoding="utf-8"), gone
    code = "".join((EXT / name).read_text(encoding="utf-8") for name in ("index.js", "model.js", "import.js", "import-model.js", "import-assistant.js"))
    for key in set(re.findall(r'"(ext\.offices\.[a-z0-9_.]*[a-z0-9])"', code)):
        assert key in keys(en), key

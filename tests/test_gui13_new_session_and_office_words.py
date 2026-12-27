# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T08: «New session» no longer draws an empty tag (`<>` is not a fragment in the vendored htm, it asks Preact for
createElement('')), and the Offices view shows its own words by `state` and by `code`, in the language of the page; the
text the server sends is only the fallback for a value the page does not know."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
JS = STATIC_DIR / "js"
EXT = STATIC_DIR / "extensions" / "offices"
VENDOR = STATIC_DIR / "vendor" / "htm-preact-standalone.module.js"

STATES = ["idle", "done", "cancelled", "failed", "review", "changes", "doing", "todo", "blocked", "ready"]
CODES = ["installed_bundle_changed", "bundle_not_installed", "team_not_approved", "requirement_missing"]
NEW_KEYS = [f"ext.offices.state.{s}" for s in STATES if s not in ("idle", "ready")] + [
    "ext.offices.fix.reimport", "ext.offices.fix.approve_team", "ext.offices.fix.connect_agent"]
ENGLISH_STATES = {"idle": "Not working now", "done": "Done", "cancelled": "Cancelled", "failed": "Failed",
                  "review": "Waiting for your review", "changes": "Changes requested", "doing": "In progress",
                  "todo": "Not started", "blocked": "Blocked", "ready": "Ready"}
SPANISH_FROM_LABELS = {"done": "Terminada", "cancelled": "Cancelada", "failed": "Falló", "review": "Espera tu revisión",
                       "changes": "Cambios pedidos", "doing": "En curso", "todo": "Pendiente", "blocked": "Bloqueada",
                       "ready": "Lista", "idle": "Sin trabajo ahora"}


def run_node(script: str):
    run = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                         encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


# --- fault 1: the empty tag ---------------------------------------------------------------------------------------------

@needs_node
def test_the_vendored_htm_reads_an_empty_tag_as_the_tag_name_empty_string():
    out = run_node(f"""
      const {{ html }} = await import({json.dumps(VENDOR.as_uri())});
      const fragment = html`<><b>x</b></>`;
      const roots = html`<b>x</b><i>y</i>`;
      console.log(JSON.stringify({{ fragmentType: fragment.type, rootsIsArray: Array.isArray(roots) }}));
    """)
    assert out == {"fragmentType": "", "rootsIsArray": True}


def test_no_template_uses_an_empty_tag():
    offenders = []
    for folder in (JS, STATIC_DIR / "extensions"):
        for path in sorted(folder.rglob("*.js")):
            text = path.read_text(encoding="utf-8")
            for number, line in enumerate(text.splitlines(), 1):
                if re.search(r"html`\s*<>|<>\s*$|</>", line) or re.search(r"[`>]\s*<>[<\s]", line):
                    offenders.append(f"{path.relative_to(STATIC_DIR)}:{number}")
    assert offenders == [], f"`<>` makes htm call createElement(''): {offenders}"


# --- fault 2: the words of Offices --------------------------------------------------------------------------------------

def _model(language: str) -> str:
    return f"""
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      await import({json.dumps((EXT / "i18n.js").as_uri())});
      ui.setLanguage({json.dumps(language)});
      const m = await import({json.dumps((EXT / "model.js").as_uri())});
    """


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_states_are_shown_by_state_not_by_the_server_text(language):
    out = run_node(_model(language) + f"""
      const states = {json.dumps(STATES)};
      const scene = {{
        orchestrator: {{ state: "idle", label: "Libre" }},
        areas: [{{ id: "a", name: "A", state: "review", label: "SERVER", members: states.map((s, i) => ({{ id: "m" + i, state: s, label: "SERVER" }})) }}],
      }};
      const rows = m.officeRows(scene, null);
      console.log(JSON.stringify(rows.map((r) => r.label)));
    """)
    coordinator, area, *members = out
    if language == "es":
        assert [coordinator, area] == ["Sin trabajo ahora", "Espera tu revisión"]
        assert members == [SPANISH_FROM_LABELS[s] for s in STATES]
    else:
        assert [coordinator, area] == ["Not working now", "Waiting for your review"]
        assert members == [ENGLISH_STATES[s] for s in STATES]
        assert "SERVER" not in out and "Libre" not in out
        assert not any(re.search(r"[áéíóúñ]", label) for label in out)
        assert len(set(members)) == len(STATES)


@needs_node
def test_an_unknown_state_keeps_the_server_label_and_none_means_free():
    out = run_node(_model("en") + """
      const rows = m.officeRows({ orchestrator: { state: "mystery", label: "Raro" },
        areas: [{ id: "a", state: "weird", label: "", members: [{ id: "x" }] }] }, null);
      console.log(JSON.stringify(rows.map((r) => r.label)));
    """)
    assert out == ["Raro", "Not working now", "Not working now"]


@needs_node
@pytest.mark.parametrize("language", ["en", "es"])
def test_fixes_are_shown_by_code_and_keep_href_and_action(language):
    out = run_node(_model(language) + f"""
      const entries = [
        {{ code: "installed_bundle_changed", fix: {{ label: "Reimportar la oficina", href: null, action: "reimport" }} }},
        {{ code: "bundle_not_installed", fix: {{ label: "Reimportar la oficina", href: null, action: "reimport" }} }},
        {{ code: "team_not_approved", fix: {{ label: "Aprobar equipo", href: "#new/team/v1", action: null }} }},
        {{ code: "requirement_missing", fix: {{ label: "Connect an agent", href: "#apps", action: null }} }},
        {{ code: "future_code", fix: {{ label: "Texto del servidor", href: "#x", action: null }} }},
        {{ code: "team_not_approved" }},
      ];
      console.log(JSON.stringify(entries.map((e) => m.degradedAction(e))));
    """)
    labels = [item["label"] for item in out]
    assert [(i["href"], i["action"]) for i in out] == [
        (None, "reimport"), (None, "reimport"), ("#new/team/v1", None), ("#apps", None), ("#x", None), (None, None)]
    assert labels[4] == "Texto del servidor" and labels[5] == ""
    if language == "es":
        assert labels[:4] == ["Reimportar la oficina", "Reimportar la oficina", "Revisar y aprobar", "Conectar una app"]
    else:
        assert labels[:4] == ["Reimport the office", "Reimport the office", "Review and approve", "Connect an app"]


def _dictionaries():
    text = (EXT / "i18n.js").read_text(encoding="utf-8")
    en, es = re.split(r"\nconst es = ", text, maxsplit=1)
    return en, es


def test_every_new_key_exists_in_english_and_spanish():
    en, es = _dictionaries()
    for key in NEW_KEYS + ["ext.offices.member.free", "ext.offices.state.ready"]:
        assert en.count(f'"{key}":') == 1, key
        assert es.count(f'"{key}":') == 1, key
    for state, words in SPANISH_FROM_LABELS.items():
        if state != "idle":
            assert f'"ext.offices.state.{state}": "{words}"' in es

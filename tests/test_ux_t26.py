# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T26: plain-language strings in new-session, pending, start, runs and plans."""
from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

FILES = ("new-session.js", "pending.js", "start.js", "runs.js", "plans.js")
EXPECTED_COUNTS = {
    "new-session.js": (775, 775),      # OFA-T17: 23 of the office chat, minus the 3 of the old office page; EXA-T25: 1; GUI5-T80: 13; OFA-T19: 55 of who does it, and 5 of little quota and the folder; UX-T33: 5 more; UX-T34: 3 more, minus «Start over»; SEC-T19: 2 more; USO-T20: 6 of the quota of each model; OFA-T26: 22 of the texts that a person adds; MOD-T11: 1 of a model that is gone; UX-T42: 6 twins of simple mode; USO-T22: 1 of a cost that is not known, and 3 of jobs still running in a folder
    "pending.js": (97, 110),     # UX-T39: the button that opens a decision; UX-T42: 2 help twins of simple mode
    "start.js": (47, 53),        # UX-T38: 7 of who works with you, and 4 that say «test mode» in simple mode; UX-T42: 1 twin, and 1 of help
    "runs.js": (251, 364),       # OFA-T19A: 15 help texts in Spanish; OFA-T29: 1 of the notes of an app; UX-T42: 7 help twins of simple mode; OFA-T27: 1 for questions; SEC-T22: 1 help text in Spanish, of the approval of a live message
    "plans.js": (179, 179),      # UX-T42: 1 twin of simple mode
}
PLACEHOLDER = re.compile(r"\{[a-zA-Z0-9_]+\}")
FORBIDDEN_WORDS = re.compile(r"\b(?:executors?|ejecutor(?:es)?|bundles?|adapters?|adaptador(?:es)?)\b", re.I)

# Real placeholder tokens that carry internal field names inside {braces}; never shown literally.
ALLOWED_PLACEHOLDER_ONLY = {"{executor}", "{bundle}", "{bundles}"}


def _load_dictionaries() -> dict[str, dict[str, dict]]:
    imports = []
    entries = []
    for idx, name in enumerate(FILES):
        for lang in ("en", "es"):
            imports.append(f"import {lang}{idx} from {json.dumps((I18N / lang / name).as_uri())};")
        entries.append(f"{json.dumps(name)}: {{ en: en{idx}, es: es{idx} }}")
    script = "\n".join(imports) + "\nconsole.log(JSON.stringify({ " + ", ".join(entries) + " }));"
    run = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True, text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=30,
    )
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _flatten_strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _flatten_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _flatten_strings(v)]
    return []


@needs_node
def test_keys_and_placeholders_match_between_english_and_spanish():
    dicts = _load_dictionaries()
    for name, langs in dicts.items():
        assert (len(langs["en"]), len(langs["es"])) == EXPECTED_COUNTS[name], name
        en_keys = {k for k in langs["en"] if not k.startswith("help.")}
        es_keys = {k for k in langs["es"] if not k.startswith("help.")}
        assert en_keys == es_keys, f"{name}: key mismatch"
        assert not any(k.startswith("help.") for k in langs["en"]), f"{name}: unexpected help key in en"
        for key in sorted(en_keys):
            en_val, es_val = langs["en"][key], langs["es"][key]
            assert isinstance(en_val, str) and isinstance(es_val, str), (name, key)
            en_ph = sorted(PLACEHOLDER.findall(en_val))
            es_ph = sorted(PLACEHOLDER.findall(es_val))
            if key == "runs.human.prompt.version":
                assert (en_ph, es_ph) == (["{version}"], ["{prompt_id}", "{version}"])
            else:
                assert en_ph == es_ph, f"{name}:{key}: placeholders differ ({en_ph} vs {es_ph})"


@needs_node
def test_no_forbidden_technical_jargon_in_visible_values():
    dicts = _load_dictionaries()
    offenders: list[str] = []
    for name, langs in dicts.items():
        for lang in ("en", "es"):
            for key, value in langs[lang].items():
                for text in _flatten_strings(value):
                    cleaned = text
                    for token in ALLOWED_PLACEHOLDER_ONLY:
                        cleaned = cleaned.replace(token, "")
                    if FORBIDDEN_WORDS.search(cleaned):
                        offenders.append(f"{lang}/{name}:{key}: {text!r}")
    assert offenders == [], "Forbidden technical words remain:\n" + "\n".join(offenders)


@needs_node
def test_audited_texts_use_plain_glossary_wording_and_keep_mock_marks():
    dicts = _load_dictionaries()
    en_ns, es_ns = dicts["new-session.js"]["en"], dicts["new-session.js"]["es"]
    en_pend, es_pend = dicts["pending.js"]["en"], dicts["pending.js"]["es"]
    en_start, es_start = dicts["start.js"]["en"], dicts["start.js"]["es"]
    en_runs, es_runs = dicts["runs.js"]["en"], dicts["runs.js"]["es"]
    en_plans, es_plans = dicts["plans.js"]["en"], dicts["plans.js"]["es"]

    # Audited rows from codex.md / agy.md corrected with GLOSARIO.md and real app behavior.
    assert en_ns["new_session.single_executor_session"] == "Chat with one app"
    assert es_ns["new_session.single_executor_session"] == "Chat con una app"
    assert "usage limit" in en_ns["new_session.single_executor_lead"].lower()
    assert "límite de uso" in es_ns["new_session.single_executor_lead"].lower()
    assert "approving" in en_ns["new_session.single_executor_lead"].lower()
    assert "aprobar" in es_ns["new_session.single_executor_lead"].lower()
    assert en_ns["new_session.waiting_for_session"] == "Linking app conversation…"
    assert es_ns["new_session.waiting_for_session"] == "Enlazando la conversación de la app…"
    assert en_ns["new_session.starter_workflow"] == "Use a guided flow"
    assert es_ns["new_session.starter_workflow"] == "Usar un flujo guiado"
    assert en_ns["new_session.starter_continue"] == "Resume previous work"
    assert es_ns["new_session.starter_continue"] == "Seguir un trabajo"
    assert en_ns["new_session.chat_context"] == "Details"
    assert es_ns["new_session.chat_context"] == "Detalles"
    assert en_ns["new_session.technical_details"] == "Advanced details"
    assert es_ns["new_session.technical_details"] == "Detalles avanzados"
    assert "Use a guided flow" in en_ns["new_session.no_runs_to_continue"]
    assert "Usar un flujo guiado" in es_ns["new_session.no_runs_to_continue"]

    # Pending, Start, Runs, Plans.
    assert "review and approve" in en_pend["pending.reason.team_proposed"].lower()
    assert "revisa y aprueba" in es_pend["pending.reason.team_proposed"].lower()
    assert "{settings}" in en_pend["pending.notify_invite"]
    assert "{settings}" in es_pend["pending.notify_invite"]
    assert en_pend["pending.notify_invite"].startswith("Get a notification")
    assert es_pend["pending.notify_invite"].startswith("Recibe un aviso")
    assert en_start["start.not_applicable"] == "Not applicable: no app that can do jobs was detected on this computer."
    assert es_start["start.not_applicable"] == "No aplica: no se detectó ninguna app que haga trabajos en este equipo."
    assert en_runs["runs.detail.bundle"] == "package “{bundle}”"
    assert es_runs["runs.detail.bundle"] == "paquete «{bundle}»"
    assert "Package runs" in en_runs["runs.notice.bundle_poll"]
    assert "paquete" in es_runs["runs.notice.bundle_poll"]
    assert "workflows del framework" not in es_runs["help.runs.section"]["hint"]
    assert en_plans["plans.advance.explanation"] == "Completed tasks move to review, and ready tasks start under your name."
    assert es_plans["plans.advance.explanation"] == "Las tareas terminadas pasan a revisión y las que están listas arrancan en tu nombre."
    assert en_plans["plans.thread.advanceExplanation"] == en_plans["plans.advance.explanation"]
    assert es_plans["plans.thread.advanceExplanation"] == es_plans["plans.advance.explanation"]
    assert en_plans["plans.edit.bundleLabel"] == "Package (optional)"
    assert es_plans["plans.edit.bundleLabel"] == "Paquete (opcional)"

    # MOCK marks and truthful context/where texts stay unchanged.
    assert en_ns["new_session.mock_note"] == "MOCK mode: synthetic results, no models."
    assert es_ns["new_session.mock_note"] == "Modo MOCK: respuestas sintéticas, sin modelos."
    assert en_ns["new_session.test_run_no_cost"] == "Test run, no cost"
    assert es_ns["new_session.test_run_no_cost"] == "Prueba sin gasto"
    assert en_ns["new_session.chat_context_idle"] == "No app is working now"
    assert es_ns["new_session.chat_context_idle"] == "Ninguna app trabaja ahora"
    assert en_ns["new_session.where"] == "Where"
    assert es_ns["new_session.where"] == "Dónde"

# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""English and Spanish run-thread messages and the owned help catalog."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

JS = STATIC_DIR / "js"
I18N = STATIC_DIR / "i18n"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def budget_wait(breaches, *, pending=True):
    """What the page says of one budget wait: ``{language: {"simple", "advanced"}}``."""
    entry = {"kind": "waiting", "reason": "budget_cut_approval", "text": "English server text", "budget_breaches": breaches,
             "decision": {"type": "budget_cut_approval", "actions": ["approve", "reject"]} if pending else None}
    code = f"""
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      const cards = await import({json.dumps((JS / "thread-cards.js").as_uri())});
      const entry = {json.dumps(entry)}, result = {{}};
      for (const lang of ["en", "es"]) {{
        ui.setLanguage(lang);
        result[lang] = {{ simple: cards.simpleEntryText(entry), advanced: cards.threadEntryText(entry) }};
      }}
      console.log(JSON.stringify(result));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True,
                               text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60, check=True)
    return json.loads(completed.stdout)


def breach(reason, **fields):
    return {"budget_id": "gui.openai", "scope": "month", "provider": "openai", "project": None, "currency": "USD", "amount": 5,
            "projected": None, "estimated": 0, "unknown_count": 0, "reason": reason, **fields}


@needs_node
def test_a_budget_wait_tells_every_reason_and_what_a_yes_covers():
    said = budget_wait([breach("over_budget", projected=6.25, estimated=1.5), breach("past_cost_unknown", unknown_count=2)])
    assert said["en"]["simple"] == (
        "The monthly budget of openai: with this call it could reach 6.25 USD (1.50 USD of it estimated for calls that did not "
        "report their use), and its amount is 5.00 USD; the cost of 2 earlier calls is not known, so it is not known how much is "
        "left. Your approval covers only this call. This job does not ask again about those same earlier calls unless there "
        "are more or you change the budget.")
    assert said["es"]["simple"] == (
        "El presupuesto mensual de openai: con esta llamada podría llegar a 6,25 USD (de eso, 1,50 USD son una estimación de "
        "llamadas que no informaron su consumo), y su importe es 5,00 USD; no se conoce el costo de 2 llamadas anteriores, así "
        "que no se sabe cuánto queda. Tu aprobación vale solo para esta llamada. Este trabajo no vuelve a preguntar por esas mismas "
        "llamadas anteriores, salvo que haya más o cambies el presupuesto.")
    for language in ("en", "es"):                                  # the id of the budget is only for the advanced mode
        assert "gui.openai" not in said[language]["simple"] and "(gui.openai)" in said[language]["advanced"]
        assert said[language]["advanced"].replace(" (gui.openai)", "") == said[language]["simple"]


@needs_node
@pytest.mark.parametrize("reason,fields,en,es", [
    ("over_budget", {"projected": 5.5}, "with this call it could reach 5.50 USD, and its amount is 5.00 USD.",
     "con esta llamada podría llegar a 5,50 USD, y su importe es 5,00 USD."),
    ("price_unknown", {}, "the cost of this call is not known, so it cannot be compared with its amount.",
     "no se conoce el costo de esta llamada, así que no se puede comparar con su importe."),
    ("currency_not_priced", {}, "the price of this call is in another currency, so it cannot be compared with its amount.",
     "el precio de esta llamada está en otra moneda, así que no se puede comparar con su importe."),
    ("past_cost_unknown", {"unknown_count": 1}, "the cost of 1 earlier call is not known, so it is not known how much is left.",
     "no se conoce el costo de 1 llamada anterior, así que no se sabe cuánto queda."),
])
def test_each_reason_of_a_budget_wait_has_its_sentence_in_both_languages(reason, fields, en, es):
    said = budget_wait([breach(reason, **fields)])
    assert said["en"]["simple"].startswith("The monthly budget of openai: " + en + " Your approval covers only this call.")
    assert said["es"]["simple"].startswith("El presupuesto mensual de openai: " + es + " Tu aprobación vale solo para esta llamada.")
    assert ("same earlier calls" in said["en"]["simple"]) is (reason == "past_cost_unknown")
    answered = budget_wait([breach(reason, **fields)], pending=False)       # once it is answered nobody can approve it
    assert "approval" not in answered["en"]["simple"] and "aprobación" not in answered["es"]["simple"]


@needs_node
def test_a_budget_is_named_by_what_it_limits():
    def named(**fields):
        said = budget_wait([breach("price_unknown", budget_id="cap", provider=None, **fields)])
        return [said[language]["simple"].split(":")[0] for language in ("en", "es")]
    assert named() == ["The monthly budget", "El presupuesto mensual"]
    assert named(project="Autumn fair") == ["The monthly budget of the project “Autumn fair”", "El presupuesto mensual del proyecto «Autumn fair»"]
    assert named(scope="project", project="Autumn fair") == ["The budget of the project “Autumn fair”", "El presupuesto del proyecto «Autumn fair»"]
    assert named(scope="run") == ["The budget of this job", "El presupuesto de este trabajo"]
    assert named(scope="new") == ["A budget", "Un presupuesto"]
    several = budget_wait([breach("price_unknown"), breach("price_unknown", budget_id="cap", provider=None, scope="run")])
    assert "The monthly budget of openai: " in several["en"]["simple"] and "The budget of this job: " in several["en"]["simple"]


@needs_node
@pytest.mark.parametrize("breaches", [
    [breach("over_budget", projected=6), breach("a_new_reason")], [breach("over_budget")], [breach("past_cost_unknown")], [], None])
def test_a_budget_wait_the_page_cannot_tell_whole_is_told_by_the_server(breaches):
    said = budget_wait(breaches)
    for language, waiting in (("en", "Waiting for your decision."), ("es", "Esperando tu decisión.")):
        assert said[language]["advanced"] == "English server text"          # never a part of the reasons as if it were all
        assert said[language]["simple"] == waiting


@needs_node
def test_usage_and_pending_say_when_a_budget_pauses_a_call_and_when_it_only_refuses_it():
    code = f"""
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      const read = (lang) => {{ ui.setLanguage(lang);
        return [ui.t("usage.budget.mode_note"), ui.t("pending.reason.run.budget_cut_approval")]; }};
      console.log(JSON.stringify({{ en: read("en"), es: read("es") }}));
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", code], capture_output=True,
                               text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60, check=True)
    said = json.loads(completed.stdout)
    assert said["en"] == [
        "Warn only shows the alert. Cut pauses a call that would go over the amount, or while its cost or the cost of earlier calls "
        "is not known, until a person approves it. Where there is no job to pause, as in a draft, the call is not made.",
        "A model call may go over the budget, or its cost or the cost of earlier calls is not known. Review it before it starts."]
    assert said["es"] == [
        "Avisar solo muestra la alerta. Cortar pausa una llamada que pasaría del importe, o mientras no se conozca su costo o el de "
        "llamadas anteriores, hasta que una persona la apruebe. Donde no hay un trabajo que pausar, como en un borrador, la llamada "
        "no se hace.",
        "Una llamada a un modelo puede pasar del presupuesto, o no se conoce su costo o el de llamadas anteriores. Revísala antes de "
        "que empiece."]


@needs_node
def test_known_thread_events_are_translated_but_arbitrary_text_is_preserved():
    source = f"""
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      const cards = await import({json.dumps((JS / "thread-cards.js").as_uri())});
      const event = (kind, fields) => cards.threadEntryText({{kind, ...fields}});
      const cases = {{
        en: {{
          started: "Started workflow-7.",
          completed: "Step draft is complete.",
          waiting: "Waiting for your review.",
          message: "Message read.",
          finals: ["The run is complete.", "The run failed.", "The run was cancelled.", "The run was rejected.", "The run was interrupted."],
          waits: [
            "Waiting for your review.", "Waiting for tool approval.", "Waiting for a manual step.",
            "Waiting for external research.", "Waiting for approval to escalate.",
            "Waiting because the model-call budget is exhausted.", "Waiting for content review."
          ]
        }},
        es: {{
          started: "Se inició workflow-7.",
          completed: "El paso «draft» terminó.",
          waiting: "Esperando tu revisión.",
          message: "Mensaje leído.",
          finals: ["La ejecución terminó.", "La ejecución falló.", "La ejecución se canceló.", "La ejecución se rechazó.", "La ejecución se interrumpió."],
          waits: [
            "Esperando tu revisión.", "Esperando aprobación de herramienta.", "Esperando un paso manual.",
            "Esperando investigación externa.", "Esperando aprobación para escalar.",
            "Esperando porque se agotó el presupuesto de llamadas al modelo.", "Esperando revisión del contenido."
          ]
        }}
      }};
      const statuses = ["completed", "failed", "cancelled", "rejected", "interrupted"];
      const reasons = ["review", "tool_approval", "execute_step", "research", "escalation_approval", "budget_exhausted", "content_review"];
      const result = {{}};
      for (const lang of ["en", "es"]) {{
        ui.setLanguage(lang);
        result[lang] = {{
          started: event("launched", {{workflow_id: "workflow-7", text: "Started workflow-7"}}),
          completed: event("step", {{step_id: "draft", text: "draft completed"}}),
          waiting: event("waiting", {{reason: "review", text: "Waiting: review"}}),
          message: event("message_consumed", {{text: "Message read"}}),
          finals: statuses.map(status => event("final", {{status, text: "Run " + status}})),
          waits: reasons.map(reason => event("waiting", {{reason, text: "Waiting: " + reason}})),
          arbitrary: event("user_message", {{text: "Waiting: review is part of the user's message"}}),
          custom: event("waiting", {{reason: "review", text: "Waiting: review (custom payload)"}}),
          unknown: event("waiting", {{reason: "new_reason", text: "Waiting: new_reason"}})
        }};
      }}
      console.log(JSON.stringify({{result, cases}}));
    """
    completed = subprocess.run(
        [NODE, "--input-type=module", "-e", source],
        capture_output=True, text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60, check=True,
    )
    data = json.loads(completed.stdout)
    for lang in ("en", "es"):
        expected = data["cases"][lang]
        actual = data["result"][lang]
        for key in ("started", "completed", "waiting", "message", "finals", "waits"):
            assert actual[key] == expected[key], (lang, key, actual[key])
        assert actual["arbitrary"] == "Waiting: review is part of the user's message"
        assert actual["custom"] == "Waiting: review (custom payload)"
        assert actual["unknown"] == "Waiting: new_reason"


@needs_node
def test_run_help_uses_spanish_dictionary_and_english_fallback_without_english_help_keys():
    source = f"""
      const ui = await import({json.dumps((JS / "i18n.js").as_uri())});
      const helpText = await import({json.dumps((JS / "help-text.js").as_uri())});
      const sourceHelp = await import({json.dumps((JS / "help-text-runs.js").as_uri())});
      const en = await import({json.dumps((I18N / "en" / "runs.js").as_uri())});
      const es = await import({json.dumps((I18N / "es" / "runs.js").as_uri())});
      const topics = Object.keys(sourceHelp.HELP);
      const spanishKeys = Object.keys(es.default).filter(key => key.startsWith("help."));
      ui.setLanguage("en");
      const english = helpText.localizedHelp("runs.section");
      ui.setLanguage("es");
      const spanish = helpText.localizedHelp("runs.section");
      console.log(JSON.stringify({{
        topics, spanishKeys, englishHelpKeys: Object.keys(en.default).filter(key => key.startsWith("help.")),
        english, spanish
      }}));
    """
    completed = subprocess.run(
        [NODE, "--input-type=module", "-e", source],
        capture_output=True, text=True, encoding="utf-8", cwd=STATIC_DIR, timeout=60, check=True,
    )
    data = json.loads(completed.stdout)
    assert data["englishHelpKeys"] == []
    assert sorted(data["spanishKeys"]) == sorted("help." + topic for topic in data["topics"])
    assert data["english"]["title"] == "Runs"
    assert data["spanish"]["title"] == "Ejecuciones"
    assert set(data["spanish"]) == {"title", "hint", "more"}

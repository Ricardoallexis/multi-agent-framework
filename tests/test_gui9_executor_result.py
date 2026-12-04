# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The executor tracking card renders summaries and report fields as text."""
from pathlib import Path

from tests.gui_text import ui_text


def test_tracking_card_uses_optional_result_and_text_interpolation():
    path = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js/new-session.js"
    source = ui_text(path)
    card = source.split('aria-label="Seguimiento del ejecutor"', 1)[1].split("</section>`,", 1)[0]
    assert "tracking.data?.latest_result && html`" in card
    assert "Respuesta del ejecutor" in card
    assert "<p>${tracking.data.latest_result.summary}</p>" in card
    assert "unsafeHTML" not in card and "innerHTML" not in card
    assert "Último intento" in source and "displayExecutorEvidence" in card
    assert "Salida de error:" in source and "latestAttempt?.notes" in card
    assert "source && session.readable && html`" in card


def test_tracking_card_shows_report_fields_with_read_only_artifacts():
    path = Path(__file__).resolve().parents[1] / "multiagent/gui/static/js/new-session.js"
    source = ui_text(path)
    card = source.split('aria-label="Seguimiento del ejecutor"', 1)[1].split("</section>`,", 1)[0]
    assert "ReportCard" in card
    assert "tracking.data.latest_result" in card
    assert 'result.task_id' in source and 'encodeURIComponent(path)' in source
    assert 'length=1048576' in source and 'artifact.encoding !== "utf-8"' in source
    for field in ("verdict", "risks", "usage", "paths"):
        assert "result?." + field in source
    assert "${viewer.content}" in source
    # Each path row has its own help ids, as other repeated controls do (scope).
    assert 'helpFor("chat.executor_launch", { scope: "report-" + index })' in source
    assert '<${Help} topic="chat.executor_launch" scope=${"report-" + index} compact=${true} />' in source
    assert "unsafeHTML" not in source and "innerHTML" not in source

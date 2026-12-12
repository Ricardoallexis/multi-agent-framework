"""GUI5-T45: composer layout, honest app chat, and accessible actions."""
from pathlib import Path

from edge_gate import needs_edge
from tests.test_gui5_t16 import run_edge


STATIC = Path(__file__).resolve().parents[1] / "multiagent" / "gui" / "static"


def test_chat_source_has_bounded_composer_and_clear_post_launch_choice():
    js = (STATIC / "js" / "new-session.js").read_text(encoding="utf-8")
    css = (STATIC / "new-session.css").read_text(encoding="utf-8")
    assert ".ns-single:not(.ns-welcome)" in css
    assert ".ns-single:not(.ns-welcome) > .ns-composer-shell" in css
    assert "resize: none" in css
    assert "ns-composer-expand" in js
    assert "scrollHeight" in js
    assert "new_session.chat_choice_locked" in js
    assert 'id="ns-executor-trigger" class="ns-auto-trigger"' in js
    assert 'onClick=${() => setChoiceInfoOpen((value) => !value)}' in js
    assert 'launched && choiceInfoOpen && html`' in js
    assert "folders: null, error: null });\n    try" not in js
    assert "innerHTML" not in js and "style=" not in js


def test_app_report_links_and_mock_copy_are_scoped():
    js = (STATIC / "js" / "new-session.js").read_text(encoding="utf-8")
    app_chat = js.split("function SingleExecutorSession(", 1)[1].split("// UX-T07: what a screen", 1)[0]
    assert 'class="ns-report-link"' in js
    assert 'onClick=${(event) => { event.preventDefault(); read(path); }}' in js
    assert 'mock=${false} summary=${whereSummary}' in js
    assert '${mock && !simple && html`<p class="muted small ns-mock-note">' in js
    assert '${mock && !simple && html`<p class="muted small ns-mock-note">' not in app_chat
    assert ".live-menu .shortcuts-list" in (STATIC / "app.css").read_text(encoding="utf-8")


def test_new_text_exists_in_both_languages():
    for language in ("en", "es"):
        source = (STATIC / "i18n" / language / "new-session.js").read_text(encoding="utf-8")
        assert '"new_session.composer_expand"' in source
        assert '"new_session.chat_choice_locked"' in source


@needs_edge
def test_composer_and_menus_fit_viewports(tmp_path):
    cases = run_edge(r"""
      for (const width of [1280, 390]) {
        await resize(width, 720);
        await load(`<div class="app" data-panel="closed"><header class="topbar">Chat</header>
          <main class="content"><div class="ns ns-single"><div class="ns-intro">Chat</div>
          <div class="ns-composer-shell"><div class="ns-folder-confirm"><p>Agents can edit this folder.</p>
            <div class="ns-folder-confirm-actions"><button class="btn warn">Let agents edit</button>
              <button class="btn secondary">Cancel</button></div></div>
            <div class="ns-picker-slot"><div class="ns-auto-popover">Apps</div></div>
          <form class="ns-composer"><textarea rows="2"></textarea><button class="ns-composer-expand">Expand</button></form></div>
          <div class="ns-where">Where</div></div></main></div>`, ".ns-composer-shell");
        cases.push(await evaluate(`(() => {
          const shell = document.querySelector('.ns-composer-shell').getBoundingClientRect();
          const box = document.querySelector('textarea');
          const pop = document.querySelector('.ns-auto-popover').getBoundingClientRect();
          const emptyHeight = box.getBoundingClientRect().height;
          box.value = Array(30).fill('line').join(String.fromCharCode(10));
          const actions = document.querySelector('.ns-folder-confirm-actions').getBoundingClientRect();
          const buttons = [...document.querySelectorAll('.ns-folder-confirm-actions button')].map(x => x.getBoundingClientRect());
          const where = document.querySelector('.ns-where').getBoundingClientRect();
          return {bottom: innerHeight - shell.bottom, whereBottom: innerHeight - where.bottom, overflow: document.documentElement.scrollWidth > innerWidth,
            emptyHeight, textarea: box.getBoundingClientRect().height, scrolls: box.scrollHeight > box.clientHeight,
            resize: getComputedStyle(box).resize, popTop: pop.top, popBottom: pop.bottom,
            buttons: buttons.map(x => x.height), aligned: Math.abs(actions.right - buttons.at(-1).right) <= 1,
            buttonsFit: buttons.every(x => x.left >= 0 && x.right <= innerWidth)};
        })()`));
      }
    """, tmp_path)
    assert len(cases) == 2
    for case in cases:
        # The box sits just above the one-line «Where» note: that note ends within 48 px of the window foot, the box within 72 px.
        assert case["whereBottom"] <= 48 and case["bottom"] <= 72
        assert not case["overflow"]
        assert case["resize"] == "none"
        assert 44 <= case["emptyHeight"] <= 68
        assert case["textarea"] <= 200 and case["scrolls"]
        assert all(height >= 44 for height in case["buttons"])
        assert case["aligned"] and case["buttonsFit"]
        assert case["popTop"] >= 0 and case["popBottom"] <= 720

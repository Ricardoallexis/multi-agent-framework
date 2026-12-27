# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T13: simple Apps groups, card summary, and human activation gate."""
from __future__ import annotations

import json
import os
import subprocess

from edge_gate import EDGE, needs_edge
from multiagent.gui import STATIC_DIR
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui9_apps_by_type import APPS, component_module, needs_node, run_node


@needs_node
def test_simple_card_summary_has_one_state_quota_default_and_one_step(tmp_path):
    module = component_module(tmp_path)
    result = run_node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      const model = await import({json.dumps((APPS / 'model.js').as_uri())});
      const i18n = await import({json.dumps((APPS / '../../js/i18n.js').resolve().as_uri())});
      i18n.setLanguage('en');
      const row = {{id: 'codex_cli', kind: 'executor', installed: true, session: 'signed_in',
        enabled: true, available: true, quota: {{windows: [{{used_percent: 62}}]}}}};
      const item = model.buildAppsView({{connections: [row]}}, null, 'simple',
        {{executors: [{{id: 'codex_cli', state: 'ready'}}]}}).executors[0];
      globalThis.__states = [false, null]; globalThis.__hook = 0;
      const tree = mod.ToolCard({{item, composerOptions: {{options: [{{id: 'codex_cli', models: ['gpt-test'], efforts: ['high']}}]}},
        token: 'test', mode: 'simple', onRowUpdated: () => {{}}, onActivationChanged: () => {{}}}});
      const nodes = [];
      const walk = (v) => {{ if (Array.isArray(v)) return v.forEach(walk);
        if (!v || typeof v !== 'object') return; nodes.push(v); walk(v.props?.children); }};
      walk(tree);
      console.log(JSON.stringify({{
        state: item.simpleState, quota: item.simpleQuota, defaultText: model.defaultModelEffort(item, {{options: [{{id: 'codex_cli', models: ['gpt-test'], efforts: ['high']}}]}}),
        step: item.simpleStep, missingQuota: model.simpleQuota(null),
        spanishQuota: (i18n.setLanguage('es'), model.simpleQuota({{windows: [{{used_percent: 64.5}}]}})),
        details: nodes.filter(n => n.type === 'details').length,
        buttons: nodes.filter(n => n.type === 'button').length,
      }}));
    """)
    assert result["state"] == "Activation needed"
    assert result["quota"] == "62 % used (38 % left)"
    assert result["step"] == "activate"
    assert result["missingQuota"] == ""
    assert result["spanishQuota"] == "64,5 % usado (queda 35,5 %)"
    assert result["defaultText"] == "Default model and effort: gpt-test"
    assert result["details"] >= 1


@needs_node
def test_simple_view_has_groups_without_tabs_and_stop_all_at_foot(tmp_path):
    module = component_module(tmp_path)
    result = run_node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      globalThis.__mode = 'simple';
      globalThis.__states = [{{connections: [{{id: 'codex_cli', kind: 'executor', measured: true,
        installed: true, enabled: true, available: true}}, {{id: 'ollama', kind: 'model', enabled: true,
        available: true}}]}}, {{}}, false, null, null, false,
        {{executors: [{{id: 'codex_cli', state: 'active'}}]}}, null, null, 'apps', null];
      globalThis.__hook = 0;
      const nodes = [];
      const walk = (v) => {{ if (Array.isArray(v)) return v.forEach(walk);
        if (!v || typeof v !== 'object') return; nodes.push(v); walk(v.props?.children); }};
      walk(mod.AppsView({{token: 'test'}}));
      console.log(JSON.stringify({{
        tabs: nodes.filter(n => n.type?.name === 'Tabs').length,
        other: nodes.filter(n => n.type === 'details' && n.props.class === 'apps-other-services').length,
        stopLast: nodes.findLastIndex(n => n.type?.name === 'StopAll') >
          nodes.findLastIndex(n => n.type?.name === 'ToolCard'),
        concurrency: nodes.some(n => n.type === 'a' && n.props.href === '#concurrency'),
      }}));
    """)
    assert result == {"tabs": 0, "other": 1, "stopLast": True, "concurrency": False}


WALK = """
      const nodes = [];
      const walk = (v) => { if (Array.isArray(v)) return v.forEach(walk);
        if (!v || typeof v !== 'object') return; nodes.push(v); walk(v.props?.children); };
"""


@needs_node
def test_activate_click_opens_the_confirmation_and_only_the_second_click_activates(tmp_path):
    module = component_module(tmp_path)
    result = run_node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      {WALK}
      const item = {{id: 'codex_cli', activation: {{state: 'ready', actions: ['activate'], detail: ''}}}};
      globalThis.__states = ['idle', null, null, null]; globalThis.__hook = 0;
      walk(mod.ActivationPanel({{item, token: 't', onChanged: () => {{}}, simple: true}}));
      const first = nodes.find((n) => n.type === 'button');
      await first.props.onClick();
      const afterFirst = {{requested: globalThis.__requested || 0, activated: globalThis.__activated || 0}};
      nodes.length = 0;
      globalThis.__states = ['note', {{title: 'Confirm', lines: ['Line'], confirmLabel: 'Go'}}, {{approval_id: 'a'}}, null];
      globalThis.__hook = 0; globalThis.__activationOutcome = {{ok: true}};
      walk(mod.ActivationPanel({{item, token: 't', onChanged: () => {{}}, simple: true}}));
      const confirm = nodes.find((n) => n.type === 'button' && n.props['data-help-exempt'] === 'confirm');
      const label = confirm.props.children;
      await confirm.props.onClick();
      console.log(JSON.stringify({{afterFirst, activated: globalThis.__activated || 0, label}}));
    """)
    assert result["afterFirst"] == {"requested": 1, "activated": 0}
    assert result["activated"] == 1


@needs_node
def test_sign_in_and_probe_states_show_their_step_on_the_closed_card(tmp_path):
    module = component_module(tmp_path)
    result = run_node(f"""
      const mod = await import({json.dumps(module.as_uri())});
      const model = await import({json.dumps((APPS / 'model.js').as_uri())});
      const i18n = await import({json.dumps((APPS / '../../js/i18n.js').resolve().as_uri())});
      i18n.setLanguage('en');
      {WALK}
      const cases = {{
        signin: [{{id: 'codex_cli', kind: 'executor', installed: true, session: 'signed_out', available: false}}, {{executors: [{{id: 'codex_cli', state: 'no_session'}}]}}],
        probe: [{{id: 'codex_acp', kind: 'executor', installed: true, available: false, missing_step: 'probe'}}, {{executors: [{{id: 'codex_acp', state: 'ready', probe_required: true}}]}}],
        nokey: [{{id: 'openai', kind: 'model', available: false}}, null],
        stopped: [{{id: 'ollama', kind: 'model', enabled: true, available: false}}, null],
      }};
      const out = {{}};
      for (const [name, [row, activation]] of Object.entries(cases)) {{
        const view = model.buildAppsView({{connections: [row]}}, null, 'simple', activation);
        const item = (view.executors[0] || view.models[0]);
        globalThis.__states = [false, null]; globalThis.__hook = 0; nodes.length = 0;
        walk(mod.ToolCard({{item, composerOptions: null, token: 't', mode: 'simple', onRowUpdated: () => {{}}, onActivationChanged: () => {{}}}}));
        const summary = nodes.find((n) => n.props?.class === 'apps-simple-summary');
        const buttons = []; const w = (v) => {{ if (Array.isArray(v)) return v.forEach(w); if (!v || typeof v !== 'object') return;
          if (v.type === 'button') buttons.push(v); w(v.props?.children); }};
        w(summary);
        out[name] = {{state: item.simpleState, step: item.simpleStep,
          secondary: buttons.every((b) => String(b.props.class).includes('secondary')), buttons: buttons.length,
          probeButton: nodes.filter((n) => n.type?.name === 'AcpProbeButton').length,
          panelProbeOutside: nodes.filter((n) => n.type?.name === 'AcpPanel').map((n) => n.props.probeOutside)}};
      }}
      console.log(JSON.stringify(out));
    """)
    assert result["signin"] == {"state": "Sign in needed", "step": "signin", "secondary": True, "buttons": 1,
                                "probeButton": 0, "panelProbeOutside": []}
    assert result["probe"] == {"state": "Test first", "step": "probe", "secondary": True, "buttons": 0,
                               "probeButton": 1, "panelProbeOutside": [True]}
    # A model has no session: a missing key or a stopped local service says "Not available" and opens Details.
    for name in ("nokey", "stopped"):
        assert result[name] == {"state": "Not available", "step": "check", "secondary": True, "buttons": 1,
                                "probeButton": 0, "panelProbeOutside": []}, name


@needs_node
@needs_edge
def test_simple_cards_and_stop_all_fit_at_390_px(tmp_path):
    styles = tmp_path / "apps.css"
    styles.write_text((STATIC_DIR / "app.css").read_text(encoding="utf-8") + "\n" +
                      (APPS / "style.css").read_text(encoding="utf-8"), encoding="utf-8")
    markup = """<main class='content'><section id='apps' class='apps-view'>
      <section class='apps-section'><h4>Apps on your PC</h4><ul class='apps-grid'>
      <li class='apps-card'><div class='apps-simple-summary'><strong class='apps-card-name'>An app with a long name</strong>
      <span class='apps-simple-state'>Activation needed</span><span class='apps-simple-quota'>62 % used (38 % left)</span>
      <button class='btn'>Activate</button></div><details class='apps-card-details'><summary class='apps-card-summary'>Details</summary></details></li>
      </ul></section><details class='apps-other-services'><summary>Other services</summary></details>
      <div class='apps-stop-all'><button class='btn secondary'>Turn all off</button></div>
      </section></main>"""
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, '#apps');
      cases.push(await evaluate(`(() => {{
        const scope = document.querySelector('#apps');
        const controls = [...scope.querySelectorAll('button, summary')].filter(el => el.getClientRects().length);
        return {{ overflow: document.documentElement.scrollWidth - innerWidth,
          target: Math.min(...controls.map(el => Math.min(el.getBoundingClientRect().width, el.getBoundingClientRect().height))),
          primary: [...scope.querySelectorAll('.btn:not(.secondary)')].filter(el => el.getClientRects().length).length }};
      }})()`));
    """
    result = subprocess.run(["node", "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END,
                             str(styles), str(APPS / "style.css"), str(EDGE), str(tmp_path / "edge-profile")],
                            capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    measured = json.loads(result.stdout)[0]
    assert measured["overflow"] == 0 and measured["target"] >= 44 and measured["primary"] == 1

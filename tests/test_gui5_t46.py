# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T46: fast app cards, honest activation states and concise limits."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from edge_gate import EDGE, needs_edge
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from test_gui5_t35 import _activate, make_env
from tests.test_gui9_launch import DOM_PRELUDE

NODE = shutil.which("node")
APPS = STATIC_DIR / "extensions" / "apps"
JS = STATIC_DIR / "js"


def node(script: str, module, language="en-US"):
    prelude = (
        f"Object.defineProperty(globalThis, 'navigator', {{value: {{language: {json.dumps(language)}}}, configurable: true}});\n"
        f"const m = await import({json.dumps(module.as_uri())});\n"
    )
    result = subprocess.run([NODE, "--input-type=module", "-e", prelude + script],
                            capture_output=True, text=True, encoding="utf-8", timeout=60,
                            env={**os.environ, "TZ": "UTC"})
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_recent_rows_are_not_rechecked_but_force_refresh_checks_every_row():
    out = node("""
      const opened = '2026-12-11T12:00:00Z';
      const payload = {connections: [
        {id:'codex_cli', measured:true, checked_at:'2026-12-11T11:59:30Z'},
        {id:'claude_cli', measured:true, checked_at:'2026-12-11T11:58:00Z'},
        {id:'copilot_cli', measured:false},
      ]};
      console.log(JSON.stringify({normal:m.rowsToCheck(payload,opened), forced:m.rowsToCheck(payload,opened,true)}));
    """, APPS / "model.js")
    assert out == {"normal": ["claude_cli", "copilot_cli"],
                   "forced": ["codex_cli", "claude_cli", "copilot_cli"]}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_pending_activations_show_checking_without_activate_then_real_state():
    out = node("""
      const payload={connections:[{id:'codex_cli',kind:'executor',measured:true,installed:true,
        available:false,missing_step:'enable',checked_at:'2026-12-11T12:00:00Z'}]};
      const pending=m.buildAppsView(payload,null,'advanced',null,false).executors[0];
      const active=m.buildAppsView(payload,null,'advanced',
        {executors:[{id:'codex_cli',state:'active'}]},true).executors[0];
      console.log(JSON.stringify({pending:{chip:pending.chip.status,activation:pending.activation,
        action:pending.action},active:{chip:active.chip.status,state:active.activation?.state}}));
    """, APPS / "model.js")
    assert out["pending"]["chip"] == "checking"
    assert out["pending"]["activation"] is None
    assert out["pending"]["action"] is None
    assert out["active"] == {"chip": "active", "state": "active"}


def test_activation_status_reuses_recent_connection_detection(tmp_path):
    world = make_env(tmp_path)
    try:
        world.services.connections._discovery_consent = True
        world.services.connections.list()
        before = len(world.detector.batches)
        world.services.executor_activations.status()
        assert len(world.detector.batches) == before
    finally:
        world.services.runs.close()


def test_active_activation_status_reuses_recent_raw_detection(tmp_path):
    world = make_env(tmp_path)
    try:
        _activate(world, "codex_cli")
        world.services.connections.list()
        before = len(world.detector.kwargs)
        rows = {row["id"]: row for row in world.services.executor_activations.status()}
        assert rows["codex_cli"]["state"] == "active"
        assert len(world.detector.kwargs) == before
    finally:
        world.services.runs.close()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("language,label", [("en-US", "Codex, Five hours: 3 % used, resets at 03:01"),
                                            ("es-MX", "Codex, Cinco horas: 3 % usado, se reinicia a las 03:01")])
def test_limit_bars_ordered_and_named(language, label):
    out = node("""
      const rows=m.appLimitRows({connections:[
        {id:'codex_cli',quota:{windows:[{window:'weekly',used_percent:81},{window:'five_hour',used_percent:3,resets_at:'2026-12-11T03:01:00Z'}]}},
        {id:'copilot_cli',quota:{windows:[{window:'monthly',used_percent:40}]}},
        {id:'antigravity_cli',quota:{windows:[{window:'weekly',group:'Gemini',used_percent:22},{window:'five_hour',group:'Gemini',used_percent:100},{window:'five_hour',group:'Other',used_percent:null},{window:'weekly',group:'Other',used_percent:7}]}},
        {id:'claude_cli',reason:'quota_paused',quota:{windows:[{window:'weekly',used_percent:12}]}},
        {id:'claude_cli',limit:{code:'limit_reached'},quota:{windows:[{window:'five_hour',used_percent:20}]}},
      ]});
      console.log(JSON.stringify(rows.map(r=>({id:r.id,bars:r.bars.map(b=>({window:b.window,group:b.group,full:b.limitReached,label:m.barAria(r,b)})),limit:r.limitReached}))));
    """, JS / "limits-chip-model.js", language)
    assert [b["window"] for b in out[0]["bars"]] == ["five_hour", "weekly"]
    assert [b["window"] for b in out[1]["bars"]] == ["monthly"]
    assert [(b["group"], b["window"]) for b in out[2]["bars"]] == [("Gemini", "five_hour"), ("Gemini", "weekly"), ("Other", "weekly")]
    assert out[0]["bars"][0]["label"] == label
    assert "Gemini" in out[2]["bars"][0]["label"]
    assert [b["full"] for b in out[2]["bars"]] == [True, False, False]      # UX-T35: only the window that is used up
    assert out[0]["limit"] is False and out[2]["limit"] is True
    assert out[3]["bars"][0]["full"] is True and out[4]["bars"][0]["full"] is True


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("language,limit_text,used", [("en", "Limit reached", "used"), ("es", "Límite alcanzado", "usado")])
def test_popover_shows_bars_with_their_percent_and_limit_only_when_full(language, limit_text, used):
    script = DOM_PRELUDE + f"""
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const {{ LimitsChip }} = await import({json.dumps((JS / 'limits-chip.js').as_uri())});
      const {{ render, html }} = await import({json.dumps((STATIC_DIR / 'vendor' / 'htm-preact-standalone.module.js').as_uri())});
      setLanguage({json.dumps(language)});
      globalThis.fetch=async()=>({{ok:true,status:200,json:async()=>({{connections:[
        {{id:'codex_cli',quota:{{windows:[{{window:'weekly',used_percent:81}},{{window:'five_hour',used_percent:3,resets_at:'2026-12-11T03:01:00Z'}}]}}}},
        {{id:'copilot_cli',quota:{{windows:[{{window:'monthly',used_percent:100}}]}}}},
      ]}})}});
      const root=document.createElement('div'); render(html`<${{LimitsChip}} />`,root);
      await waitUntil(()=>allElements(root).some(n=>hasClass(n,'limit-ring')),5000,'chip');
      allElements(root).find(n=>hasClass(n,'limit-chip')).emit('click');
      await waitUntil(()=>!allElements(root).find(n=>hasClass(n,'limits-popover')).hidden,5000,'popover');
      const pop=allElements(root).find(n=>hasClass(n,'limits-popover'));
      const rows=allElements(pop).filter(n=>hasClass(n,'quota-row'));
      console.log(JSON.stringify(rows.map(r=>({{text:r.textContent.trim(),bars:allElements(r).filter(n=>n.localName==='progress').map(b=>({{label:b.getAttribute('aria-label'),title:b.getAttribute('title'),class:b.getAttribute('class')}}))}}))));
      render(null,root);
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    rows = json.loads(done.stdout)
    assert len(rows[0]["bars"]) == 2 and len(rows[1]["bars"]) == 1
    assert f"3 % {used}" in rows[0]["text"] and f"81 % {used}" in rows[0]["text"]     # USO-T19: each bar shows its figure
    assert "%" not in rows[1]["text"]                                                 # a used-up one says its limit instead
    assert limit_text not in rows[0]["text"] and limit_text in rows[1]["text"]
    assert all(b["label"] == b["title"] for row in rows for b in row["bars"])
    assert "full" not in rows[0]["bars"][1]["class"] and "full" in rows[1]["bars"][0]["class"]
    names = ["5 hours", "Week"] if language == "en" else ["5 horas", "Semana"]
    assert all(name in rows[0]["text"] for name in names)       # UX-T35: each bar says which limit it is


@needs_edge
def test_popover_bars_fit_390_px(tmp_path):
    markup = '<div class="limits"><section class="limits-popover popover-surface">' \
             '<div class="quota-row"><div class="quota-title">Codex</div>' \
             '<div class="quota-window"><span class="quota-window-name">5 horas</span><progress class="limit-bar" max="100" value="3"></progress><span class="quota-window-used">3 % usado</span></div>' \
             '<div class="quota-window"><span class="quota-window-name">Semana</span><progress class="limit-bar" max="100" value="81"></progress><span class="quota-window-used">81 % usado</span></div></div></section></div>'
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, '.quota-row');
      cases.push(await evaluate(`(() => {{
        const pop = document.querySelector('.limits-popover').getBoundingClientRect();
        const row = document.querySelector('.quota-row').getBoundingClientRect();
        const bars = [...document.querySelectorAll('.quota-row progress')].map(el => el.getBoundingClientRect());
        return {{ overflow: document.documentElement.scrollWidth - innerWidth,
          popWidth: pop.width, rowWidth: row.width,
          bars: bars.map(bar => ({{ width: bar.width, left: bar.left, right: bar.right }})),
          left: row.left, right: row.right }};
      }})()`));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END,
                           str(STATIC_DIR / "app.css"), str(STATIC_DIR / "panels.css"),
                           str(EDGE), str(tmp_path / "edge-profile")], capture_output=True,
                          text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)[0]
    assert result["overflow"] <= 0
    assert result["popWidth"] <= 390
    # USO-T19: each bar is under its name and its figure, as wide as the panel lets it.
    assert all(bar["right"] == result["right"] and bar["left"] == result["left"] and bar["width"] == result["rowWidth"]
               for bar in result["bars"])


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_page_paints_cards_while_the_first_check_is_still_pending():
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({json.dumps((JS / 'gui-mode.js').as_uri())});
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const {{ AppsView }} = await import({json.dumps((APPS / 'index.js').as_uri())});
      const {{ render, html }} = await import({json.dumps((STATIC_DIR / 'vendor' / 'htm-preact-standalone.module.js').as_uri())});
      setCurrentMode('advanced');
      setLanguage('en');
      let releaseCheck; const calls = [];
      globalThis.fetch = async (path, options = {{}}) => {{
        calls.push([String(path), options.method || 'GET']);
        if (String(path).includes('/connections/codex_cli/check'))
          return new Promise((resolve) => {{ releaseCheck = () => resolve({{ok:true,status:200,json:async()=>({{id:'codex_cli',installed:true,available:true}})}}); }});
        const payload = String(path).includes('/connections?cached=1')
          ? {{connections:[{{id:'codex_cli',kind:'executor',measured:false}}]}}
          : String(path).includes('/executors/activations')
            ? {{executors:[{{id:'codex_cli',state:'active'}}]}} : {{}};
        return {{ok:true,status:200,json:async()=>payload}};
      }};
      const root = document.createElement('div');
      render(html`<${{AppsView}} token="fake" />`,root);
      await waitUntil(() => Boolean(releaseCheck), 5000, 'row check');
      await waitUntil(() => allElements(root).some((node) => hasClass(node,'apps-card')),5000,'app card');
      const card = allElements(root).find((node) => hasClass(node,'apps-card'));
      const before = {{card:card.textContent.includes('Codex'),checking:/Checking|Comprobando/.test(card.textContent),
        activate:allElements(card).some((node)=>node.localName==='button' && /Activate|Activar/.test(node.textContent)),
        activationCalls:calls.filter((call)=>call[0].includes('/executors/activations')).length}};
      releaseCheck();
      await waitUntil(() => calls.some((call)=>call[0].includes('/executors/activations')),5000,'activation request');
      console.log(JSON.stringify(before));
      render(null,root);
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"card": True, "checking": True, "activate": False, "activationCalls": 1}


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_two_page_openings_reuse_recent_check_and_refresh_forces_post():
    script = DOM_PRELUDE + f"""
      const {{ setCurrentMode }} = await import({json.dumps((JS / 'gui-mode.js').as_uri())});
      const {{ setLanguage }} = await import({json.dumps((JS / 'i18n.js').as_uri())});
      const {{ AppsView }} = await import({json.dumps((APPS / 'index.js').as_uri())});
      const {{ render, html }} = await import({json.dumps((STATIC_DIR / 'vendor' / 'htm-preact-standalone.module.js').as_uri())});
      setCurrentMode('advanced');
      setLanguage('en');
      const row={{id:'codex_cli',kind:'executor',measured:true,installed:true,available:true,checked_at:new Date().toISOString()}};
      let checks=0, activations=0;
      globalThis.fetch=async(path,options={{}})=>{{
        if(String(path).includes('/connections/codex_cli/check')) checks++;
        if(String(path).includes('/executors/activations')) activations++;
        const payload=String(path).includes('/connections?cached=1') ? {{connections:[row]}}
          : String(path).includes('/executors/activations') ? {{executors:[{{id:'codex_cli',state:'active'}}]}} : row;
        return {{ok:true,status:200,json:async()=>payload}};
      }};
      const root=document.createElement('div');
      for(let i=0;i<2;i++){{
        render(html`<${{AppsView}} token="fake" />`,root);
        await waitUntil(()=>activations===i+1,5000,'activation read');
        render(null,root);
      }}
      const before=checks;
      render(html`<${{AppsView}} token="fake" />`,root);
      await waitUntil(()=>activations===3,5000,'third activation read');
      const refresh=allElements(root).find((node)=>node.localName==='button' && node.textContent.trim()==='Refresh');
      await waitUntil(()=>refresh && !refresh.disabled,5000,'the end of the load');
      refresh.emit('click');
      await waitUntil(()=>checks>before,5000,'forced check');
      console.log(JSON.stringify({{before,after:checks}}));
      render(null,root);
    """
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"before": 0, "after": 1}

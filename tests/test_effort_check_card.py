# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""The Apps effort check stays behind a person's card action."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

APPS = STATIC_DIR / "extensions" / "apps"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_only_active_supported_apps_with_unverified_levels_offer_the_check():
    source = (APPS / "model.js").read_text(encoding="utf-8")
    function = re.search(r"export function effortCheckModels\(.*?\n\}", source, re.S)
    assert function
    script = f"""
      {function.group().replace('export function', 'function', 1)}
      const options = {{options: [
        {{id: 'codex_cli', models: ['example-small', 'example-big'],
          effort_states: {{low: 'checked', high: 'unverified'}}}},
        {{id: 'copilot_cli', models: ['example-small'], effort_states: {{high: 'unverified'}}}},
        {{id: 'claude_cli', models: ['example-small'], effort_states: {{high: 'unverified'}}}},
        {{id: 'antigravity_cli', models: ['example-small'], effort_states: {{high: 'unverified'}}}},
      ]}};
      const item = (id, state) => ({{id, kind: 'executor', activation: {{state}}}});
      console.log(JSON.stringify({{
        codex: effortCheckModels(item('codex_cli', 'active'), options),
        copilot: effortCheckModels(item('copilot_cli', 'active'), options),
        claude: effortCheckModels(item('claude_cli', 'active'), options),
        agy: effortCheckModels(item('antigravity_cli', 'active'), options),
        paused: effortCheckModels(item('codex_cli', 'paused'), options),
      }}));
    """
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True,
                          text=True, encoding="utf-8", cwd=STATIC_DIR.anchor, timeout=30,
                          env={**os.environ, "NODE_OPTIONS": ""})
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "codex": ["example-small", "example-big"], "copilot": ["example-small"],
        "claude": [], "agy": [], "paused": [],
    }


def test_card_wires_plan_approval_run_and_stop_without_automatic_run():
    source = (APPS / "index.js").read_text(encoding="utf-8")
    assert "function EffortCheckPanel(" in source
    assert 'helpFor("apps.effort_check"' in source
    assert 'helpFor("apps.effort_check_model"' in source
    assert 'helpFor("apps.effort_check_run"' in source
    assert 'helpFor("apps.effort_check_stop"' in source
    assert '"/approval"' in source and '"/run"' in source and '"/stop"' in source
    assert '"/challenge"' in source and '"/decision"' in source
    assert "plan &&" in source  # no run button until a plan exists
    assert "quota.windows" not in source  # the pure model formats the plan's snapshot

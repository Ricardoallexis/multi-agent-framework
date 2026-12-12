# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T43: saving provider keys from the GUI without exposing their values."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.testclient import TestClient

from multiagent.config import Settings
from multiagent.gui import STATIC_DIR
from multiagent.gui.connections_api import add_connection_routes
from multiagent.gui.security import require_token
from multiagent.services.errors import ServiceError
from multiagent.services import provider_credentials
from edge_gate import EDGE, needs_edge
from tests.test_gui5_t16 import EDGE_BOOT, EDGE_END
from tests.test_gui9_launch import DOM_PRELUDE


SECRET = "synthetic-provider-key-43"


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "settings-root"
    root.mkdir()
    monkeypatch.setattr(provider_credentials, "LOCAL_ROOT", root)
    return root / ".env"


def test_gemini_replaces_only_one_line_and_new_settings_reads_it(env):
    before = b"# keep this comment\r\nOTHER=yes\r\nGEMINI_API_KEY=old\r\nOPENAI_API_KEY=other\r\n"
    env.write_bytes(before)
    live = Settings(_env_file=env)
    result = provider_credentials.save_key("gemini", SECRET)
    after = env.read_bytes()
    assert result == {"saved": True, "restart_required": True, "provider": "gemini"}
    assert after == before.replace(b"GEMINI_API_KEY=old", b'GEMINI_API_KEY="' + SECRET.encode() + b'"')
    assert Settings(_env_file=env).gemini_api_key == SECRET
    assert live.gemini_api_key != SECRET
    assert SECRET not in repr(result) and SECRET not in str(result)


def test_openai_enable_is_explicit_and_simultaneous_saves_preserve_both(env):
    env.write_text("# stay\nOPENAI_ENABLED=false\nOTHER=ok\n", encoding="utf-8")
    provider_credentials.save_key("openai", SECRET)
    assert "OPENAI_ENABLED=false" in env.read_text(encoding="utf-8")
    provider_credentials.save_key("openai", SECRET, enable_openai=True)
    assert Settings(_env_file=env).openai_enabled is True
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda pair: provider_credentials.save_key(*pair),
                      [("gemini", "synthetic-gemini"), ("openai", SECRET)]))
    contents = env.read_text(encoding="utf-8")
    assert "# stay" in contents and "OTHER=ok" in contents
    assert Settings(_env_file=env).gemini_api_key == "synthetic-gemini"
    assert Settings(_env_file=env).openai_api_key == SECRET


def test_invalid_input_and_unsafe_files_are_unchanged(env, tmp_path, caplog):
    env.write_bytes(b"GEMINI_API_KEY=one\nGEMINI_API_KEY=two\n")
    for provider, value in [("other", SECRET), ("gemini", ""), ("gemini", "x\ny"),
                            ("gemini", "x\x00y"), ("gemini", "x\u2028y"),
                            ("gemini", "x" * 4097), ("gemini", SECRET)]:
        original = env.read_bytes()
        with pytest.raises(ServiceError) as caught:
            provider_credentials.save_key(provider, value)
        assert env.read_bytes() == original
        assert SECRET not in str(caught.value) + repr(caught.value) + str(caught.value.to_payload())
    target = tmp_path / "target"
    target.write_text("GEMINI_API_KEY=old\n", encoding="utf-8")
    env.unlink()
    try:
        env.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable")
    with pytest.raises(ServiceError):
        provider_credentials.save_key("gemini", SECRET)
    assert target.read_text(encoding="utf-8") == "GEMINI_API_KEY=old\n"
    assert SECRET not in caplog.text


def test_value_that_dotenv_would_expand_is_rejected_unchanged(env):
    env.write_bytes(b"OTHER=keep\n")
    with pytest.raises(ServiceError):
        provider_credentials.save_key("gemini", "a${HOME}b")
    assert env.read_bytes() == b"OTHER=keep\n"


def test_readonly_environment_file_is_unchanged(env):
    env.write_bytes(b"GEMINI_API_KEY=old\nOTHER=keep\n")
    env.chmod(0o444)
    original = env.read_bytes()
    with pytest.raises(ServiceError):
        provider_credentials.save_key("gemini", SECRET)
    assert env.read_bytes() == original


def test_gui_route_requires_token_rejects_extra_fields_and_never_echoes_key(env, tmp_path, caplog):
    env.write_text("# unchanged\n", encoding="utf-8")
    app = FastAPI()
    app.state.gui_token_file = tmp_path / "token"
    app.state.gui_token_file.write_text("synthetic-token-with-enough-length", encoding="utf-8")
    router = APIRouter(prefix="/gui/api", dependencies=[Depends(require_token)])
    add_connection_routes(router, SimpleNamespace(connections=SimpleNamespace(probe=lambda *_: pytest.fail("probe called"))))
    app.include_router(router)
    path = "/gui/api/connections/gemini/key"
    auth = {"Authorization": "Bearer synthetic-token-with-enough-length"}
    with TestClient(app) as client:
        denied = client.put(path, json={"key": SECRET})
        assert denied.status_code == 401 and denied.headers["cache-control"] == "no-store"
        assert env.read_text(encoding="utf-8") == "# unchanged\n"
        for bad_path, body in [(path, {"key": SECRET, "extra": True}),
                               ("/gui/api/connections/other/key", {"key": SECRET}),
                               (path, {"key": ""})]:
            answer = client.put(bad_path, json=body, headers=auth)
            assert answer.status_code in (404, 422)
            assert SECRET not in answer.text and answer.headers["cache-control"] == "no-store"
        answer = client.put(path, json={"key": SECRET}, headers=auth)
        assert answer.status_code == 200
        assert answer.json() == {"saved": True, "restart_required": True, "provider": "gemini"}
        assert answer.headers["cache-control"] == "no-store"
        assert SECRET not in answer.text + caplog.text
    assert SECRET in env.read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is unavailable")
def test_simple_and_advanced_show_key_form_while_file_steps_stay_advanced():
    model = (STATIC_DIR / "extensions/apps/model.js").as_uri()
    script = f"""
      const m = await import({json.dumps(model)});
      const row = (id, missing_step) => ({{ id, available: false, missing_step }});
      console.log(JSON.stringify({{
        geminiSimple: m.missingAction(row('gemini', 'key'), 'model', null, 'simple')?.kind,
        openaiSimple: m.missingAction(row('openai', 'key'), 'model', null, 'simple')?.kind,
        geminiAdvanced: m.missingAction(row('gemini', 'key'), 'model', null, 'advanced')?.kind,
        enableModel: m.missingAction(row('openai', 'enable'), 'model', null, 'simple')?.kind,
        acpInstall: m.missingAction(row('codex_acp', 'install'), 'executor', null, 'simple')?.kind
      }}));
    """
    output = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert output.returncode == 0, output.stderr
    kinds = json.loads(output.stdout.strip().splitlines()[-1])
    assert kinds == {"geminiSimple": "key", "openaiSimple": "key", "geminiAdvanced": "key",
                     "enableModel": "advanced_only", "acpInstall": "advanced_only"}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is unavailable")
def test_simple_provider_text_has_no_internal_names_in_english_or_spanish():
    model = (STATIC_DIR / "extensions/apps/model.js").as_uri()
    translations = (STATIC_DIR / "extensions/apps/i18n.js").as_uri()
    help_text = (STATIC_DIR / "extensions/apps/help.js").as_uri()
    script = f"""
      const m = await import({json.dumps(model)});
      const {{ default: dictionaries }} = await import({json.dumps(translations)});
      const {{ HELP }} = await import({json.dumps(help_text)});
      const rows = ['gemini', 'openai'].flatMap((id) => [
        {{ id, kind: 'model', available: false, missing_step: 'key', key_configured: false }},
        {{ id, kind: 'model', available: false, reason: 'key_invalid', key_configured: true }}
      ]);
      const simple = rows.map((row) => m.buildAppsView({{ connections: [row] }}, null, 'simple').models[0]);
      const advanced = rows.map((row) => m.buildAppsView({{ connections: [row] }}, null, 'advanced').models[0]);
      console.log(JSON.stringify({{ simple, advanced, dictionaries, HELP }}));
    """
    for language in ("en", "es"):
        output = subprocess.run([shutil.which("node"), "--import",
                                 f"data:text/javascript,Object.defineProperty(globalThis,'navigator',{{value:{{language:'{language}'}}}})",
                                 "--input-type=module", "-e", script], capture_output=True, text=True,
                                encoding="utf-8", timeout=60, cwd=STATIC_DIR)
        assert output.returncode == 0, output.stderr
        result = json.loads(output.stdout.strip().splitlines()[-1])
        dictionary = result["dictionaries"][language]
        visible = [result["simple"], dictionary["ext.apps.key_form.storage"]]
        visible.extend((result["HELP"][f"apps.{topic}"] if language == "en"
                        else dictionary[f"help.apps.{topic}"]) for topic in
                       ("models", "provider_key", "enable_openai", "save_provider_key", "tls_fix"))
        text = json.dumps(visible, ensure_ascii=False)
        for internal in ("GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_ENABLED", ".local/.env", ".env", ".pem"):
            assert internal not in text, (language, internal)
        assert "GEMINI_API_KEY" in json.dumps(result["advanced"])


@pytest.mark.skipif(shutil.which("node") is None, reason="node is unavailable")
def test_password_field_saves_only_on_submit_and_clears_on_save_or_close():
    index = (STATIC_DIR / "extensions/apps/index.js").as_uri()
    preact = (STATIC_DIR / "vendor/htm-preact-standalone.module.js").as_uri()
    script = DOM_PRELUDE + f"""
      const {{ render, html }} = await import({json.dumps(preact)});
      const {{ ProviderKeyForm }} = await import({json.dumps(index)});
      const calls = [];
      globalThis.fetch = async (path, options) => {{
        calls.push({{ path, method: options.method, body: JSON.parse(options.body) }});
        return {{ ok: true, status: 200, json: async () => ({{ saved: true, restart_required: true, provider: 'openai' }}) }};
      }};
      const root = document.createElement('div');
      const paint = (open) => render(html`<${{ProviderKeyForm}} item=${{{{id: 'openai'}}}} token="fake" open=${{open}} />`, root);
      const field = () => allElements(root).find((node) => node.localName === 'input' && node.type === 'password');
      const checkbox = () => allElements(root).find((node) => node.localName === 'button' && node.getAttribute?.('role') === 'checkbox');
      const form = () => allElements(root).find((node) => node.localName === 'form');
      paint(true);
      await waitUntil(() => !!field());
      field().value = 'synthetic-ui-key'; field().emit('input');
      checkbox().emit('click');
      await new Promise((resolve) => setTimeout(resolve, 10));
      const before = calls.length;
      form().emit('submit');
      await waitUntil(() => calls.length === 1 && field().value === '', 5000, 'saved key cleared');
      await waitUntil(() => allElements(root).some((node) => node.getAttribute?.('role') === 'status'), 5000, 'restart notice');
      const saved = allElements(root).some((node) => node.getAttribute?.('role') === 'status'
        && /restart|reinicia/i.test(node.textContent));
      field().value = 'unsaved-key'; field().emit('input');
      await new Promise((resolve) => setTimeout(resolve, 10));
      paint(false);
      await waitUntil(() => field().value === '', 5000, 'closed key cleared');
      console.log(JSON.stringify({{ before, calls, saved, afterClose: field().value }}));
      render(null, root);
    """
    output = subprocess.run([shutil.which("node"), "--input-type=module", "-e", script],
                            capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=STATIC_DIR)
    assert output.returncode == 0, output.stderr
    result = json.loads(output.stdout.strip().splitlines()[-1])
    assert result == {"before": 0, "calls": [{"path": "/gui/api/connections/openai/key", "method": "PUT",
                                               "body": {"key": "synthetic-ui-key", "enable_openai": True}}],
                      "saved": True, "afterClose": ""}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is unavailable")
@needs_edge
def test_key_controls_fit_390_px_and_have_44_px_targets(tmp_path):
    css = STATIC_DIR / "extensions/apps/style.css"
    markup = '<main class="content"><section class="apps-view"><ul class="apps-grid"><li class="apps-card">' \
             '<div class="apps-card-body"><form class="apps-step apps-key-form">' \
             '<label class="apps-step-title" for="key">Provider API key</label>' \
             '<div class="apps-key-entry"><input id="key" type="password"><button class="help-toggle">?</button></div>' \
             '<div class="apps-key-choice"><button class="btn apps-key-toggle" role="checkbox" aria-checked="false">Enable OpenAI</button></div>' \
             '<div class="apps-actions"><button class="btn">Save key</button></div>' \
             '</form></div></li></ul></section></main>'
    body = f"""
      await resize(390, 844);
      await load({json.dumps(markup)}, '.apps-key-form');
      cases.push(await evaluate(`(() => ({{ overflow: document.documentElement.scrollWidth - innerWidth,
        password: document.querySelector('[type=password]').getBoundingClientRect().height,
        checkboxLabel: document.querySelector('.apps-key-toggle').getBoundingClientRect().height,
        save: document.querySelector('.apps-key-form .btn').getBoundingClientRect().height }}))()`));
    """
    output = subprocess.run([shutil.which("node"), "--input-type=module", "-e", EDGE_BOOT + body + EDGE_END,
                             str(STATIC_DIR / "app.css"), str(css), str(EDGE), str(tmp_path / "edge-profile")],
                            capture_output=True, text=True, encoding="utf-8", timeout=120, env=os.environ.copy())
    assert output.returncode == 0, output.stderr
    result = json.loads(output.stdout)[0]
    assert result["overflow"] <= 0
    assert min(result["password"], result["checkboxLabel"], result["save"]) >= 44

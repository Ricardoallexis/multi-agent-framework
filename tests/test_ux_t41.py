# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T41: a run reload waits for the server before showing its composer."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE


NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node is required")
@pytest.mark.parametrize("language", ["en", "es"])
def test_simple_reload_waits_for_server_and_recovers_from_failed_read(language):
    uris = {name: json.dumps(path.as_uri()) for name, path in {
        "preact": STATIC_DIR / "vendor" / "htm-preact-standalone.module.js",
        "thread": STATIC_DIR / "js" / "thread.js",
        "mode": STATIC_DIR / "js" / "gui-mode.js",
        "i18n": STATIC_DIR / "js" / "i18n.js",
    }.items()}
    script = DOM_PRELUDE + r"""
      const { render, html } = await import(__PREACT__);
      const { RunThread } = await import(__THREAD__);
      const { setCurrentMode } = await import(__MODE__);
      const { setLanguage } = await import(__I18N__);
      setCurrentMode("simple"); setLanguage(__LANGUAGE__);
      document.hidden = false;
      document.scrollingElement = { scrollTop: 0, clientHeight: 100, scrollHeight: 100 };
      const listeners = new Map();
      document.addEventListener = (name, callback) => listeners.set(name, callback);
      document.removeEventListener = (name) => listeners.delete(name);
      const root = document.createElement("div");
      const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
      let firstRead;
      let reads = 0;
      globalThis.fetch = async (path) => {
        const url = String(path);
        if (url === "/gui/api/inbox/policy") return reply({ enabled: false, reason: "private server detail" });
        if (url.startsWith("/gui/api/stream")) return reply({}, 400);
        if (url.startsWith("/gui/api/threads/runs/")) {
          reads += 1;
          if (reads === 1) return new Promise((resolve) => { firstRead = resolve; });
          return reply({ status: "running", cursor: 1, entries: [
            { seq: 1, kind: "user_message", message_kind: "initial", text: "Write a note" },
          ] });
        }
        throw new Error("Unexpected fetch: " + url);
      };
      const snapshot = () => ({
        text: root.textContent,
        busy: allElements(root).some((node) => node.getAttribute?.("aria-busy") === "true"),
        composer: allElements(root).some((node) => hasClass(node, "thread-composer")),
        links: allElements(root).filter((node) => node.localName === "a").length,
        messages: allElements(root).filter((node) => hasClass(node, "thread-card")).length,
      });
      render(html`<${RunThread} token="t" runId="run-1" />`, root);
      await waitUntil(() => reads === 1 && allElements(root).some((node) => node.getAttribute?.("aria-busy") === "true"));
      const waiting = snapshot();
      firstRead(reply({ detail: { message: "private server detail" } }, 503));
      await waitUntil(() => root.textContent.includes(__ERROR__));
      const failed = snapshot();
      listeners.get("visibilitychange")();
      await waitUntil(() => reads === 2 && root.textContent.includes("Write a note"));
      const recovered = snapshot();
      render(null, root);
      console.log(JSON.stringify({ waiting, failed, recovered, reads }));
    """
    for token, value in {
        "__PREACT__": uris["preact"], "__THREAD__": uris["thread"],
        "__MODE__": uris["mode"], "__I18N__": uris["i18n"],
        "__LANGUAGE__": json.dumps(language),
        "__ERROR__": json.dumps("No pudimos ver cómo va tu trabajo" if language == "es"
                                else "We couldn't check how your job is going"),
    }.items():
        script = script.replace(token, value)
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True,
                            text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    waiting, failed, recovered = (data[key] for key in ("waiting", "failed", "recovered"))
    assert ("Viendo cómo va tu trabajo…" if language == "es" else "Checking how your job is going…") in waiting["text"]
    assert waiting["busy"] and not waiting["composer"] and waiting["links"] == 0 and waiting["messages"] == 0
    assert not failed["composer"] and failed["links"] == 0 and failed["messages"] == 0
    assert "private server detail" not in failed["text"]
    assert recovered["composer"] and recovered["messages"] == 1 and "Write a note" in recovered["text"]
    assert data["reads"] == 2


ENDED = r"""
      const { render, html } = await import(__PREACT__);
      const { RunThread } = await import(__THREAD__);
      const { setCurrentMode } = await import(__MODE__);
      const { setLanguage, t } = await import(__I18N__);
      setCurrentMode("simple"); setLanguage(__LANGUAGE__);
      document.hidden = false;
      document.scrollingElement = { scrollTop: 0, clientHeight: 100, scrollHeight: 100 };
      document.addEventListener = () => {}; document.removeEventListener = () => {};
      const root = document.createElement("div");
      const reply = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
      const fail = (status) => reply({ detail: { message: "private server detail" } }, status);
      globalThis.fetch = async (path) => {
        const url = String(path);
        if (url === "/gui/api/inbox/policy") return reply({ enabled: false, reason: "private server detail" });
        if (url.startsWith("/gui/api/stream")) return reply({}, 400);
        if (url.startsWith("/gui/api/threads/runs/run-gone")) return fail(404);
        if (url.startsWith("/gui/api/threads/runs/")) return reply({ status: "failed", cursor: 1, entries: [
          { seq: 1, kind: "user_message", message_kind: "initial", text: "Write a note" }] });
        return fail(503);
      };
      const alerts = () => allElements(root).filter((node) => node.getAttribute?.("role") === "alert").map((node) => node.textContent);
      const read = async (runId) => {
        render(html`<${RunThread} token="t" runId=${runId} />`, root);
        await waitUntil(() => alerts().length > 0, 5000, runId);
        const seen = { alerts: alerts(), text: root.textContent, items: allElements(root).filter((node) => node.getAttribute?.("role") === "menuitem").map((node) => node.textContent) };
        render(null, root);
        return seen;
      };
      const out = { ended: await read("run-1"), gone: await read("run-gone"), retry: t("thread.refresh.error_simple"), refresh: t("thread.refresh_simple") };
      process.stdout.write(JSON.stringify(out) + "\n", () => process.exit(0));
"""


@pytest.mark.skipif(NODE is None, reason="Node is required")
@pytest.mark.parametrize("language", ["en", "es"])
def test_a_job_that_ended_or_is_gone_does_not_promise_another_try(language):
    """The page stops asking when a job ends, so «Trying again…» would be false there; the text names the real button."""
    script = DOM_PRELUDE + ENDED
    for token, value in {"__PREACT__": ("vendor", "htm-preact-standalone.module.js"), "__THREAD__": ("js", "thread.js"),
                         "__MODE__": ("js", "gui-mode.js"), "__I18N__": ("js", "i18n.js")}.items():
        script = script.replace(token, json.dumps(STATIC_DIR.joinpath(*value).as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script.replace("__LANGUAGE__", json.dumps(language))],
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)
    ended, gone = out["ended"], out["gone"]
    assert out["retry"] not in ended["text"] and out["retry"] not in gone["text"]
    assert "private server detail" not in ended["text"] + gone["text"]
    assert out["refresh"] in ended["alerts"][0] and out["refresh"] in ended["items"]     # the button it names is there
    assert "Write a note" in ended["text"]
    assert gone["alerts"] == ["Este trabajo ya no está disponible." if language == "es" else "This job is no longer available."]


@pytest.mark.skipif(NODE is None, reason="Node is required")
@pytest.mark.parametrize("mode", ["simple", "advanced"])
def test_what_is_written_as_soon_as_the_box_is_there_stays_until_another_run(mode):
    from tests.test_ofa_t19a import page
    out = page(r"""
      render(html`<${RunThread} token="t" runId="run-1" />`, root);
      await waitUntil(() => box() && !box().disabled, 4000, "the box: " + read());
      await write("Shorter, please"); await settle(80);
      const written = box().value;
      const same = globalThis.fetch;                 // the server of this test knows one run: the other one reads as it does
      globalThis.fetch = (url, options) => same(String(url).replace("run-2", "run-1"), options);
      render(html`<${RunThread} token="t" runId="run-2" />`, root);
      await waitUntil(() => box() && !box().disabled && box().value === "", 4000, "an empty box");
      done({ written });
    """, mode=mode, server={"office": False, "status": "completed", "reason": "review", "texts": [
        {"title": "A text", "content": "Hello.", "provider": "ollama", "model": "local", "kind": "model"}]})
    assert out["written"] == "Shorter, please"

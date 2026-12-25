# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""One gate for the tests that drive Microsoft Edge (real browser geometry).

They run only when Edge is installed and ``MAF_EDGE=1`` is set, for example before a change to CSS or layout and at the
close of a sprint: ``MAF_EDGE=1 python -m pytest tests/test_gui_rwd.py``.
"""
from __future__ import annotations

import http.server
import os
from pathlib import Path

import pytest

EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
EDGE_REQUESTED = os.environ.get("MAF_EDGE") == "1"

if not EDGE.is_file():
    _REASON = "Edge is required for browser geometry (and MAF_EDGE=1 must be set)"
elif not EDGE_REQUESTED:
    _REASON = "Edge tests run only with MAF_EDGE=1 (set it to measure browser geometry)"
else:
    _REASON = ""

EDGE_ACTIVE_REASON = "Edge is available"
needs_edge = pytest.mark.skipif(bool(_REASON), reason=_REASON or EDGE_ACTIVE_REASON)


class EdgeServer(http.server.ThreadingHTTPServer):
    """The local server of a page made of many files. The queue of the standard one holds 5 connections: on a busy machine
    one of Edge's can be refused, and the page is then drawn without that style sheet."""
    request_queue_size = 128
    daemon_threads = True


# In the page: every style sheet arrived with its rules. One whose request failed still has a ``sheet``, but an empty one.
STYLES_IN_JS = '[...document.querySelectorAll("link[rel=stylesheet]")].every((link) => link.sheet?.cssRules.length > 0)'

# CI-T05: the one way every Edge script closes its browser. ``browser.kill()`` alone closes nothing on Windows (the
# process node starts exits and leaves the real Edge under another PID), so it asks Edge to quit over the DevTools
# protocol (``Browser.close`` on the browser socket), waits up to 3 s for the debugging port to go quiet, and then
# kills the spawned process as well. A script puts this in front of its code and calls ``await closeEdge(browser, port)``.
EDGE_CLOSE_JS = r"""
      async function closeEdge(browser, port) {
        const base = `http://127.0.0.1:${port}/json/version`;
        try {
          const version = await (await fetch(base, {signal: AbortSignal.timeout(1000)})).json();
          const socket = new WebSocket(version.webSocketDebuggerUrl);
          await new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error("browser socket")), 1000);
            socket.onopen = () => { clearTimeout(timer); resolve(); };
            socket.onerror = () => { clearTimeout(timer); reject(new Error("browser socket")); };
          });
          socket.send(JSON.stringify({id: 1, method: "Browser.close"}));
          const deadline = Date.now() + 3000;
          while (Date.now() < deadline) {
            try { await fetch(base, {signal: AbortSignal.timeout(300)}); }
            catch { break; }
            await new Promise((resolve) => setTimeout(resolve, 100));
          }
          try { socket.close(); } catch { /* already closed */ }
        } catch { /* Edge is already gone or never answered */ }
        browser.kill();
      }
"""

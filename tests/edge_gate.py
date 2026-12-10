# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""One gate for the tests that drive Microsoft Edge (real browser geometry).

They run only when Edge is installed and ``MAF_EDGE=1`` is set, for example before a change to CSS or layout and at the
close of a sprint: ``MAF_EDGE=1 python -m pytest tests/test_gui_rwd.py``.
"""
from __future__ import annotations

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

needs_edge = pytest.mark.skipif(bool(_REASON), reason=_REASON or "Edge is available")

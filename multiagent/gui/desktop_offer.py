# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""ARR3-T09: ask once whether to install the window of its own, and remember a «no».

``Iniciar.cmd`` starts ``python -m multiagent gui --launcher``. Without the optional pywebview package that start only
printed how to install it by hand. Now, on a real console, it asks one question. Nothing is installed without a typed
«y»; a «no» is kept in ``gui-settings.json`` (``desktop_window``) by a function of its own, so no generic route writes it.
"""
from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from . import desktop

ASK_AGAIN_VARIABLE = "MAF_ASK_WINDOW"
# The interpreter of this environment, never a pip launcher .exe (unsigned launchers trip antivirus checks).
INSTALL_COMMAND = (sys.executable, "-m", "pip", "install", desktop.PYWEBVIEW_REQUIREMENT)
QUESTION = (f"The interface can open in a window of its own. It needs the optional package {desktop.PYWEBVIEW_REQUIREMENT} "
            "and its dependencies, downloaded from PyPI. Install it now? [y/N] ")


def declined_hint() -> str:
    """The line printed at each start without a window after a «no»."""
    return (f'To install the window later: "{sys.executable}" -m pip install "{desktop.PYWEBVIEW_REQUIREMENT}". '
            f"To be asked again, set {ASK_AGAIN_VARIABLE}=1 and run Iniciar.cmd.")


def _wants_question(local_dir: Path, support: Any, *, interactive: bool, launcher: bool, open_with: str,
                    environ: Mapping[str, str]) -> bool:
    from ..services.gui_settings import desktop_window_answer

    if not (launcher and open_with == "auto" and interactive):
        return False
    if support.available or support.reason != "pywebview_missing":   # only Windows with WebView2 but no pywebview
        return False
    return environ.get(ASK_AGAIN_VARIABLE) == "1" or desktop_window_answer(local_dir) is None


def offer_window_install(local_dir: Path, support: Any, *, ask: Callable[[str], str], run: Callable[[Any], Any],
                         interactive: bool, launcher: bool = True, open_with: str = "auto",
                         environ: Mapping[str, str] | None = None) -> bool:
    """Ask once; return ``True`` only when pip ended well, so the caller looks at the window support again."""
    import os

    from ..services.gui_settings import clear_desktop_window_answer, set_desktop_window_answer

    environ = os.environ if environ is None else environ
    if not _wants_question(Path(local_dir), support, interactive=interactive, launcher=launcher, open_with=open_with,
                           environ=environ):
        return False
    try:
        reply = ask(QUESTION)
    except (EOFError, KeyboardInterrupt):   # no answer is a «no» that is not kept
        print()
        return False
    reply = reply.strip().lower() if isinstance(reply, str) else ""
    if reply in ("y", "yes"):
        try:
            returncode = run(list(INSTALL_COMMAND)).returncode
        except OSError as error:
            print(f"Could not run pip: {error}. Opening the browser instead.")
            return False
        if returncode != 0:
            print(f"The install did not finish (pip exit code {returncode}). Opening the browser instead.")
            return False
        clear_desktop_window_answer(Path(local_dir))   # a saved «no» from before no longer holds
        return True
    if reply in ("n", "no"):   # only an explicit «no» is remembered; Enter or any other text asks again next time
        set_desktop_window_answer(Path(local_dir))
    return False

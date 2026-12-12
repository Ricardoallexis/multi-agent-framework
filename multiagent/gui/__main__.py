# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""``python -m multiagent.gui`` and ``multiagent gui``: start the local server and open the GUI with its token."""
from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import webbrowser
from collections.abc import Iterable, Mapping
from pathlib import Path

LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


def serve(app, *, host: str, port: int, stopped: str) -> None:
    """Serve ``app`` until Ctrl+C, then print ``stopped``.

    The first Ctrl+C sets the stop flag (``events.request_shutdown``), so open SSE streams end at once;
    uvicorn then closes the rest, waiting at most 3 s. The Ctrl+C that uvicorn re-raises when its shutdown
    is clean is swallowed here, so there is no traceback.
    """
    import uvicorn

    from .events import request_shutdown, reset_shutdown

    class StoppableServer(uvicorn.Server):
        def handle_exit(self, sig, frame) -> None:
            request_shutdown()
            super().handle_exit(sig, frame)

    reset_shutdown()
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", timeout_graceful_shutdown=3)
    try:
        StoppableServer(config).run()
    except KeyboardInterrupt:
        pass
    print(stopped)


def open_in_browser(url: str) -> None:
    """Open ``url`` in the default browser a moment after the server starts listening."""
    threading.Timer(1.0, webbrowser.open, args=(url,)).start()


def _offer_window_install(local_dir: Path, support, *, launcher: bool, open_with: str):
    """ARR3-T09: on the double-click start without pywebview, ask once on the console; return the support to use."""
    import subprocess

    from . import desktop, desktop_offer

    interactive = bool(getattr(sys.stdin, "isatty", lambda: False)())
    if desktop_offer.offer_window_install(local_dir, support, ask=input, run=subprocess.run, interactive=interactive,
                                          launcher=launcher, open_with=open_with):
        import importlib

        importlib.invalidate_caches()   # pip just added a package to this running interpreter's path
        return desktop.window_support()
    return support


def run(*, port: int = 0, real: bool = False, no_browser: bool = False,
        bundles: Mapping[str, str | Path] | None = None, trust_functions: Iterable[str] = (),
        launcher: bool = False, open_with: str = "auto") -> str:
    """Start the server; ``bundles`` maps a name to a trusted definition-bundle folder.

    ``launcher`` is the double-click start (INI-T01): the ``models`` key of ``gui-settings.json`` picks Mock
    (``mock``, or no file) or real models (``real``). ``real=True`` still wins.

    ``trust_functions`` names the registered or installed bundles whose ``functions.py`` may be imported after the
    scan (PAQ-T03). An unknown name stops the start with ``ValueError``.

    ``open_with`` (APP-T01): ``auto`` opens the GUI in a window of its own when the optional ``[desktop]`` extra and
    Edge WebView2 are there, else in the browser; ``window`` (``--desktop``) refuses to start without them; ``browser``
    (``--browser``) is the browser tab as before. Returns how the GUI was shown: ``window``, ``browser``,
    ``browser_fallback`` or ``no_browser``.
    """
    from ..api import create_app
    from ..bootstrap import build_system
    from ..cli import _check_port_free
    from ..config import Settings
    from ..services import ApplicationServices
    from . import desktop, desktop_offer
    from .token import check_token_location, ensure_token

    if open_with not in desktop.OPEN_WITH:
        raise ValueError(f"open_with must be one of {', '.join(desktop.OPEN_WITH)}, not {open_with!r}.")
    if open_with == "window" and no_browser:
        raise ValueError("--desktop opens the GUI in a window of its own, so it cannot go with --no-browser.")
    if launcher and not real:
        from ..services.gui_settings import load_file

        real = load_file(Settings().local_dir).get("models") == "real"
    if not real:
        os.environ["MOCK_MODE"] = "true"  # framework models return synthetic results
    settings = Settings(apps_signals_real=not real)
    host = settings.app_host
    if host.strip().lower().strip("[]") not in LOOPBACK_HOSTS:
        raise RuntimeError(
            f"The GUI serves local files and tokens, so it only starts on a loopback address "
            f"({', '.join(LOOPBACK_HOSTS)}); APP_HOST is {host!r}. Set APP_HOST=127.0.0.1.")
    check_token_location(settings.gui_token_file, allow_outside_home=settings.gui_token_outside_home)
    support = None   # looked at only when a window may open, and before anything is written
    if not no_browser and open_with != "browser":
        support = desktop.window_support()
        if launcher and open_with == "auto" and not support.available:
            support = _offer_window_install(settings.local_dir, support, launcher=launcher, open_with=open_with)
        if not support.available and open_with == "window":
            raise RuntimeError(desktop.strict_message(support.reason))
    settings.ensure_directories()
    port = port or settings.app_port
    _check_port_free(host, port)
    token = ensure_token(settings.gui_token_file)
    services = ApplicationServices(build_system(settings), bundles=bundles, trust_functions=tuple(trust_functions))
    app = create_app(services=services)
    approval_code = secrets.token_urlsafe(32)
    app.state.approval_sessions.bootstrap_code = approval_code

    base_url = f"http://{f'[{host}]' if ':' in host else host}:{port}/gui/"
    url = f"{base_url}#token={token}&approval={approval_code}"
    print(f"Multi-Agent Framework GUI: {url if no_browser else base_url}")
    print(f"Token file: {settings.gui_token_file}")
    print("Mode: " + ("REAL models (provider calls may cost money)" if real else "Mock (synthetic results)"))
    if launcher and not real:
        print("To use real models: Start › Switch to real models")
    registered = app.state.services.bundle_names()  # the --bundle options and the installed packages (PAQ-T01)
    if registered:
        print(f"Bundles: {', '.join(registered)}")
    if not settings.gui_session_roots:
        print("Sessions: no folder is allowed yet; set GUI_SESSION_ROOTS to choose which sessions the viewer shows.")
    if support is not None and support.available:
        # The address above has no token: the window's page takes it once from the window's bridge.
        print("Close the window to stop (or press Ctrl+C here).")
        status = desktop.run_window(app, host=host, port=port, base_url=base_url, token=token, approval=approval_code,
                                    webview=support.webview, storage_dir=settings.local_dir / "desktop-window",
                                    browser_url=url, strict=open_with == "window", open_browser=open_in_browser)
        print("GUI detenida.")
        return status
    if support is not None and support.reason != "not_windows":   # the window is offered on Windows only
        print(desktop.fallback_message(support.reason))
        if launcher and support.reason == "pywebview_missing":
            from ..services.gui_settings import desktop_window_answer

            if desktop_window_answer(settings.local_dir) is not None:
                print(desktop_offer.declined_hint())
    print("Press Ctrl+C to stop.")
    if not no_browser:
        open_in_browser(url)
    serve(app, host=host, port=port, stopped="GUI detenida.")
    if no_browser:
        return "no_browser"
    return "browser" if support is None else "browser_fallback"


def start(args: argparse.Namespace) -> str | None:
    """Run the parsed ``gui`` options: the Start-menu shortcut flags, or the GUI itself (shared by ``multiagent gui``).

    Under ``pythonw.exe`` (the shortcut) there is no console: printing goes nowhere and a refused start is shown in a
    message box before it is raised."""
    from ..cli import _parse_ui_bundles
    from . import desktop

    quiet = desktop.without_console()
    if quiet:
        desktop.give_streams_a_sink()
    try:
        if getattr(args, "install_shortcut", False) or getattr(args, "remove_shortcut", False):
            done = desktop.install_shortcut() if args.install_shortcut else desktop.remove_shortcut()
            print(done["message"])
            return None
        options = {"open_with": args.open_with} if getattr(args, "open_with", None) else {}
        return run(port=args.port, real=args.real, no_browser=args.no_browser, bundles=_parse_ui_bundles(args.bundle),
                   trust_functions=tuple(args.trust_functions or ()), launcher=args.launcher, **options)
    except (RuntimeError, ValueError) as exc:
        if quiet:
            desktop.show_error(f"ERROR: {exc}")
        raise


def main(argv: list[str] | None = None) -> None:
    from ..cli import add_gui_arguments  # options and --bundle parsing are shared with the CLI

    parser = argparse.ArgumentParser(prog="python -m multiagent.gui", description="Start the local GUI")
    add_gui_arguments(parser)
    args = parser.parse_args(argv)
    try:
        start(args)
    except (RuntimeError, ValueError) as exc:  # a refused launch (host, token folder, busy port, bad --bundle): no traceback
        raise SystemExit(f"ERROR: {exc}") from None


if __name__ == "__main__":
    main()

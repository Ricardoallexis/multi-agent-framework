"""CLI wiring kept apart from the shared CLI module."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import LOCAL_ROOT

from .detect import ALL_APPS, CONTEXTS, detect

# How the readable report of ``setup detect`` names each kind of place (``detect.ORIGINS``).
PLACE_LABELS = {
    "declared_path": "declared path", "PATH": "PATH", "npm_global": "npm global",
    "user_local_bin": "~/.local/bin", "claude_desktop": "the app-managed Claude Code copy",
    "desktop_package_npm": "desktop app npm",
}
DETECTION_LABELS = {
    "detected": "detected", "not_detected": "not detected",
    "invalid_declared_path": "invalid declared path", "probe_failed": "probe failed",
}


def guided_command(args) -> None:
    from .guided import guide_step

    print(json.dumps(guide_step(args.app, args.setup_action, context="user_console"), ensure_ascii=False, indent=2))


def _measure(**options: Any) -> dict[str, Any]:
    # Use the existing LOCAL_DIR override/default without loading .env (which can
    # contain provider credentials). Never inspect an existing evidence file.
    folder = Path(os.environ.get("LOCAL_DIR") or LOCAL_ROOT).resolve() / "setup-evidence"
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("El directorio local de evidencia debe ser una carpeta propia.")
    destination = folder / (uuid4().hex + ".jsonl")

    def announce(plan):
        print(json.dumps({"before_action": plan}, ensure_ascii=False), file=sys.stderr, flush=True)

    # Exclusive creation and flush after every step; failure stops further probes.
    with destination.open("x", encoding="utf-8") as evidence:
        def record(event):
            evidence.write(json.dumps(event, ensure_ascii=False) + "\n")
            evidence.flush()

        return detect(before_step=announce, after_step=record, **options)


def command(args) -> None:
    report = _measure(context=args.context, claude_path=args.claude_path,
                      include_antigravity=args.include_antigravity)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def path_option(value: str) -> tuple[str, str]:
    """``APP=ABSOLUTE_PATH`` for ``setup detect --path``; the path itself is checked by the detection."""
    name, separator, path = value.partition("=")
    if not separator or name not in ALL_APPS or not path.strip():
        raise argparse.ArgumentTypeError(f"use APP=ABSOLUTE_PATH with APP one of {', '.join(ALL_APPS)}")
    return name, path


def render(report: dict[str, Any]) -> str:
    """The readable form of a detection report: one line per app, then its next step; no path or raw output."""
    lines = []
    for context, measured in report.get("contexts", {}).items():
        if measured.get("state") == "not_measured":
            continue
        lines.append(f"Setup detection; context {context}; platform {report.get('platform')}")
        if measured.get("state") == "unsupported":
            lines.append(f"  {measured.get('message')}. {measured.get('next_step')}")
            continue
        for row in measured.get("apps", []):
            state = DETECTION_LABELS.get(row.get("detection"), str(row.get("detection")))
            if row.get("detection") == "detected":
                parts = [f"found in {PLACE_LABELS.get(row.get('origin'), row.get('origin'))}",
                         f"version {row['version']}" if row.get("version") else row.get("version_status")]
                if row.get("version_command"):
                    parts.append(f"session {(row.get('session') or {}).get('state', 'unknown')}")
            else:
                parts = ["searched " + ", ".join(PLACE_LABELS.get(place, place) for place in row.get("searched") or [])]
            lines.append(f"  {row['app']:<10} {state}; " + "; ".join(parts))
            if row.get("next_step"):
                lines.append(f"             next step: {row['next_step']}")
            if row.get("warning"):
                lines.append(f"             note: {row['warning']}")
        for requirement in measured.get("requirements", []):
            version = f"; version {requirement['version']}" if requirement.get("version") else ""
            lines.append(f"  requirement {requirement['name']}: {requirement['state']}{version}")
    return "\n".join(lines)


def detect_command(args) -> None:
    """``setup detect``: the five CLIs, each from its declared path, PATH or a fixed known place."""
    paths: dict[str, str] = {}
    for name, path in args.paths or ():
        if paths.setdefault(name, path) != path:
            raise ValueError(f"--path {name} was given twice with different paths")
    report = _measure(context=args.detect_context or args.context, claude_path=args.claude_path,
                      configured_paths=paths, include_antigravity=True, include_codex_acp=True)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser("setup", help="CLI detection and session status with local evidence (Windows)")
    parser.add_argument("--context", choices=CONTEXTS, default="user_console")
    parser.add_argument("--claude-path", help="Explicit absolute Claude executable outside the working folder")
    parser.add_argument("--include-antigravity", action="store_true", help="Informational detection only")
    parser.set_defaults(func=command)
    steps = parser.add_subparsers(dest="setup_action")
    for name in ("install", "login"):
        item = steps.add_parser(name, help=f"Open a visible console for the {name} step, then recheck")
        item.add_argument("app", choices=("claude", "codex", "copilot") + (("agy",) if name == "login" else ()))
        item.set_defaults(func=guided_command)
    item = steps.add_parser("detect", help="Report the five CLIs (claude, codex, copilot, agy, codex-acp) "
                                           "from PATH and fixed known places; never a disk search")
    item.add_argument("--context", dest="detect_context", choices=CONTEXTS, default=None)
    item.add_argument("--path", dest="paths", action="append", type=path_option, metavar="APP=ABSOLUTE_PATH",
                      help="Explicit absolute program for one app, outside the working folder (repeatable)")
    item.add_argument("--json", action="store_true", help="Print the JSON report instead of the readable one")
    item.set_defaults(func=detect_command)

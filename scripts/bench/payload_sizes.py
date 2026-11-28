# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Report byte lengths of stored step payloads from an explicitly selected database."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def _percentile(ordered: list[int], fraction: float) -> int:
    return ordered[int(fraction * (len(ordered) - 1))]


def _summary(lengths: list[int]) -> dict[str, int]:
    ordered = sorted(lengths)
    return {
        "count": len(ordered),
        "p50_bytes": _percentile(ordered, 0.5) if ordered else 0,
        "p95_bytes": _percentile(ordered, 0.95) if ordered else 0,
        "p99_bytes": _percentile(ordered, 0.99) if ordered else 0,
        "max_bytes": ordered[-1] if ordered else 0,
        "over_10_kb": sum(size > 10 * 1024 for size in ordered),
        "over_50_kb": sum(size > 50 * 1024 for size in ordered),
        "over_100_kb": sum(size > 100 * 1024 for size in ordered),
    }


def measure(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise ValueError("Database file does not exist")
    uri = path.resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        # CAST to BLOB makes LENGTH return UTF-8 bytes instead of text characters.
        rows = conn.execute("SELECT LENGTH(CAST(input_json AS BLOB)), "
                            "LENGTH(CAST(output_json AS BLOB)) FROM run_steps")
        input_sizes: list[int] = []
        output_sizes: list[int] = []
        for input_size, output_size in rows:
            input_sizes.append(input_size)
            output_sizes.append(output_size)
    return {"steps": len(input_sizes), "input_json": _summary(input_sizes),
            "output_json": _summary(output_sizes)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Existing SQLite database to read")
    args = parser.parse_args()
    try:
        report = measure(args.db)
    except (ValueError, sqlite3.Error) as exc:
        parser.exit(2, f"payload_sizes: {type(exc).__name__}: "
                       f"{str(exc) if isinstance(exc, ValueError) else 'Could not read run_steps'}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

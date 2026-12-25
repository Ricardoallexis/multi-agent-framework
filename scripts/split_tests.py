"""Assign test files to balanced CI parts by source byte size."""

from __future__ import annotations

import argparse
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def assign_test_files(files: list[Path], total: int) -> list[list[Path]]:
    """Put each file in the currently lightest part, largest files first."""
    if total < 1:
        raise ValueError("total must be positive")
    parts: list[list[Path]] = [[] for _ in range(total)]
    sizes = [0] * total
    for path in sorted(files, key=lambda item: (-item.stat().st_size, item.as_posix())):
        part = min(range(total), key=lambda index: (sizes[index], index))
        parts[part].append(path)
        sizes[part] += path.stat().st_size
    return parts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", type=int, help="one-based part number")
    parser.add_argument("total", type=int, help="number of parts")
    args = parser.parse_args()
    if args.total < 1 or not 1 <= args.part <= args.total:
        parser.error("expected 1 <= part <= total and total >= 1")

    files = [path for path in (ROOT / "tests").rglob("test_*.py") if path.is_file()]
    for path in assign_test_files(files, args.total)[args.part - 1]:
        print(path.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    main()

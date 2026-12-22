"""Fail when SDK coverage is under the floors in LLD section 20.

Reads a coverage JSON report (`pytest --cov-report=json`). The floors apply to the combined unit
and integration run: adapters and the write executor are only exercised against real databases.
"""

import argparse
import json
import sys
from pathlib import Path

STRICT_PACKAGES = ("guard", "security", "writes")
STRICT_FLOOR = 90.0
OTHER_FLOOR = 80.0


def package_of(path: str) -> str:
    """Name the first folder under `dbsay/`, or "other" for the top-level modules."""
    parts = Path(path).parts
    inside = parts[parts.index("dbsay") + 1 :]
    if len(inside) > 1 and inside[0] in STRICT_PACKAGES:
        return inside[0]
    return "other"


def totals(report: dict[str, dict[str, dict[str, int]]]) -> dict[str, tuple[int, int]]:
    """Covered and total statements per strict package, and for everything else together."""
    sums: dict[str, tuple[int, int]] = {}
    for path, entry in report.items():
        covered, statements = sums.get(package_of(path), (0, 0))
        summary = entry["summary"]
        sums[package_of(path)] = (
            covered + summary["covered_lines"],
            statements + summary["num_statements"],
        )
    return sums


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    report = json.loads(parser.parse_args().report.read_text())["files"]
    failed = False
    for package, (covered, statements) in sorted(totals(report).items()):
        floor = STRICT_FLOOR if package in STRICT_PACKAGES else OTHER_FLOOR
        percent = 100 * covered / statements if statements else 100.0
        verdict = "ok" if percent >= floor else "under the floor"
        failed |= percent < floor
        print(
            f"{package:10} {percent:5.1f}% ({covered}/{statements}), floor {floor:.0f}%: {verdict}"
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

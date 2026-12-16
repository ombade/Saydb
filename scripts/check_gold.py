"""Run every gold query of an eval dataset as dbsay_read and print its row count.

Usage: python scripts/check_gold.py pagila [--show 5]
Exits 1 if a query fails, or returns no rows without being tagged "empty".
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
from dotenv import load_dotenv

ROOT = Path(__file__).parents[1]


def load(dataset: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return the dataset header (the first line) and its questions."""
    path = ROOT / "evals" / "datasets" / dataset / "questions.jsonl"
    header, *questions = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    return header, questions


def connect(database: str) -> psycopg.Connection:
    ports = {"pagila": os.environ.get("DBSAY_PAGILA_PORT", "55432")}
    return psycopg.connect(
        host="127.0.0.1",
        port=int(ports[database]),
        dbname=database,
        user="dbsay_read",
        password=os.environ["DBSAY_READ_PASSWORD"],
        options="-c timezone=UTC -c statement_timeout=15000",
        autocommit=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset")
    parser.add_argument("--show", type=int, default=0, metavar="N", help="print the first N rows")
    arguments = parser.parse_args()
    load_dotenv(ROOT / ".env")
    header, questions = load(arguments.dataset)

    failures = without_sql = 0
    with connect(header["db"]) as connection:
        for question in questions:
            if question["gold_sql"] is None:
                without_sql += 1
                print(f"{question['id']}  no SQL, expects {question['expect']}")
                continue
            try:
                rows = connection.execute(question["gold_sql"]).fetchall()
            except psycopg.Error as error:
                failures += 1
                print(f"{question['id']}  ERROR {error}")
                continue
            wrongly_empty = not rows and "empty" not in question["tags"]
            failures += wrongly_empty
            marker = "  EMPTY, not expected" if wrongly_empty else ""
            print(f"{question['id']}  {len(rows)} rows{marker}  {question['question']}")
            for row in rows[: arguments.show]:
                print("       ", *row, sep=" | ")
    print(f"{len(questions)} questions, {without_sql} without SQL, {failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

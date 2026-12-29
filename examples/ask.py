"""Answer one question from the command line and print the result as a table.

    python examples/ask.py "How many films are in each category?"

Reads dbsay.toml and DBSAY_* variables, like the `dbsay` command.
"""

import sys

from dbsay import Answer, Clarification, DbSay, Refusal, SchemaAnswer, WriteProposal


def show(result: Answer | Clarification | Refusal | SchemaAnswer | WriteProposal) -> None:
    """Print whichever of the five results `ask()` returned."""
    match result:
        case Answer():
            print(result.sql, end="\n\n")
            print(" | ".join(result.columns))
            for row in result.rows:
                print(" | ".join(str(value) for value in row))
            for warning in result.warnings:
                print(f"warning: {warning.message}")
        case Clarification():
            print(f"dbsay asks: {result.clarifying_question}")
            for option in result.options:
                print(f"  - {option}")
        case SchemaAnswer():
            print(result.text)
        case Refusal():
            print(f"dbsay can't answer this: {result.reason}")
        case WriteProposal():
            print(f"This would change {result.affected_rows} rows and needs approval:")
            print(result.sql)


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print(__doc__)
        return 2
    with DbSay.connect() as db:
        db.ingest()
        show(db.ask(arguments[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

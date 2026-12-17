"""Check which LLMs can do what the pipeline needs: plain text, JSON, and tool calls.

Usage: python scripts/llm_smoke.py [--provider groq] [--model NAME ...] [--repeat 3]
Tests every provider whose key is in .env. Only made-up text is sent, nothing from a database.
Exits 1 if any check fails.
"""

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError
from pydantic import BaseModel, ValidationError

ROOT = Path(__file__).parents[1]
MAX_TOKENS = 2_000  # reasoning models spend part of this before they answer


@dataclass(frozen=True)
class Provider:
    key_name: str
    base_url: str
    models: tuple[str, ...] = ()


PROVIDERS = {
    "groq": Provider(
        "GROQ_KEY",
        "https://api.groq.com/openai/v1",
        ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"),
    ),
    "xai": Provider("XAI_API_KEY", "https://api.x.ai/v1"),
    "openrouter": Provider("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1"),
}


class Verdict(BaseModel):
    complete: bool
    missing: list[str]


LOOKUP_TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_table",
        "description": "Return the columns of one table.",
        "parameters": {
            "type": "object",
            "properties": {"table": {"type": "string"}},
            "required": ["table"],
        },
    },
}


def ask(client: OpenAI, model: str, prompt: str, **options: Any) -> Any:
    """Return the raw response, so that the rate-limit headers can be read too."""
    return client.chat.completions.with_raw_response.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=MAX_TOKENS,
        **options,
    )


def check_plain(client: OpenAI, model: str) -> tuple[Any, str | None]:
    raw = ask(
        client,
        model,
        "Table film(film_id, title, length). Write one Postgres query that returns the titles of "
        "films longer than 120 minutes. Reply with the SQL only.",
    )
    text = (raw.parse().choices[0].message.content or "").lower()
    wrong = None if "select" in text and "120" in text else f"unexpected reply: {text[:80]!r}"
    return raw, wrong


def check_json(client: OpenAI, model: str) -> tuple[Any, str | None]:
    raw = ask(
        client,
        model,
        'A user asks: "Show me the top customers". Decide whether the question says enough to '
        'write SQL. Reply with JSON only: {"complete": boolean, "missing": [string]}',
        response_format={"type": "json_object"},
    )
    try:
        Verdict.model_validate_json(raw.parse().choices[0].message.content or "")
    except ValidationError as error:
        return raw, f"JSON does not match the schema ({error.error_count()} errors)"
    return raw, None


def check_tool(client: OpenAI, model: str) -> tuple[Any, str | None]:
    raw = ask(
        client,
        model,
        "Which columns does the table rental have? Use the tool to find out.",
        tools=[LOOKUP_TOOL],
    )
    calls = raw.parse().choices[0].message.tool_calls or []
    if len(calls) != 1 or calls[0].function.name != "lookup_table":
        return raw, f"expected one call to lookup_table, got {len(calls)} calls"
    try:
        arguments = json.loads(calls[0].function.arguments)
    except json.JSONDecodeError:
        return raw, "tool arguments are not JSON"
    return raw, None if arguments == {"table": "rental"} else f"wrong arguments: {arguments}"


CHECKS: dict[str, Callable[[OpenAI, str], tuple[Any, str | None]]] = {
    "plain": check_plain,
    "json": check_json,
    "tool": check_tool,
}


def smoke(client: OpenAI, model: str, repeat: int) -> int:
    """Run every check `repeat` times, print a line for each, and return the failures."""
    failures = 0
    limits: dict[str, str] = {}
    for name, check in CHECKS.items():
        seconds, tokens, problems = [], [], []
        for _ in range(repeat):
            started = time.monotonic()
            try:
                raw, problem = check(client, model)
            except OpenAIError as error:
                # The message can quote account details, so print only the type and status.
                problems.append(f"{type(error).__name__} {getattr(error, 'status_code', '')}")
                continue
            seconds.append(time.monotonic() - started)
            usage = raw.parse().usage
            tokens.append(usage.total_tokens if usage else 0)
            limits = {k: v for k, v in raw.headers.items() if k.startswith("x-ratelimit-limit")}
            if problem:
                problems.append(problem)
        failures += len(problems)
        timing = f"{median(seconds):.2f} s, {median(tokens):.0f} tokens" if seconds else "no reply"
        print(f"  {name:<6} {repeat - len(problems)}/{repeat}  {timing}  {'; '.join(problems)}")
    print(f"  limits {limits or 'no headers'}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=PROVIDERS)
    parser.add_argument("--model", nargs="+", help="models to test instead of the defaults")
    parser.add_argument("--repeat", type=int, default=3)
    arguments = parser.parse_args()
    load_dotenv(ROOT / ".env")

    chosen = {
        name: provider
        for name, provider in PROVIDERS.items()
        if os.environ.get(provider.key_name) and arguments.provider in (None, name)
    }
    if not chosen:
        print("No provider key found in .env. Expected one of:", *key_names(), file=sys.stderr)
        return 1

    failures = 0
    for name, provider in chosen.items():
        client = OpenAI(
            api_key=os.environ[provider.key_name], base_url=provider.base_url, timeout=60
        )
        print(f"{name}: {', '.join(sorted(model.id for model in client.models.list()))}")
        models = arguments.model or provider.models
        if not models:
            print("  pass --model to test some of these")
        for model in models:
            print(model)
            failures += smoke(client, model, arguments.repeat)
    return 1 if failures else 0


def key_names() -> list[str]:
    return [provider.key_name for provider in PROVIDERS.values()]


if __name__ == "__main__":
    sys.exit(main())

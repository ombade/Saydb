"""The replay model: what it answers for each kind of call, and where it is refused."""

import json
from pathlib import Path

import pytest
from dbsay.config import BudgetConfig
from dbsay.dashboards.planner import EditsReply, PlanReply, QuestionsReply
from dbsay.errors import ConfigError, LLMUnavailable
from dbsay.llm.base import Message, ToolSpec
from dbsay.llm.budget import QuestionBudget
from dbsay.pipeline.structure import StructureReply
from dbsay.pipeline.understand import Rewritten, Verdict
from dbsay_api.replay import Clarify, Entry, ReplayLLMClient
from dbsay_api.settings import ApiSettings
from pydantic import BaseModel

FILMS = Entry(question="How many films do we have?", sql="select count(*) from film")
RENTALS = Entry(
    question="Show rentals by store",
    clarify=Clarify(question="Which period?", options=["2005", "2006"]),
)
TOOLS = [ToolSpec(name="submit_sql", description="d", parameters={})]


def budget() -> QuestionBudget:
    return QuestionBudget(BudgetConfig())


def user(text: str) -> list[Message]:
    return [Message(role="user", content=text)]


def test_generation_submits_the_sql_of_the_question_asked():
    client = ReplayLLMClient([FILMS, RENTALS])

    reply = client.complete(
        user("Question: How many films do we have?"), budget=budget(), tools=TOOLS
    )

    assert reply.tool_calls[0].name == "submit_sql"
    assert json.loads(reply.tool_calls[0].arguments)["sql"] == "select count(*) from film"


def test_the_question_asked_last_wins_over_earlier_ones_in_the_history():
    client = ReplayLLMClient([FILMS, Entry(question="And per category?", sql="select 1 from film")])
    history = "User: How many films do we have?\nUser: And per category?"

    reply = client.complete(user(history), budget=budget(), response_schema=Rewritten)

    assert isinstance(reply.parsed, Rewritten)
    assert reply.parsed.standalone_question == "And per category?"


def test_the_verdict_is_complete_unless_the_entry_asks_back():
    client = ReplayLLMClient([FILMS, RENTALS])

    complete = client.complete(user(FILMS.question), budget=budget(), response_schema=Verdict)
    asks = client.complete(user(RENTALS.question), budget=budget(), response_schema=Verdict)

    assert isinstance(complete.parsed, Verdict)
    assert complete.parsed.status == "complete"
    assert isinstance(asks.parsed, Verdict)
    assert asks.parsed.clarifying_question == "Which period?"
    assert asks.parsed.options == ["2005", "2006"]


def test_an_unknown_question_is_refused_and_every_call_is_counted():
    client = ReplayLLMClient([FILMS])
    spent = budget()

    reply = client.complete(user("What is the meaning of life?"), budget=spent, tools=TOOLS)

    assert reply.tool_calls[0].name == "cannot_answer"
    assert spent.llm_calls == 1


class Descriptions(BaseModel):
    tables: list[str]


def test_a_call_that_is_not_part_of_a_question_is_refused():
    client = ReplayLLMClient([FILMS])

    with pytest.raises(LLMUnavailable, match="only the questions"):
        client.complete(user("Describe public.film"), budget=budget(), response_schema=Descriptions)


def test_a_bad_file_is_a_config_error(tmp_path: Path):
    path = tmp_path / "replay.json"
    path.write_text('{"question": "not a list"}', encoding="utf-8")

    with pytest.raises(ConfigError, match="replay file"):
        ReplayLLMClient.from_file(str(path))
    with pytest.raises(ConfigError):
        ReplayLLMClient.from_file(str(tmp_path / "missing.json"))


def test_production_refuses_a_replay_file():
    with pytest.raises(ValueError, match="llm_replay_file"):
        ApiSettings(environment="production", llm_replay_file="/replay.json")


def test_a_dashboard_is_replayed_step_by_step():
    chart = {
        "title": "Films",
        "kind": "number",
        "sql": "select count(*) as films from film",
        "y": ["films"],
        "date_column": None,
    }
    question = {"question": "Which?", "options": ["A", "B"], "suggested": "A"}
    entry = Entry(
        question="Films for the CEO",
        dashboard_form=[question],
        dashboard={"title": "Films", "charts": [chart]},
        dashboard_edit={"edits": [{"action": "add", "chart": chart}]},
    )
    client = ReplayLLMClient([entry])

    def reply(schema: type[BaseModel], text: str = "Request: Films for the CEO") -> BaseModel:
        parsed = client.complete(user(text), budget=budget(), response_schema=schema).parsed
        assert parsed is not None
        return parsed

    assert reply(QuestionsReply) == QuestionsReply.model_validate({"questions": [question]})
    assert reply(QuestionsReply, "something else") == QuestionsReply(questions=[])
    assert reply(PlanReply) == PlanReply.model_validate(entry.dashboard)
    assert reply(EditsReply) == EditsReply.model_validate(entry.dashboard_edit)
    with pytest.raises(LLMUnavailable):
        reply(PlanReply, "something else")


def test_a_question_is_about_the_data_unless_the_entry_has_a_structure_answer():
    about = Entry(question="What is in film?", structure={"answer": "Films."})
    client = ReplayLLMClient([FILMS, about])

    data = client.complete(user(FILMS.question), budget=budget(), response_schema=StructureReply)
    tables = client.complete(user(about.question), budget=budget(), response_schema=StructureReply)

    assert data.parsed == StructureReply(about_structure=False)
    assert tables.parsed == StructureReply(about_structure=True, answer="Films.")

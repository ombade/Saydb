"""What a thread keeps of a result, and how it gets its title. No database."""

from datetime import UTC, datetime, timedelta

import pytest
from dbsay.types import Answer, Clarification, Refusal, SchemaAnswer, WriteProposal
from dbsay_api.connections.threads import DEFAULT_TITLE_LENGTH, Rename, default_title, turn_of
from pydantic import ValidationError

SECRET = "mary.smith@sakilacustomer.org"  # noqa: S105 - a value from a row, not a credential


def test_an_answer_keeps_its_sql_and_no_rows():
    answer = Answer(
        question="and their emails?",
        rewritten_question="What are the emails of the customers of store 1?",
        sql="select email from customer where store_id = 1",
        explanation="Reads customer.",
        columns=("email",),
        rows=((SECRET,),),
        truncated=False,
        trace_id="t1",
    )

    turn = turn_of(answer.question, answer.rewritten_question, answer, "t1")

    assert turn.question == "and their emails?"
    assert turn.standalone_question == "What are the emails of the customers of store 1?"
    assert (turn.outcome, turn.sql, turn.trace_id) == ("answer", answer.sql, "t1")
    assert SECRET not in turn.model_dump_json()


def test_a_write_proposal_keeps_its_request_and_no_sample_rows():
    proposal = WriteProposal(
        write_request_id="w1",
        sql="update customer set active = 0 where customer_id = 1",
        sql_hash="h",
        explanation="Deactivates one customer.",
        affected_rows=1,
        sample_rows=({"email": SECRET},),
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
        trace_id="t1",
    )

    turn = turn_of("Deactivate customer 1", None, proposal, "t1")

    assert (turn.outcome, turn.write_request_id) == ("write_proposal", "w1")
    assert turn.standalone_question == "Deactivate customer 1"
    assert SECRET not in turn.model_dump_json()


def test_a_clarification_keeps_what_was_asked_back():
    asked = Clarification(
        question="How many rentals did the store have?",
        clarifying_question="Which store do you mean?",
        options=("Store 1", "Store 2"),
        reason="incomplete",
        trace_id="t1",
    )

    turn = turn_of(asked.question, asked.question, asked, "t1")

    assert (turn.outcome, turn.reason, turn.sql) == ("clarification", "incomplete", None)
    assert turn.clarifying_question == "Which store do you mean?"
    assert turn.options == ["Store 1", "Store 2"]


def test_values_sampled_from_a_column_are_not_copied_into_the_thread():
    asked = Clarification(
        question="How many films are rated PG13?",
        clarifying_question="No rows match, and film.rating is never 'PG13'. Which value?",
        options=("G", "PG", "PG-13"),
        reason="logical_warning",
        sql="select count(*) from film where rating = 'PG13'",
        trace_id="t1",
    )

    turn = turn_of(asked.question, asked.question, asked, "t1")

    assert turn.options == []
    assert turn.sql == asked.sql


def test_an_answer_about_the_schema_keeps_its_text_and_tables():
    about = SchemaAnswer(
        question="what is in film?",
        rewritten_question="What is in the film table?",
        text="Films for rent.",
        tables=("public.film",),
        follow_ups=("How many films are there?",),
        trace_id="t1",
    )

    turn = turn_of(about.question, about.rewritten_question, about, "t1")

    assert (turn.outcome, turn.sql, turn.text) == ("schema_answer", None, "Films for rent.")
    assert (turn.tables, turn.options) == (["public.film"], ["How many films are there?"])


def test_a_refusal_keeps_its_reason():
    refusal = Refusal(question="What is the weather?", reason="No weather data.", trace_id="t1")

    turn = turn_of(refusal.question, refusal.question, refusal, "t1")

    assert (turn.outcome, turn.reason) == ("refusal", "No weather data.")


@pytest.mark.parametrize(
    ("question", "title"),
    [
        ("How many films?", "How many films?"),
        ("  How many\n\tfilms\x00? ", "How many films ?"),
        (" \n ", "Untitled conversation"),
        ("x" * 100, "x" * (DEFAULT_TITLE_LENGTH - 1) + "…"),
    ],
)
def test_the_title_is_the_question_on_one_line(question: str, title: str):
    assert default_title(question) == title


def test_a_long_title_is_cut_at_a_word():
    title = default_title("How many rentals did each store have " * 5)

    assert title == (
        "How many rentals did each store have How many rentals did each store have How…"
    )
    assert len(title) <= DEFAULT_TITLE_LENGTH


def test_a_new_title_can_not_be_blank_or_too_long():
    assert Rename(title="  Sales\n2005 ").title == "Sales 2005"
    for title in ("", " \n", "x" * 201):
        with pytest.raises(ValidationError):
            Rename(title=title)

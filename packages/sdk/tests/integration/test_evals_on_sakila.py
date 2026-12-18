"""The eval harness on MySQL. There are no variants, so only the base data is compared."""

import pytest
from dbsay.adapters.sql.mysql import MySQLSource
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.ingestion.pipeline import ingest
from dbsay.store.sqlite import SqliteStateStore
from proto.config import load_settings
from proto.db import connect_mysql
from proto.evals import run
from proto.evals.dataset import load_dataset
from proto.evals.models import Answer, Ask
from proto.evals.systems import SystemOptions, load_system

pytestmark = pytest.mark.integration


def test_gold_scores_100_percent():
    dataset = load_dataset("sakila")
    report = run(load_system("gold", SystemOptions(dataset)).ask, dataset, k=0)
    assert [(r.id, r.reason) for r in report.results if not r.passed] == []


def test_wrong_and_refused_answers_fail():
    answers = {"sk-003": "select count(*) + 1 from film", "sk-008": "select sleep(1)"}

    def system(request: Ask) -> Answer:
        return Answer(sql=answers.get(request.id, "select 1 from film where 1 = 0"))

    report = run(system, load_dataset("sakila"), k=0, limit=3)
    assert [result.passed for result in report.results] == [False, False, False]


def test_variants_are_refused():
    with pytest.raises(ValueError, match="k=0"):
        run(lambda _: Answer(sql="select 1"), load_dataset("sakila"), k=1)


def test_sakila_can_be_ingested():
    connection = connect_mysql(load_settings())
    store = SqliteStateStore(None)
    report = ingest(MySQLSource(connection, ["sakila"]), store, FakeEmbedder(), "sakila")
    connection.close()
    tables = {str(table.ref): table for table in store.tables(report.version_id)}
    assert "sakila.rental" in tables
    assert report.declared > 20
    ratings = next(c for c in tables["sakila.film"].columns if c.name == "rating")
    assert ratings.distinct_values is not None
    assert "PG-13" in ratings.distinct_values

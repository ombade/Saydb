import pytest
from dbsay.config import RetrievalConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.models import Chunk, ColumnRecord, Relationship, TableRecord, TableRef
from dbsay.retrieval.hybrid import Retriever, keywords
from dbsay.store.sqlite import SqliteStateStore

pytestmark = pytest.mark.unit

TABLES = {
    "customer": "people with an account",
    "rental": "discs taken home by a customer",
    "inventory": "copies on the shelf",
    "film": "titles and their length",
    "payroll": "salary of each employee",
}
LINKS = [("rental", "customer"), ("rental", "inventory"), ("inventory", "film")]


def ref(name: str) -> TableRef:
    return TableRef(schema="public", name=name)


def retriever(**config: object) -> Retriever:
    store = SqliteStateStore(None)
    version = store.create_version("shop")
    store.save_tables(
        version,
        [
            TableRecord(
                ref=ref(name),
                kind="table",
                columns=(ColumnRecord(name="id", data_type="integer", nullable=False),),
                struct_hash=name,
            )
            for name in TABLES
        ],
    )
    chunks = [
        Chunk(id=name, kind="table", ref=f"public.{name}", text=f"Table: {name}\n{text}")
        for name, text in TABLES.items()
    ]
    embedder = FakeEmbedder()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    store.save_chunks(version, chunks, vectors, "fake")
    store.save_relationships(
        version,
        [
            Relationship(
                source=ref(source),
                source_columns=(f"{target}_id",),
                target=ref(target),
                target_columns=("id",),
                kind="declared",
            )
            for source, target in LINKS
        ],
    )
    return Retriever(store, version, embedder, RetrievalConfig(**config))  # type: ignore[arg-type]


def names(tables: tuple[TableRecord, ...]) -> list[str]:
    return [table.ref.name for table in tables]


def test_best_match_comes_first():
    found = retriever(top_k_tables=1).retrieve("salary per employee")
    assert names(found.seeds) == ["payroll"]


def test_a_table_between_two_matches_moves_up():
    question = "account, film length and salary"
    plain = retriever(link_spread=0, methods=("keyword",)).retrieve(question).scores
    spread = retriever(methods=("keyword",)).retrieve(question).scores
    assert "public.inventory" not in plain
    assert spread["public.inventory"] > spread["public.payroll"]


def test_a_match_without_links_keeps_its_place():
    question = "salary per employee"
    assert names(retriever(top_k_tables=1, keep_best=0).retrieve(question).seeds) != ["payroll"]
    assert names(retriever(top_k_tables=1, keep_best=1).retrieve(question).seeds) == ["payroll"]


def test_bridges_connect_what_was_found():
    found = retriever(top_k_tables=2, methods=("keyword",)).retrieve("account and film length")
    assert set(names(found.seeds)) == {"customer", "film"}
    assert names(found.bridges) == ["inventory", "rental"]
    assert len(found.relationships) == 3


def test_a_hidden_table_leaves_no_trace():
    allowed = frozenset(ref(name) for name in TABLES if name != "payroll")
    found = retriever(top_k_tables=2).retrieve("payroll salary of each employee", allowed)
    assert "payroll" not in names(found.tables)
    assert "public.payroll" not in found.scores
    without_rental = allowed - {ref("rental")}
    found = retriever(top_k_tables=2, methods=("keyword",)).retrieve(
        "account and film length", without_rental
    )
    assert names(found.bridges) == []


def test_hidden_tables_do_not_use_up_the_candidates():
    allowed = frozenset({ref("film")})
    found = retriever(candidates_per_method=1).retrieve("salary of each employee", allowed)
    assert names(found.tables) == ["film"]


@pytest.mark.parametrize("question", ["all the Rentals", "rental?", "RENTALS by month"])
def test_a_table_named_in_the_question_wins(question: str):
    found = retriever(top_k_tables=1, methods=("vector",)).retrieve(question)
    assert names(found.seeds) == ["rental"]


def test_keywords():
    assert keywords("How many films do we have?") == "films"
    assert keywords("how many") == "how many"

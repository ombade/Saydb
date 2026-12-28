"""Rules for guessing undeclared foreign keys (LLD 8.4), with counts supplied by a fake reader."""

from collections.abc import Mapping

import pytest
from dbsay.ingestion.relationships import (
    UNCHECKED_RATIO,
    declared_relationships,
    embedded_relationships,
    infer_relationships,
)
from dbsay.models import ForeignKey, IndexRecord, RawColumn, RawTable, Relationship, TableRef

pytestmark = pytest.mark.unit


def ref(name: str) -> TableRef:
    schema, table = name.split(".")
    return TableRef(schema=schema, name=table)


def table(name: str, columns: dict[str, str], key: tuple[str, ...] = (), **fields) -> RawTable:
    return RawTable(
        ref=ref(name),
        kind=fields.pop("kind", "table"),
        columns=tuple(RawColumn(name=n, data_type=t, nullable=True) for n, t in columns.items()),
        primary_key=key,
        **fields,
    )


def entity(name: str, key: str = "id", key_type: str = "integer") -> RawTable:
    return table(name, {key: key_type}, (key,))


class FakeReader:
    """Gives the stated share of matching values per target, or no evidence for None."""

    def __init__(self, shares: Mapping[str, float | None] | None = None) -> None:
        self.shares = shares or {}
        self.asked: list[str] = []

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        self.asked.append(str(target))
        share = self.shares.get(str(target), 1.0)
        return (0, 0) if share is None else (100, round(share * 100))


def infer(tables: list[RawTable], shares: Mapping[str, float | None] | None = None):
    return infer_relationships(tables, FakeReader(shares))


def links(found: list[Relationship]) -> list[tuple[str, str, float]]:
    return [(r.source_columns[0], str(r.target), r.confidence) for r in found]


@pytest.mark.parametrize(
    ("column", "target"),
    [
        ("film_id", "film"),
        ("film_fk", "films"),
        ("film_key", "films"),
        ("filmid", "films"),
        ("filmId", "Films"),
        ("FilmID", "film"),
        ("FILM_ID", "film"),
        ("tax_id", "taxes"),
        ("category_id", "categories"),
        ("film_category_id", "film_categories"),
        ("film_categoryid", "FilmCategories"),
    ],
)
def test_column_name_finds_its_table(column: str, target: str):
    tables = [table("public.x", {column: "integer"}), entity(f"public.{target}")]
    assert links(infer(tables)) == [(column, f"public.{target}", 1.0)]


@pytest.mark.parametrize(
    "column", ["film", "id", "film_id_count", "film_name", "_id", "created_by"]
)
def test_other_names_match_nothing(column: str):
    tables = [table("public.x", {column: "integer"}), entity("public.films")]
    assert infer(tables) == []


def test_table_prefix_scores_lower_than_the_full_name():
    prefixed = entity("public.tbl_customers")
    child = table("public.orders", {"customer_id": "integer"})
    assert links(infer([child, prefixed])) == [("customer_id", "public.tbl_customers", 0.75)]
    assert links(infer([child, prefixed, entity("public.customer")])) == [
        ("customer_id", "public.customer", 1.0)
    ]


def test_column_named_like_another_tables_key():
    child = table("public.stock", {"sku": "text"})
    assert links(infer([child, entity("public.products", "sku", "character varying(20)")])) == [
        ("sku", "public.products", 0.75)
    ]


def test_own_key_is_never_a_candidate_but_part_of_one_is():
    actor = entity("public.actor", "actor_id")
    copy = entity("sandbox.actor", "actor_id")
    film_actor = table(
        "public.film_actor", {"actor_id": "integer", "film_id": "integer"}, ("actor_id", "film_id")
    )
    (found,) = infer([actor, copy, film_actor])
    assert (found.source.name, str(found.target)) == ("film_actor", "public.actor")
    assert found.cardinality == "many_to_one"


def test_a_table_does_not_point_at_itself():
    assert infer([table("public.films", {"id": "integer", "film_id": "integer"}, ("id",))]) == []


def test_targets_need_a_single_column_key():
    child = table("public.x", {"film_id": "integer"})
    assert infer([child, table("public.films", {"id": "integer"})]) == []
    two = table("public.films", {"id": "integer", "year": "integer"}, ("id", "year"))
    assert infer([child, two]) == []


@pytest.mark.parametrize(
    ("column_type", "key_type", "fits"),
    [
        ("integer", "bigint", True),
        ("smallint unsigned", "int(10) unsigned", True),
        ("uuid", "uuid", True),
        ("character varying(36)", "text", True),
        ("binary(16)", "binary(16)", True),
        ("integer", "uuid", False),
        ("text", "integer", False),
        ("interval", "integer", False),
        ("integer[]", "integer", False),
    ],
)
def test_types_must_be_compatible(column_type: str, key_type: str, fits: bool):
    tables = [
        table("public.x", {"film_id": column_type}),
        entity("public.films", key_type=key_type),
    ]
    assert bool(infer(tables)) is fits


def test_confidence_is_name_score_times_overlap():
    tables = [table("public.x", {"film_id": "integer"}), entity("public.films")]
    assert links(infer(tables, {"public.films": 0.8})) == [("film_id", "public.films", 0.8)]
    assert len(infer(tables, {"public.films": 0.6})) == 1
    assert infer(tables, {"public.films": 0.59}) == []


def test_same_schema_wins_when_the_values_fit_both():
    child = table("crm.deals", {"customer_id": "integer"})
    tables = [entity("public.customer"), child, entity("crm.customers")]
    assert links(infer(tables)) == [("customer_id", "crm.customers", 1.0)]


def test_overlap_can_overrule_the_schema():
    child = table("crm.deals", {"customer_id": "integer"})
    tables = [entity("crm.customers"), child, entity("public.customer")]
    assert links(infer(tables, {"crm.customers": 0.5})) == [("customer_id", "public.customer", 0.9)]


def test_a_tie_gives_nothing():
    child = table("support.tickets", {"customer_id": "integer"})
    tables = [entity("crm.customers"), child, entity("public.customer")]
    assert infer(tables) == []
    assert infer_relationships(tables, None) == []


def test_targets_that_can_no_longer_win_are_not_checked():
    child = table("public.x", {"film_id": "integer"})
    reader = FakeReader()
    infer_relationships([child, entity("public.old_films"), entity("public.films")], reader)
    assert reader.asked == ["public.films"]


def test_without_evidence_only_a_full_name_match_is_kept():
    child = table("public.x", {"film_id": "integer"})
    unknown = {"public.films": None, "public.old_films": None, "crm.films": None}
    assert links(infer([child, entity("public.films")], unknown)) == [
        ("film_id", "public.films", UNCHECKED_RATIO)
    ]
    assert len(infer([child, entity("crm.films")], unknown)) == 1
    assert infer([child, entity("public.old_films")], unknown) == []


def test_huge_tables_are_judged_by_name_alone():
    child = table("public.x", {"film_id": "integer"}, row_estimate=1_000)
    reader = FakeReader({"public.films": 0.0})
    (found,) = infer_relationships([child, entity("public.films")], reader, max_checked_rows=999)
    assert found.confidence == UNCHECKED_RATIO
    assert reader.asked == []


def test_views_are_skipped():
    view = table("public.film_list", {"film_id": "integer"}, kind="view")
    assert infer([view, entity("public.films")]) == []


def test_unique_column_makes_it_one_to_one():
    index = IndexRecord(name="u", columns=("film_id",), unique=True)
    child = table("public.x", {"film_id": "integer"}, indexes=(index,))
    (found,) = infer([child, entity("public.films")])
    assert found.cardinality == "one_to_one"
    assert (found.kind, found.confirmed) == ("inferred", None)


def test_declared_keys_are_converted_and_not_guessed_again():
    key = ForeignKey(columns=("film_id",), target=ref("public.movies"), target_columns=("id",))
    child = table("public.x", {"film_id": "integer"}, foreign_keys=(key,))
    tables = [child, entity("public.films"), entity("public.movies")]
    assert infer(tables) == []
    assert declared_relationships(tables) == [
        Relationship(
            source=ref("public.x"),
            source_columns=("film_id",),
            target=ref("public.movies"),
            target_columns=("id",),
            kind="declared",
            confidence=1.0,
            confirmed=None,
            cardinality="many_to_one",
        )
    ]


def test_declared_key_to_an_unreadable_table_is_left_out():
    key = ForeignKey(columns=("film_id",), target=ref("secret.films"), target_columns=("id",))
    child = table("public.x", {"film_id": "integer"}, foreign_keys=(key,))
    tables = [child, entity("public.films")]
    assert declared_relationships(tables) == []
    assert infer(tables) == []


def test_composite_key_is_one_to_one_when_it_contains_a_unique_key():
    key = ForeignKey(columns=("a", "b"), target=ref("public.y"), target_columns=("a", "b"))
    target = table("public.y", {"a": "integer", "b": "integer"}, ("a", "b"))
    columns = {"a": "integer", "b": "integer", "c": "integer"}
    for primary_key, expected in [(("a",), "one_to_one"), (("a", "b", "c"), "many_to_one")]:
        source = table("public.x", columns, primary_key, foreign_keys=(key,))
        (found,) = declared_relationships([source, target])
        assert found.cardinality == expected


def collection(name: str, fields: dict[str, str], key_type: str = "objectId") -> RawTable:
    return table(name, {"_id": key_type, **fields}, ("_id",), kind="collection")


@pytest.mark.parametrize(
    "path", ["product_id", "productId", "items[].product_id", "meta.product_id", "product_ids[]"]
)
def test_the_last_name_in_a_mongodb_path_finds_its_collection(path: str):
    orders = collection("shop.orders", {path: "string"})
    products = collection("shop.products", {}, "string")
    assert links(infer([orders, products])) == [(path, "shop.products", 1.0)]


def test_a_dot_in_a_sql_column_is_not_a_path():
    assert infer([table("p.rental", {"a.film_id": "integer"}), entity("p.film")]) == []


def test_object_ids_find_a_collection_that_the_name_does_not():
    reviews = collection("shop.reviews", {"userId": "objectId"})
    others = [collection("shop.orders", {}), collection("shop.customers", {})]
    found = infer([reviews, *others], {"shop.orders": 0.0, "shop.customers": 1.0})
    assert links(found) == [("userId", "shop.customers", 0.9)]


def test_values_alone_are_not_enough_for_numbers_and_texts():
    """Small numbers are in every collection that counts its ids from 1."""
    reviews = collection("shop.reviews", {"campaign_id": "int", "session_id": "string"})
    others = [collection("shop.suppliers", {}, "int"), collection("shop.products", {}, "string")]
    assert infer([reviews, *others]) == []


def test_a_field_without_values_is_not_compared_with_every_collection():
    reader = FakeReader({"shop.a": None, "shop.b": None})
    reviews = collection("shop.reviews", {"userId": "objectId"})
    others = [collection("shop.a", {}), collection("shop.b", {})]
    assert infer_relationships([reviews, *others], reader) == []
    assert reader.asked == ["shop.a"]


def test_the_number_of_comparisons_by_value_is_limited(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("dbsay.ingestion.relationships.MAX_VALUES_ONLY_CHECKS", 3)
    fields = {"userId": "objectId", "authorId": "objectId"}
    reader = FakeReader({"shop.a": 0.0, "shop.b": 0.0})
    tables = [
        collection("shop.reviews", fields),
        collection("shop.a", {}),
        collection("shop.b", {}),
    ]
    infer_relationships(tables, reader)
    assert reader.asked == ["shop.a", "shop.b", "shop.a"]


def test_a_dbref_can_point_at_ids_of_any_type():
    tickets = collection("shop.tickets", {"customer": "dbRef"})
    found = infer([tickets, collection("shop.customers", {}, "string")])
    assert links(found) == [("customer", "shop.customers", 0.9)]


def test_no_reference_leaves_its_mongodb_database():
    orders = collection("shop.orders", {"product_id": "objectId"})
    assert infer([orders, collection("stock.products", {})]) == []


def test_sub_documents_are_embedded_edges():
    fields = {"items": "array", "items[]": "object", "items[].sku": "string", "address": "object"}
    found = embedded_relationships([collection("shop.orders", fields), entity("p.film")])
    assert [(link.target_columns, link.cardinality) for link in found] == [
        (("items[]",), "one_to_many"),
        (("address",), "one_to_one"),
    ]
    assert {(link.kind, link.source == link.target) for link in found} == {("embedded", True)}

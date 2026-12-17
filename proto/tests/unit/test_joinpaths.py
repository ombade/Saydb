"""Join paths on small graphs (LLD 9.4)."""

import random

import pytest
from proto.guard.models import TableRef
from proto.ingest.models import Relationship
from proto.retrieval.joinpaths import JoinPaths, find_join_paths

pytestmark = pytest.mark.unit


def ref(name: str) -> TableRef:
    return TableRef(schema="public", name=name)


def link(source: str, target: str, column: str | None = None, **fields) -> Relationship:
    return Relationship(
        source=ref(source),
        source_columns=(column or f"{target}_id",),
        target=ref(target),
        target_columns=("id",),
        kind=fields.pop("kind", "declared"),
        **fields,
    )


def find(links: list[Relationship], *seeds: str, **options) -> JoinPaths:
    return find_join_paths(links, [ref(seed) for seed in seeds], **options)


def bridges(paths: JoinPaths) -> list[str]:
    return [table.name for table in paths.bridges]


def joins(paths: JoinPaths) -> list[tuple[str, str]]:
    return [(used.source.name, used.target.name) for used in paths.relationships]


PAGILA = [
    link("film_actor", "actor"),
    link("film_actor", "film"),
    link("inventory", "film"),
    link("rental", "inventory"),
    link("rental", "customer"),
    link("payment", "rental"),
    link("payment", "customer"),
]
# A hundred tables that all have a user_id.
HUB = [link(f"log_{number}", "users") for number in range(100)]


def test_bridge_connects_two_seeds():
    paths = find(PAGILA, "actor", "film")
    assert bridges(paths) == ["film_actor"]
    assert joins(paths) == [("film_actor", "actor"), ("film_actor", "film")]


def test_longer_path():
    assert bridges(find(PAGILA, "customer", "film")) == ["inventory", "rental"]


def test_direct_link_adds_nothing():
    paths = find(PAGILA, "payment", "customer")
    assert bridges(paths) == []
    assert joins(paths) == [("payment", "customer")]


def test_hub_is_not_added_when_a_direct_path_exists():
    links = [
        *HUB,
        link("orders", "users"),
        link("invoices", "users"),
        link("invoices", "orders", kind="inferred", confidence=0.7),
    ]
    paths = find(links, "orders", "invoices")
    assert bridges(paths) == []
    assert joins(paths) == [("invoices", "orders")]


def test_longer_path_beats_the_hub_only_because_of_the_penalty():
    links = [
        *HUB,
        link("orders", "users"),
        link("invoices", "users"),
        link("shipments", "orders"),
        link("shipment_lines", "shipments"),
        link("shipment_lines", "invoices"),
    ]
    assert bridges(find(links, "orders", "invoices")) == [
        "shipment_lines",
        "shipments",
    ]
    assert bridges(find(links, "orders", "invoices", hub_penalty=0.0)) == ["users"]


def test_hub_is_added_when_nothing_else_connects_the_seeds():
    links = [*HUB, link("orders", "users"), link("invoices", "users")]
    assert bridges(find(links, "orders", "invoices")) == ["users"]


def test_hub_that_is_a_seed_is_used_freely():
    links = [
        *HUB,
        link("orders", "users"),
        link("invoices", "users"),
        link("order_lines", "orders"),
        link("order_lines", "invoices"),
    ]
    paths = find(links, "orders", "invoices", "users")
    assert bridges(paths) == []
    assert joins(paths) == [("invoices", "users"), ("orders", "users")]


def test_disconnected_seeds_stay_apart():
    links = [*PAGILA, link("employees", "departments")]
    paths = find(links, "actor", "film", "employees", "departments", "unrelated")
    assert bridges(paths) == ["film_actor"]
    assert joins(paths) == [
        ("film_actor", "actor"),
        ("employees", "departments"),
        ("film_actor", "film"),
    ]


@pytest.mark.parametrize("seeds", [(), ("film",), ("film", "film"), ("unknown", "film")])
def test_nothing_to_connect(seeds: tuple[str, ...]):
    assert find(PAGILA, *seeds) == JoinPaths(bridges=(), relationships=())


def test_cap_keeps_the_cheapest_paths_whole():
    seeds = "actor", "film", "customer"
    assert bridges(find(PAGILA, *seeds)) == ["film_actor", "inventory", "rental"]
    for cap in (1, 2):  # two would fit half of the path to customer
        paths = find(PAGILA, *seeds, max_bridge_tables=cap)
        assert bridges(paths) == ["film_actor"]
        assert joins(paths) == [("film_actor", "actor"), ("film_actor", "film")]
    assert bridges(find(PAGILA, *seeds, max_bridge_tables=0)) == []


def test_cap_of_zero_keeps_direct_links():
    paths = find(PAGILA, "payment", "customer", "film", max_bridge_tables=0)
    assert joins(paths) == [("payment", "customer")]


def test_declared_then_confirmed_then_inferred():
    def through(name: str, **fields) -> list[Relationship]:
        return [link(name, "a", **fields), link(name, "b", **fields)]

    inferred = through("guessed", kind="inferred", confidence=0.9)
    confirmed = through("sure", kind="inferred", confidence=0.7, confirmed=True)
    declared = through("z_declared")
    assert bridges(find([*inferred, *confirmed, *declared], "a", "b")) == ["z_declared"]
    assert bridges(find([*inferred, *confirmed], "a", "b")) == ["sure"]
    assert bridges(find(inferred, "a", "b")) == ["guessed"]


def test_rejected_guess_is_never_used():
    links = [link("orders", "users", kind="inferred", confidence=0.9, confirmed=False)]
    assert joins(find(links, "orders", "users")) == []


def test_every_link_between_two_joined_tables_is_listed():
    links = [link("film", "language", "original_language_id"), link("film", "language")]
    columns = [used.source_columns for used in find(links, "film", "language").relationships]
    assert columns == [("language_id",), ("original_language_id",)]


def test_order_of_the_input_does_not_matter():
    # Four equally good bridges between each pair of seeds.
    seeds = ["a", "b", "c", "d"]
    links = [link(f"bridge_{n}", seed) for n in range(4) for seed in seeds]
    expected = find(links, *seeds)
    assert len(expected.relationships) >= 3
    shuffle = random.Random(7).shuffle  # noqa: S311
    for _ in range(20):
        shuffle(links)
        shuffle(seeds)
        assert find(links, *seeds) == expected

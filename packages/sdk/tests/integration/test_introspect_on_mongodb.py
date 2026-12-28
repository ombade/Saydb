"""Schema inference on the local shop, against the generator's ground truth."""

import json
from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from dbsay.adapters.mongodb.adapter import MongoDBAdapter
from dbsay.adapters.mongodb.inference import FieldMap, infer_fields
from dbsay.adapters.mongodb.introspect import MongoValueReader, introspect_mongodb
from dbsay.adapters.mongodb.overlaps import MongoOverlapReader
from dbsay.config import EgressConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import REPO_ROOT, load_settings
from dbsay.ingestion.hashing import structural_hash
from dbsay.ingestion.pipeline import ingest
from dbsay.ingestion.relationships import infer_relationships
from dbsay.ingestion.sampling import profile_columns
from dbsay.models import RawTable, TableRef
from dbsay.security.egress_mongodb import open_mongodb, resolve_and_check_mongodb
from dbsay.store.sqlite import SqliteStateStore

pytestmark = pytest.mark.integration

SHOP = (
    "customers",
    "orders",
    "page_views",
    "products",
    "reviews",
    "stores",
    "suppliers",
    "tickets",
)


@pytest.fixture(scope="module")
def adapter() -> MongoDBAdapter:
    settings = load_settings()
    port = settings.ports["mongo"]
    config = EgressConfig(allow_cidrs=("127.0.0.0/8",), allowed_ports=(port,), require_tls=False)
    dsn = (
        f"mongodb://dbsay_read:{settings.passwords['read']}@127.0.0.1:{port}/shop?authSource=admin"
    )
    target = resolve_and_check_mongodb(dsn, config)
    return MongoDBAdapter(target.database, partial(open_mongodb, target, config))


@pytest.fixture(scope="module")
def client(adapter: MongoDBAdapter) -> Iterator[Any]:
    with adapter._read() as client:
        yield client


@pytest.fixture(scope="module")
def tables(client: Any) -> dict[str, RawTable]:
    return {table.ref.name: table for table in introspect_mongodb(client, ["shop"])}


@pytest.fixture(scope="module")
def truth() -> dict[str, Any]:
    file = Path(REPO_ROOT) / "infra/sample-data/shop/generated/ground_truth.json"
    result: dict[str, Any] = json.loads(file.read_text())
    return result


@pytest.mark.parametrize("name", SHOP)
def test_a_sample_finds_every_path_and_type(client: Any, truth: dict[str, Any], name: str):
    """Presence is an estimate: 1,000 random documents are within 7 points of the real share."""
    expected = truth["collections"][name]
    found: FieldMap = infer_fields(client["shop"][name].aggregate([{"$sample": {"size": 1000}}]))
    assert set(found.fields) == set(expected["fields"])
    for path, field in expected["fields"].items():
        assert set(found.fields[path].types) == set(field["types"]), path
        share = field["documents"] / expected["documents"]
        assert found.presence(path) == pytest.approx(share, abs=0.07), path


def test_kinds_keys_and_counts(tables: dict[str, RawTable], truth: dict[str, Any]):
    assert set(tables) == {*SHOP, "open_tickets"}
    assert tables["orders"].kind == "collection"
    assert tables["orders"].primary_key == ("_id",)
    assert (tables["page_views"].kind, tables["page_views"].primary_key) == ("timeseries", ())
    assert (tables["open_tickets"].kind, tables["open_tickets"].row_estimate) == ("view", None)
    for name in ("orders", "customers", "suppliers"):
        assert tables[name].row_estimate == truth["collections"][name]["documents"]


def test_indexes(tables: dict[str, RawTable]):
    assert tables["orders"].is_unique("number")
    assert not tables["orders"].is_unique("customer_id")
    assert {index.columns for index in tables["orders"].indexes} == {
        ("customer_id",),
        ("number",),
        ("placed_at",),
    }
    variants = next(index for index in tables["products"].indexes if "sku" in index.name)
    assert (variants.columns, variants.unique) == (("variants[].sku",), False)


def test_the_validator_gives_types_comments_and_required_fields(tables: dict[str, RawTable]):
    columns = {column.name: column for column in tables["suppliers"].columns}
    assert columns["name"].comment == "Trading name"
    assert not columns["tax_id"].nullable
    assert columns["contact.email"].nullable
    assert all(column.nullable for column in tables["orders"].columns if column.name != "_id")


def test_a_second_look_gives_the_same_structure(client: Any, tables: dict[str, RawTable]):
    """Or every scan would describe the collections again, and pay for it."""
    for table in introspect_mongodb(client, ["shop"]):
        assert structural_hash(table) == structural_hash(tables[table.ref.name]), table.ref


def test_values_are_read_for_harmless_fields_only(client: Any, tables: dict[str, RawTable]):
    reader = MongoValueReader(client)
    orders = profile_columns(tables["orders"], reader)
    status = orders["status"].distinct
    assert status is not None
    assert status.values == ("cancelled", "delivered", "paid", "placed", "shipped")
    assert status.complete
    codes = orders["items[].discounts[].code"].distinct
    assert codes is not None
    assert codes.values == ("BULK", "SPRING", "STAFF")
    assert orders["placed_at"].distinct is None  # two types, so no list of texts
    assert orders["shipping.address.street"].pii == "likely"
    assert orders["payment.card_last4"].pii == "likely"

    customers = profile_columns(tables["customers"], reader)
    personal = {name for name, profile in customers.items() if profile.pii != "none"}
    assert {"email", "phone", "name", "name.first", "name.last", "address.city"} <= personal
    assert all(customers[name].distinct is None for name in personal)
    tier = customers["loyalty.tier"].distinct
    assert tier is not None
    assert tier.values == ("bronze", "gold", "silver")
    # Written by people, so it can hold anything, however few values there are.
    tickets = profile_columns(tables["tickets"], reader)
    assert tickets["messages[].text"].distinct is None


def test_a_value_reader_counts_what_it_read(client: Any):
    reader = MongoValueReader(client)
    ref = TableRef(schema="shop", name="customers")
    values, read = reader.distinct_values(ref, "tags[]", 26, 100)
    assert (sorted(values), read) == (["newsletter", "student", "vip", "wholesale"], 100)
    assert len(reader.first_values(ref, "tags[]", 7)) == 7


def test_ingestion_runs_on_mongodb(adapter: MongoDBAdapter, tmp_path: Path):
    """The whole of ingestion, without a model. A second run has nothing new to embed."""
    store = SqliteStateStore(tmp_path / "state.sqlite")
    for expected_new in (True, False):
        with adapter.source() as source:
            report = ingest(source, store, FakeEmbedder(), "shop")
        assert (report.failed, report.problems) == (0, ())
        assert (report.embedded > 0) == expected_new
    stored = {table.ref.name: table for table in store.tables(report.version_id)}
    items = {column.name: column for column in stored["orders"].columns}
    assert items["store_id"].presence == pytest.approx(0.35, abs=0.07)
    store.close()


def test_references_match_the_ground_truth(
    client: Any, tables: dict[str, RawTable], truth: dict[str, Any]
):
    """Precision and recall over the 10 real references and the 5 fields that only look like one."""
    found = infer_relationships(list(tables.values()), MongoOverlapReader(client))
    inferred = {(link.source.name, link.source_columns[0], link.target.name) for link in found}
    expected = {(each["source"], each["path"], each["target"]) for each in truth["references"]}
    assert inferred == expected
    assert all(link.target_columns == ("_id",) for link in found)
    assert min(link.confidence for link in found) >= 0.9


@pytest.mark.parametrize(
    ("source", "path", "target", "share"),
    [
        ("tickets", "customer", "customers", 1.0),
        ("tickets", "customer", "orders", 0.0),  # the DBRef names customers
        ("orders", "customer_id", "customers", 1.0),
        ("orders", "customer_id", "tickets", 0.0),
        ("orders", "items[].product_id", "products", 1.0),
        ("reviews", "campaign_id", "stores", 0.0),
    ],
)
def test_overlap_counts(client: Any, source: str, path: str, target: str, share: float):
    names = (TableRef(schema="shop", name=source), TableRef(schema="shop", name=target))
    checked, matched = MongoOverlapReader(client).count_overlap(names[0], path, names[1], "_id")
    assert checked > 10
    assert matched / checked == share

"""Reading connectionStatus. The real roles are in tests/integration/test_adapter_on_mongodb.py."""

from typing import Any

import pytest
from dbsay.adapters.mongodb.privileges import check_mongodb, mongodb_fix_script, unsafe_privileges

pytestmark = pytest.mark.unit

SHOP = {"db": "shop", "collection": ""}


@pytest.mark.parametrize(
    ("resource", "actions", "expected"),
    [
        (SHOP, ["find", "listCollections", "collStats"], ()),
        ({"cluster": True}, ["listDatabases"], ()),
        ({"db": "", "collection": ""}, ["find"], ()),
        (SHOP, ["find", "insert"], ("has insert on shop.*",)),
        (
            SHOP,
            ["createIndex", "drop", "a", "update"],
            ("has update, a, createIndex, ... on shop.*",),
        ),
        ({"cluster": True}, ["shutdown"], ("has shutdown on the server",)),
        ({"db": "shop", "collection": "orders"}, ["remove"], ("has remove on shop.orders",)),
        (SHOP, ["somethingNew"], ("has somethingNew on shop.*",)),
        ({"system_buckets": "x"}, ["insert"], ("has insert on another kind of resource",)),
        (
            {"db": "admin", "collection": "system.users"},
            ["find"],
            ("can read the server's logins (find on admin.system.users)",),
        ),
        (
            {"anyResource": True},
            ["anyAction"],
            ("has anyAction on everything",),
        ),
        (
            {"anyResource": True},
            ["find"],
            ("can read the server's logins (find on everything)",),
        ),
    ],
)
def test_unsafe_privileges(resource: dict[str, object], actions: list[str], expected: object):
    assert unsafe_privileges([{"resource": resource, "actions": actions}]) == expected


def test_the_same_place_is_reported_once():
    grants = [{"resource": SHOP, "actions": [name]} for name in ("insert", "update")]
    assert unsafe_privileges(grants) == ("has insert, update on shop.*",)


def test_fix_script_quotes_names_and_leaves_out_system_databases():
    script = mongodb_fix_script(["shop", 'a"b', "admin"])
    assert '{ role: "read", db: "shop" }' in script
    assert r'db: "a\"b"' in script
    assert 'db: "admin"' not in script
    assert "passwordPrompt()" in script


def test_a_server_without_logins_is_unsafe():
    class Client:
        admin: Any = None

        def command(self, name: str, **options: Any) -> dict[str, Any]:
            return {"authInfo": {"authenticatedUsers": [], "authenticatedUserPrivileges": []}}

    client: Any = Client()
    client.admin = client
    report = check_mongodb(client, ["shop"])
    assert not report.safe
    assert "the server may let anyone do anything" in report.reasons[0]

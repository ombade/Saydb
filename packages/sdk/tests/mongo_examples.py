"""The made-up collections that the MongoDB notes and patterns use."""

from datetime import UTC, datetime, timedelta
from typing import Any

from dbsay.guard import GuardContext
from dbsay.guard.fanout import KeyFacts
from dbsay.models import RawColumn, RawTable, TableRef

DATABASE = "dbsay_tool_examples"
COLLECTIONS = {
    "customers": {"_id": "int", "name": "string", "country": "string", "signed_up_at": "date"},
    "orders": {
        "_id": "int",
        "customer_id": "int",
        "status": "string",
        "placed_at": "date",
        "shipped_at": "date",
        "shipping_fee": "double",
        "items": "array",
        "items[]": "object",
        "items[].product_id": "int",
        "items[].quantity": "int",
        "items[].unit_price": "double",
    },
    "products": {"_id": "int", "name": "string", "category": "string", "price": "double"},
    "employees": {"_id": "int", "name": "string", "manager_id": "int"},
}


def example_context() -> GuardContext:
    tables = [
        RawTable(
            ref=TableRef(schema=DATABASE, name=name),
            kind="collection",
            columns=tuple(
                RawColumn(name=path, data_type=data_type, nullable=path != "_id")
                for path, data_type in fields.items()
            ),
            primary_key=("_id",),
        )
        for name, fields in COLLECTIONS.items()
    ]
    return GuardContext(
        {t.ref: {column.name: column.data_type for column in t.columns} for t in tables},
        default_schema=DATABASE,
        dialect="mongodb",
        key_facts=KeyFacts.from_tables(tables),
    )


def example_documents() -> dict[str, list[dict[str, Any]]]:
    """Small and fixed. The last customer has no order, and a third of the orders isn't shipped."""
    start = datetime(2022, 2, 20, 9, 30, tzinfo=UTC)
    orders = []
    for number in range(120):
        placed = start + timedelta(hours=37 * number)
        order: dict[str, Any] = {
            "_id": number,
            "customer_id": number % 9,
            "status": "shipped" if number % 3 else "open",
            "placed_at": placed,
            "shipping_fee": 2.5 + number % 4,
            "items": [
                {"product_id": (number + i) % 12, "quantity": i + 1, "unit_price": 1.5 + i * 2}
                for i in range(number % 4 + 1)
            ],
        }
        if number % 3:
            order["shipped_at"] = placed + timedelta(hours=20 + number)
        orders.append(order)
    names = ["Maya", "Ivan", "Mario", "Lena", "Omar", "Ada", "Noor", "Tom", "Eva", "Zoe"]
    return {
        "customers": [
            {
                "_id": n,
                "name": name,
                "country": "Canada" if n % 2 else "India",
                "signed_up_at": start,
            }
            for n, name in enumerate(names)
        ],
        "orders": orders,
        "products": [
            {"_id": n, "name": f"Product {n}", "category": "ABC"[n % 3], "price": 1.255 * (n + 1)}
            for n in range(12)
        ],
        "employees": [
            {"_id": n, "name": name, **({"manager_id": (n - 1) // 2} if n else {})}
            for n, name in enumerate(names[:7])
        ],
    }

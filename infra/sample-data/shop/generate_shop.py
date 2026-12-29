"""Generate the MongoDB sample: an online shop, with a ground-truth file of its shape.

The output depends only on SEED and the lists below: running this twice gives identical files.
Writes one <collection>.jsonl per collection (MongoDB Extended JSON) and ground_truth.json into
generated/ (or the folder given as argv[1]).

Real collections are untidy, so some of this data is untidy on purpose: optional fields, one field
with two types, a second naming style for references, and ids that point outside the database.
"""

import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

SEED = 20261228
Document = dict[str, Any]

CUSTOMERS = 1200
PRODUCTS = 300
SUPPLIERS = 25
STORES = 12
ORDERS = 4000
REVIEWS = 2500
TICKETS = 600
PAGE_VIEWS = 5000

START = datetime(2024, 1, 1, tzinfo=UTC)
DAYS = 730

FIRST = ["Asha", "Ben", "Chloe", "Dev", "Elena", "Farid", "Grace", "Hugo", "Ines", "Jonas"]
LAST = ["Kapoor", "Lewis", "Moreau", "Nakamura", "Okafor", "Patel", "Quinn", "Rossi", "Silva"]
CITIES = {
    "Pune": "India",
    "Lyon": "France",
    "Leeds": "United Kingdom",
    "Austin": "United States",
    "Osaka": "Japan",
}
MATERIALS = ["oak", "steel", "linen", "wool", "glass", "clay"]
OPINIONS = ["Good", "Poor", "Fine"]
COLOURS = ["red", "green", "blue", "black", "white"]
ITEMS = {
    "furniture": ["chair", "table", "shelf", "desk"],
    "kitchen": ["pan", "bowl", "kettle", "knife"],
    "clothing": ["shirt", "scarf", "jacket", "hat"],
    "electronics": ["lamp", "speaker", "charger", "radio"],
}

# Every real reference: (collection, path, target collection). All of them point at `_id`.
REFERENCES = [
    ("products", "supplier_id", "suppliers"),
    ("orders", "customer_id", "customers"),
    ("orders", "store_id", "stores"),
    ("orders", "items[].product_id", "products"),
    ("reviews", "userId", "customers"),
    ("reviews", "productId", "products"),
    ("tickets", "customer", "customers"),  # a DBRef
    ("tickets", "order_id", "orders"),
    ("page_views", "meta.product_id", "products"),
    ("page_views", "customer_id", "customers"),
]
# Fields named like references that hold ids from some outside system.
OUTSIDE_IDS = [
    ("suppliers", "tax_id"),
    ("orders", "shipping.tracking_id"),
    ("orders", "payment.transaction_id"),
    ("reviews", "campaign_id"),
    ("page_views", "session_id"),
]
# 10-collections.js creates these. The integration tests compare this list with the server.
KINDS = {"page_views": "timeseries"}
VIEWS = {"open_tickets": "tickets"}
INDEXES = {
    "customers": [{"fields": ["email"], "unique": True}],
    "products": [
        {"fields": ["category"], "unique": False},
        {"fields": ["variants.sku"], "unique": True},
    ],
    "orders": [
        {"fields": ["customer_id"], "unique": False},
        {"fields": ["number"], "unique": True},
        {"fields": ["placed_at"], "unique": False},
    ],
}
VALIDATED = ["suppliers"]


def decimal(value: Decimal) -> Document:
    return {"$numberDecimal": f"{value:.2f}"}


def date(moment: datetime) -> Document:
    return {"$date": moment.strftime("%Y-%m-%dT%H:%M:%SZ")}


class Shop:
    def __init__(self, seed: int = SEED) -> None:
        self.random = random.Random(seed)
        self.prices: dict[str, Decimal] = {}
        self.collections: dict[str, list[Document]] = {}

    def build(self) -> dict[str, list[Document]]:
        made = self.collections
        made["suppliers"] = [self.supplier(number) for number in range(1, SUPPLIERS + 1)]
        made["stores"] = [self.store(number) for number in range(1, STORES + 1)]
        made["products"] = [self.product(number) for number in range(1, PRODUCTS + 1)]
        made["customers"] = [self.customer(number) for number in range(1, CUSTOMERS + 1)]
        made["orders"] = [self.order(number) for number in range(1, ORDERS + 1)]
        made["reviews"] = [self.review() for _ in range(REVIEWS)]
        made["tickets"] = [self.ticket() for _ in range(TICKETS)]
        made["page_views"] = [self.page_view() for _ in range(PAGE_VIEWS)]
        return made

    # Small helpers

    def chance(self, share: float) -> bool:
        return self.random.random() < share

    def moment(self) -> datetime:
        return START + timedelta(seconds=self.random.randrange(DAYS * 86_400))

    def object_id(self, moment: datetime) -> Document:
        """An ObjectId starts with its creation time in seconds, as the drivers make them."""
        return {"$oid": f"{int(moment.timestamp()):08x}{self.random.getrandbits(64):016x}"}

    def id_of(self, collection: str) -> Any:  # noqa: ANN401 - each collection has its own id type
        return self.random.choice(self.collections[collection])["_id"]

    def address(self) -> Document:
        city = self.random.choice(list(CITIES))
        return {
            "street": f"{self.random.randint(1, 200)} {self.random.choice(LAST)} Street",
            "city": city,
            "country": CITIES[city],
        }

    # Collections

    def supplier(self, number: int) -> Document:
        """The one collection with a JSON Schema validator. Its ids are integers."""
        made: Document = {
            "_id": number,
            "name": f"{self.random.choice(LAST)} & {self.random.choice(LAST)} {number}",
            "country": self.random.choice(list(CITIES.values())),
            "tax_id": self.random.randint(5_000_000, 9_000_000),
            "active": self.chance(0.8),
        }
        if self.chance(0.6):
            made["contact"] = {
                "name": f"{self.random.choice(FIRST)} {self.random.choice(LAST)}",
                "email": f"supplier{number}@example.com",
            }
        return made

    def store(self, number: int) -> Document:
        city = list(CITIES)[number % len(CITIES)]
        return {
            "_id": f"{city[:3].upper()}-{number:02d}",
            "name": f"{city} {number}",
            "city": city,
            "location": {
                "type": "Point",
                "coordinates": [
                    self.random.randint(-17_000, 17_000) / 100 + 0.001,
                    self.random.randint(-8_000, 8_000) / 100 + 0.001,
                ],
            },
            "opened_at": date(self.moment()),
        }

    def product(self, number: int) -> Document:
        category = self.random.choice(list(ITEMS))
        sku = f"{category[:3].upper()}-{number:04d}"
        price = Decimal(self.random.randint(500, 40_000)) / 100
        self.prices[sku] = price
        made: Document = {
            "_id": sku,
            "name": f"{self.random.choice(MATERIALS)} {self.random.choice(ITEMS[category])}",
            "category": category,
            "price": decimal(price),
            "supplier_id": self.id_of("suppliers"),
            "variants": [
                {
                    "sku": f"{sku}-{colour}",
                    "colour": colour,
                    "stock": self.random.randint(0, 80),
                }
                for colour in self.random.sample(COLOURS, self.random.randint(1, 4))
            ],
            # What there is to say about a product depends on its category.
            "attributes": self.attributes(category),
            # An old import wrote the weight as text.
            "weight": f"{self.random.randint(1, 30)} kg"
            if self.chance(0.15)
            else self.random.randint(1, 30),
        }
        if self.chance(0.1):
            made["discontinued_at"] = date(self.moment())
        return made

    def attributes(self, category: str) -> Document:
        if category == "electronics":
            return {"voltage": self.random.choice([110, 230]), "wireless": self.chance(0.5)}
        if category == "clothing":
            return {"size": self.random.choice(["S", "M", "L"]), "washable": self.chance(0.7)}
        return {"material": self.random.choice(MATERIALS), "width_cm": self.random.randint(5, 200)}

    def customer(self, number: int) -> Document:
        joined = self.moment()
        first, last = self.random.choice(FIRST), self.random.choice(LAST)
        made: Document = {
            "_id": self.object_id(joined),
            "name": {"first": first, "last": last},
            "email": f"{first.lower()}.{last.lower()}{number}@example.com",
            "address": self.address(),
            "tags": self.random.sample(["newsletter", "vip", "wholesale", "student"], k=2)
            if self.chance(0.5)
            else [],
            "created_at": date(joined),
            # Present but null, which isn't the same as absent.
            "last_login_at": None if self.chance(0.2) else date(self.moment()),
        }
        if self.chance(0.7):
            made["phone"] = f"+1-202-555-{self.random.randint(100, 199):04d}"
        if self.chance(0.4):
            made["loyalty"] = {
                "tier": self.random.choice(["bronze", "silver", "gold"]),
                "points": self.random.randint(0, 5000),
            }
        return made

    def order(self, number: int) -> Document:
        placed = self.moment()
        items = [self.item() for _ in range(self.random.randint(1, 5))]
        status = self.random.choice(["placed", "paid", "shipped", "delivered", "cancelled"])
        made: Document = {
            "_id": self.object_id(placed),
            "number": number,
            "customer_id": self.id_of("customers"),
            "status": status,
            # Orders copied from the old system kept the date as text.
            "placed_at": placed.strftime("%Y-%m-%d") if self.chance(0.08) else date(placed),
            "items": items,
            # The sum over items, so unwinding them and adding this up counts it several times.
            "total": decimal(sum((self.line_total(item) for item in items), Decimal(0))),
            "payment": {
                "method": self.random.choice(["card", "bank_transfer", "cash"]),
                "transaction_id": f"tx_{self.random.getrandbits(48):012x}",
            },
        }
        if made["payment"]["method"] == "card":
            made["payment"]["card_last4"] = f"{self.random.randint(0, 9999):04d}"
        if self.chance(0.35):
            made["store_id"] = self.id_of("stores")  # sold in a shop, not online
        if status in ("shipped", "delivered"):
            made["shipping"] = {
                "address": self.address(),
                "carrier": self.random.choice(["DHL", "UPS", "FedEx"]),
                "tracking_id": self.random.randint(5_000_000, 9_000_000),
                "shipped_at": date(placed + timedelta(days=self.random.randint(1, 5))),
            }
        return made

    def item(self) -> Document:
        product = self.id_of("products")
        price = self.prices[product]
        made: Document = {
            "product_id": product,
            "quantity": self.random.randint(1, 4),
            "unit_price": decimal(price),
        }
        if self.chance(0.2):
            made["discounts"] = [
                {"code": code, "amount": decimal(Decimal(self.random.randint(50, 200)) / 100)}
                for code in self.random.sample(
                    ["SPRING", "STAFF", "BULK"], self.random.randint(1, 2)
                )
            ]
        return made

    @staticmethod
    def line_total(item: Document) -> Decimal:
        price = Decimal(item["unit_price"]["$numberDecimal"])
        off = sum(
            (Decimal(each["amount"]["$numberDecimal"]) for each in item.get("discounts", [])),
            Decimal(0),
        )
        return price * int(item["quantity"]) - off

    def review(self) -> Document:
        """Written by another team: camelCase names, and no index on either reference."""
        written = self.moment()
        rating = self.random.randint(1, 5)
        made: Document = {
            "_id": self.object_id(written),
            "userId": self.id_of("customers"),
            "productId": self.id_of("products"),
            "rating": str(rating) if self.chance(0.1) else rating,
            "text": f"{self.random.choice(OPINIONS)} {self.random.choice(MATERIALS)}",
            "createdAt": date(written),
        }
        if self.chance(0.25):
            made["campaign_id"] = self.random.randint(5_000_000, 9_000_000)
        return made

    def ticket(self) -> Document:
        opened = self.moment()
        made: Document = {
            "_id": self.object_id(opened),
            "customer": {"$ref": "customers", "$id": self.id_of("customers")},
            "subject": self.random.choice(["late delivery", "wrong item", "refund", "question"]),
            "status": self.random.choice(["open", "pending", "closed"]),
            "opened_at": date(opened),
            "messages": [
                {
                    "from": self.random.choice(["customer", "agent"]),
                    "sent_at": date(opened + timedelta(hours=hour)),
                    "text": self.random.choice(["Any news?", "We are looking into it.", "Thanks."]),
                }
                for hour in range(self.random.randint(1, 6))
            ],
        }
        if self.chance(0.65):
            made["order_id"] = self.id_of("orders")
        return made

    def page_view(self) -> Document:
        """A time-series document: `at` is its time field and `meta` its meta field."""
        seen = self.moment()
        product = self.id_of("products")
        made: Document = {
            "_id": self.object_id(seen),
            "at": date(seen),
            "meta": {"product_id": product, "device": self.random.choice(["phone", "desktop"])},
            "session_id": f"s_{self.random.getrandbits(40):010x}",
            "duration_ms": self.random.randint(200, 90_000),
        }
        if self.chance(0.45):
            made["customer_id"] = self.id_of("customers")
        return made


# Ground truth

WRAPPED = {"$oid": "objectId", "$date": "date", "$numberDecimal": "decimal", "$ref": "dbRef"}
PLAIN: dict[type, str] = {
    bool: "bool",
    int: "int",
    float: "double",
    str: "string",
    type(None): "null",
}


def type_of(value: object) -> str:
    """The name MongoDB's $type gives, except that a DBRef is `dbRef` and not `object`."""
    if isinstance(value, dict):
        return WRAPPED.get(next(iter(value), ""), "object")
    return "array" if isinstance(value, list) else PLAIN[type(value)]


def paths(value: Document, prefix: str = "") -> Iterator[tuple[str, str]]:
    """Every (path, type) in a document. `items[].sku` is a field of the elements of `items`."""
    for name, child in value.items():
        yield from _path(f"{prefix}{name}", child)


def _path(path: str, value: object) -> Iterator[tuple[str, str]]:
    kind = type_of(value)
    yield path, kind
    if kind == "object" and isinstance(value, dict):
        yield from paths(value, f"{path}.")
    elif isinstance(value, list):
        for element in value:
            yield from _path(f"{path}[]", element)


def field_map(documents: list[Document]) -> dict[str, dict[str, Any]]:
    """For each path, how many documents have it, and how many have it with each type."""
    present: Counter[str] = Counter()
    types: dict[str, Counter[str]] = defaultdict(Counter)
    for document in documents:
        found = set(paths(document))
        present.update({path for path, _ in found})
        for path, kind in found:
            types[path][kind] += 1
    return {
        path: {"documents": present[path], "types": dict(sorted(types[path].items()))}
        for path in sorted(present)
    }


def ground_truth(collections: dict[str, list[Document]]) -> Document:
    return {
        "seed": SEED,
        "collections": {
            name: {
                "kind": KINDS.get(name, "collection"),
                "documents": len(documents),
                "validated": name in VALIDATED,
                "indexes": INDEXES.get(name, []),
                "fields": field_map(documents),
            }
            for name, documents in collections.items()
        },
        "views": VIEWS,
        "references": [
            {"source": source, "path": path, "target": target, "target_path": "_id"}
            for source, path, target in REFERENCES
        ],
        "not_references": [{"source": source, "path": path} for source, path in OUTSIDE_IDS],
    }


def generate(out: Path) -> None:
    collections = Shop().build()
    out.mkdir(parents=True, exist_ok=True)
    for name, documents in collections.items():
        lines = "".join(json.dumps(document) + "\n" for document in documents)
        (out / f"{name}.jsonl").write_text(lines, encoding="utf-8")
    truth = json.dumps(ground_truth(collections), indent=1) + "\n"
    (out / "ground_truth.json").write_text(truth, encoding="utf-8")


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "generated")

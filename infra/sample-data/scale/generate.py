"""Generate about 850 distractor tables around Pagila, with a ground-truth file of relationships.

The output depends only on SEED and the lists below: running this twice gives identical files.
Writes schema.sql, data.sql and ground_truth.json into generated/ (or the folder given as argv[1]).
"""

import json
import random
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 20261216
UNDECLARED_SHARE = 0.30
ENTITY_ROWS = 30
CHILD_ROWS = 40
LOOKUP_ROWS = 5
USER_ROWS = 200
IDS_PER_TABLE = 1000

# Several names clash with Pagila on purpose (customers, payments, stores, film_*, rentals, staff),
# so retrieval has to tell them apart.
ENTITIES: dict[str, list[str]] = {
    "hr": [
        "department", "employee", "staff_member", "position", "salary_band", "leave_request",
        "timesheet", "shift", "training_course", "enrollment", "performance_review", "goal",
        "job_opening", "candidate", "interview", "offer", "benefit_plan", "dependent",
        "disciplinary_case", "exit_survey",
    ],
    "crm": [
        "account", "customer", "contact", "lead", "opportunity", "pipeline", "deal", "territory",
        "sales_rep", "quote", "contract", "meeting", "call", "customer_segment", "partner",
        "referral", "loyalty_member", "customer_address", "household", "renewal",
    ],
    "inventory": [
        "warehouse", "store", "bin_location", "product", "product_category", "stock_item", "order",
        "order_item", "supplier", "purchase_order", "shipment", "carrier", "return_request",
        "stock_count", "transfer", "equipment_rental", "barcode", "reorder_rule", "damage_report",
        "film_print",
    ],
    "billing": [
        "billing_customer", "invoice", "invoice_line", "payment", "payment_method", "refund",
        "credit_note", "subscription", "price_plan", "coupon", "tax_rate", "currency", "payout",
        "dispute", "dunning_run", "ledger_account", "ledger_entry", "revenue_schedule",
        "statement", "late_fee",
    ],
    "logs": [
        "service", "host", "deployment", "api_request", "error_event", "audit_event",
        "login_attempt", "job_run", "queue", "worker", "metric", "alert_rule", "incident",
        "feature_flag", "webhook", "email_delivery", "cache_region", "backup", "certificate",
        "search_query",
    ],
    "marketing": [
        "campaign", "audience", "email_template", "newsletter", "landing_page", "ad_group",
        "advert", "keyword", "channel", "event", "event_booking", "survey", "survey_response",
        "promotion", "film_promotion", "actor_endorsement", "social_post", "influencer",
        "brand_asset", "experiment",
    ],
    "support": [
        "ticket", "ticket_reply", "queue_rule", "support_agent", "support_team", "macro",
        "knowledge_article", "article_category", "chat_session", "chat_message",
        "satisfaction_rating", "escalation", "sla_policy", "holiday", "phone_call",
        "product_fault", "warranty", "repair", "replacement", "rental_complaint",
    ],
}  # fmt: skip

# For each domain: one lookup table the entity points at, then four tables that point at the entity.
COMPANIONS: dict[str, tuple[str, list[str]]] = {
    "hr": ("status", ["note", "document", "approval", "change"]),
    "crm": ("stage", ["note", "activity", "tag", "import"]),
    "inventory": ("type", ["adjustment", "photo", "movement", "label"]),
    "billing": ("status", ["adjustment", "export", "reminder", "revision"]),
    "logs": ("severity", ["daily_rollup", "sample", "annotation", "archive"]),
    "marketing": ("type", ["variant", "metric", "cost", "approval"]),
    "support": ("priority", ["comment", "attachment", "transition", "watcher"]),
}

# These schemas name primary keys "<table>_id"; the others use plain "id".
LONG_PK_SCHEMAS = {"hr", "billing", "logs"}
UUID_PK_TABLES = {"crm.leads", "billing.payment_methods", "logs.api_requests", "support.tickets"}

# Real links between entities, as child -> parents.
LINKS: dict[str, list[str]] = {
    "hr.employees": ["hr.departments", "hr.positions"],
    "hr.positions": ["hr.salary_bands"],
    "hr.leave_requests": ["hr.employees"],
    "hr.timesheets": ["hr.employees", "hr.shifts"],
    "hr.enrollments": ["hr.employees", "hr.training_courses"],
    "hr.performance_reviews": ["hr.employees"],
    "hr.goals": ["hr.employees"],
    "hr.job_openings": ["hr.departments", "hr.positions"],
    "hr.interviews": ["hr.candidates", "hr.job_openings"],
    "hr.offers": ["hr.candidates"],
    "hr.dependents": ["hr.employees"],
    "hr.staff_members": ["inventory.stores"],
    "crm.customers": ["crm.accounts", "crm.customer_segments"],
    "crm.contacts": ["crm.accounts"],
    "crm.opportunities": ["crm.accounts", "crm.pipelines"],
    "crm.deals": ["crm.opportunities", "crm.sales_reps"],
    "crm.sales_reps": ["crm.territories"],
    "crm.quotes": ["crm.opportunities"],
    "crm.contracts": ["crm.accounts"],
    "crm.meetings": ["crm.contacts"],
    "crm.calls": ["crm.contacts", "crm.leads"],
    "crm.customer_addresses": ["crm.customers"],
    "crm.loyalty_members": ["crm.customers"],
    "crm.renewals": ["crm.contracts"],
    "inventory.bin_locations": ["inventory.warehouses"],
    "inventory.products": ["inventory.product_categories", "inventory.suppliers"],
    "inventory.stock_items": ["inventory.products", "inventory.stores"],
    "inventory.orders": ["crm.customers", "inventory.stores"],
    "inventory.order_items": ["inventory.orders", "inventory.products"],
    "inventory.purchase_orders": ["inventory.suppliers", "inventory.warehouses"],
    "inventory.shipments": ["inventory.orders", "inventory.carriers"],
    "inventory.return_requests": ["inventory.orders"],
    "inventory.transfers": ["inventory.warehouses"],
    "inventory.equipment_rentals": ["crm.customers", "inventory.products"],
    "inventory.reorder_rules": ["inventory.products"],
    "billing.billing_customers": ["crm.accounts"],
    "billing.invoices": ["billing.billing_customers", "billing.currencies"],
    "billing.invoice_lines": ["billing.invoices", "inventory.products"],
    "billing.payments": ["billing.invoices", "billing.payment_methods"],
    "billing.refunds": ["billing.payments"],
    "billing.credit_notes": ["billing.invoices"],
    "billing.subscriptions": ["billing.billing_customers", "billing.price_plans"],
    "billing.disputes": ["billing.payments"],
    "billing.ledger_entries": ["billing.ledger_accounts"],
    "billing.revenue_schedules": ["billing.subscriptions"],
    "billing.late_fees": ["billing.invoices"],
    "logs.deployments": ["logs.services", "logs.hosts"],
    "logs.api_requests": ["logs.services"],
    "logs.error_events": ["logs.services", "logs.deployments"],
    "logs.job_runs": ["logs.workers", "logs.queues"],
    "logs.incidents": ["logs.services", "logs.alert_rules"],
    "logs.alert_rules": ["logs.metrics"],
    "logs.certificates": ["logs.hosts"],
    "marketing.ad_groups": ["marketing.campaigns"],
    "marketing.adverts": ["marketing.ad_groups"],
    "marketing.keywords": ["marketing.ad_groups"],
    "marketing.newsletters": ["marketing.email_templates", "marketing.audiences"],
    "marketing.landing_pages": ["marketing.campaigns"],
    "marketing.event_bookings": ["marketing.events"],
    "marketing.survey_responses": ["marketing.surveys"],
    "marketing.promotions": ["marketing.campaigns"],
    "marketing.social_posts": ["marketing.channels", "marketing.influencers"],
    "support.tickets": ["crm.customers", "support.support_teams"],
    "support.ticket_replies": ["support.tickets", "support.support_agents"],
    "support.support_agents": ["support.support_teams"],
    "support.knowledge_articles": ["support.article_categories"],
    "support.chat_sessions": ["support.support_agents"],
    "support.chat_messages": ["support.chat_sessions"],
    "support.escalations": ["support.tickets", "support.sla_policies"],
    "support.repairs": ["support.warranties"],
    "support.warranties": ["inventory.products"],
}

# Columns that look like foreign keys but hold ids from some outside system.
DECOYS: dict[str, str] = {
    "crm.leads": "campaign_id",
    "crm.calls": "queue_id",
    "billing.payouts": "account_id",
    "billing.coupons": "promotion_id",
    "logs.webhooks": "subscription_id",
    "logs.email_deliveries": "newsletter_id",
    "logs.audit_events": "ticket_id",
    "marketing.audiences": "segment_id",
    "marketing.experiments": "service_id",
    "support.phone_calls": "contact_id",
    "support.satisfaction_ratings": "survey_id",
    "inventory.barcodes": "shipment_id",
}

ATTRIBUTES: dict[str, list[tuple[str, str]]] = {
    "hr": [
        ("full_name", "name"), ("hired_on", "date"), ("annual_salary", "money"),
        ("employment_kind", "full_time|part_time|contractor"), ("office", "city"),
        ("is_manager", "boolean"), ("headcount", "integer"), ("effective_on", "date"),
        ("score", "integer"), ("hours", "decimal"), ("title", "label"),
    ],
    "crm": [
        ("name", "label"), ("email", "email"), ("phone", "phone"), ("city", "city"),
        ("country", "country"), ("source", "web|referral|event|cold_call"), ("amount", "money"),
        ("expected_close_on", "date"), ("is_active", "boolean"), ("probability", "decimal"),
        ("last_contacted_at", "timestamp"),
    ],
    "inventory": [
        ("name", "label"), ("sku", "code"), ("quantity", "integer"), ("unit_cost", "money"),
        ("total_amount", "money"), ("received_at", "timestamp"), ("city", "city"),
        ("condition", "new|used|damaged"), ("weight_kg", "decimal"), ("is_discontinued", "boolean"),
        ("due_on", "date"),
    ],
    "billing": [
        ("reference", "code"), ("amount", "money"), ("tax_amount", "money"), ("issued_on", "date"),
        ("paid_at", "timestamp"), ("due_on", "date"), ("method", "card|bank_transfer|cash"),
        ("is_void", "boolean"), ("description", "label"), ("balance", "money"),
        ("period", "integer"),
    ],
    "logs": [
        ("name", "label"), ("recorded_at", "timestamp"), ("duration_ms", "integer"),
        ("level", "debug|info|warning|error"), ("region", "eu-west|us-east|ap-south"),
        ("message", "label"), ("payload_bytes", "integer"), ("succeeded", "boolean"),
        ("ip_address", "ip"), ("attempt", "integer"), ("cpu_share", "decimal"),
    ],
    "marketing": [
        ("title", "label"), ("starts_on", "date"), ("ends_on", "date"), ("budget", "money"),
        ("spend", "money"), ("clicks", "integer"), ("impressions", "integer"),
        ("language", "english|french|german|hindi"), ("is_live", "boolean"),
        ("conversion_rate", "decimal"), ("published_at", "timestamp"),
    ],
    "support": [
        ("subject", "label"), ("opened_at", "timestamp"), ("closed_at", "timestamp"),
        ("minutes_spent", "integer"), ("rating", "integer"), ("channel", "email|chat|phone"),
        ("is_resolved", "boolean"), ("body", "label"), ("customer_email", "email"),
        ("cost", "money"), ("due_on", "date"),
    ],
}  # fmt: skip

SQL_TYPES = {
    "name": "text", "label": "text", "code": "text", "city": "text", "country": "text",
    "email": "text", "phone": "text", "ip": "inet", "date": "date", "timestamp": "timestamptz",
    "money": "numeric(12,2)", "decimal": "numeric(8,3)", "integer": "integer", "boolean": "boolean",
}  # fmt: skip

# name, column count, prefixes of the generated metric columns
WIDE_TABLES: list[tuple[str, int, list[str]]] = [
    ("crm.customer_360", 300, ["orders", "visits", "tickets", "refunds", "emails", "calls"]),
    ("crm.account_scores", 120, ["deals", "meetings", "quotes", "renewals"]),
    ("hr.employee_snapshot", 90, ["hours", "leave", "training", "overtime"]),
    ("inventory.store_daily_facts", 180, ["sales", "returns", "footfall", "stock", "rentals"]),
    ("inventory.product_features", 140, ["views", "sales", "returns", "stockouts"]),
    ("billing.revenue_wide", 160, ["invoiced", "collected", "refunded", "overdue"]),
    ("logs.service_health", 200, ["requests", "errors", "latency", "restarts", "alerts"]),
    ("logs.session_facts", 75, ["clicks", "searches", "scrolls"]),
    ("marketing.campaign_attribution", 110, ["clicks", "opens", "signups", "purchases"]),
    ("support.agent_scorecard", 60, ["replies", "escalations", "ratings"]),
]
MEASURES = ["count", "total", "average", "max", "rank", "share"]
WINDOWS = ["1d", "7d", "14d", "30d", "60d", "90d", "180d", "365d", "ytd", "mtd", "qtd", "lifetime"]


@dataclass
class Column:
    name: str
    kind: str  # a key of SQL_TYPES, a "a|b|c" choice list, "pk", "ref" or "outside_id"
    target: str | None = None  # for "ref"


@dataclass
class Table:
    fq: str
    rows: int
    index: int  # gives each table its own id range, so value overlap means something
    columns: list[Column] = field(default_factory=list)

    @property
    def pk(self) -> str:
        return self.columns[0].name


def plural(noun: str) -> str:
    if noun.endswith("y") and noun[-2] not in "aeiou":
        return noun[:-1] + "ies"
    if noun.endswith(("s", "x", "ch", "sh")):
        return noun + "es"
    return noun + "s"


class Generator:
    def __init__(self, seed: int = SEED) -> None:
        self.random = random.Random(seed)
        self.tables: dict[str, Table] = {}
        self.singular: dict[str, str] = {}
        self.ids: dict[str, list[str]] = {}

    def build(self) -> None:
        self.add_core()
        for schema, nouns in ENTITIES.items():
            for noun in nouns:
                self.add_entity(schema, noun)
        for child, parents in LINKS.items():
            for parent in parents:
                self.add_reference(child, f"{self.singular[parent]}_id", parent)
        for fq, column in DECOYS.items():
            self.tables[fq].columns.append(Column(column, "outside_id"))
        self.add_order_copies()
        for fq, width, prefixes in WIDE_TABLES:
            self.add_wide(fq, width, prefixes)
        self.make_ids()

    def add_table(self, schema: str, noun: str, name: str, rows: int) -> Table:
        fq = f"{schema}.{name}"
        pk = f"{noun}_id" if schema in LONG_PK_SCHEMAS else "id"
        table = Table(fq, rows, len(self.tables), [Column(pk, "pk")])
        self.tables[fq] = table
        self.singular[fq] = noun
        return table

    def add_reference(self, child: str, column: str, parent: str) -> None:
        self.tables[child].columns.append(Column(column, "ref", parent))

    def add_core(self) -> None:
        users = self.add_table("core", "user", "users", USER_ROWS)
        users.columns += [
            Column("username", "code"),
            Column("email", "email"),
            Column("created_at", "timestamp"),
            Column("is_active", "boolean"),
        ]
        for noun in ("role", "permission", "setting", "session"):
            table = self.add_table("core", noun, plural(noun), ENTITY_ROWS)
            table.columns += [Column("name", "label"), Column("created_at", "timestamp")]
            self.add_reference(table.fq, "user_id", "core.users")

    def add_entity(self, schema: str, noun: str) -> None:
        lookup_noun, child_nouns = COMPANIONS[schema]
        lookup = self.add_table(
            schema, f"{noun}_{lookup_noun}", f"{noun}_{plural(lookup_noun)}", LOOKUP_ROWS
        )
        lookup.columns += [Column("name", "label"), Column("sort_order", "integer")]

        entity = self.add_table(schema, noun, plural(noun), ENTITY_ROWS)
        picked = self.random.sample(ATTRIBUTES[schema], self.random.randint(4, 8))
        entity.columns += [Column(name, kind) for name, kind in picked]
        entity.columns.append(Column("created_at", "timestamp"))
        self.add_reference(entity.fq, f"{noun}_{lookup_noun}_id", lookup.fq)
        # Most links to the hub table are easy to spot by name. "created_by" isn't.
        self.add_reference(
            entity.fq,
            self.random.choice(["user_id", "user_id", "user_id", "created_by"]),
            "core.users",
        )

        for child_noun in child_nouns:
            child = self.add_table(
                schema, f"{noun}_{child_noun}", f"{noun}_{plural(child_noun)}", CHILD_ROWS
            )
            name, kind = self.random.choice(ATTRIBUTES[schema])
            child.columns += [Column(name, kind), Column("recorded_at_utc", "timestamp")]
            self.add_reference(child.fq, f"{noun}_id", entity.fq)
            if self.random.random() < 0.3:
                self.add_reference(child.fq, "user_id", "core.users")

    def add_order_copies(self) -> None:
        """Near-duplicates of inventory.orders, the kind a migration leaves behind."""
        original = self.tables["inventory.orders"]
        for name, noun in (("order_archive", "order_archive"), ("orders_v2", "order_v2")):
            copy = self.add_table("inventory", noun, name, ENTITY_ROWS)
            copy.columns += original.columns[1:]
        self.tables["inventory.order_archive"].columns.append(Column("archived_at", "timestamp"))
        self.tables["inventory.orders_v2"].columns.append(Column("channel", "web|store|phone"))

    def add_wide(self, fq: str, width: int, prefixes: list[str]) -> None:
        schema, name = fq.split(".")
        table = self.add_table(schema, name, name, LOOKUP_ROWS)
        table.columns.append(Column("snapshot_on", "date"))
        names = [f"{p}_{m}_{w}" for p in prefixes for m in MEASURES for w in WINDOWS]
        picked = sorted(self.random.sample(names, width - len(table.columns)))
        table.columns += [Column(n, "decimal" if "_share_" in n else "integer") for n in picked]

    def make_ids(self) -> None:
        for table in self.tables.values():
            if table.fq in UUID_PK_TABLES:
                values = [
                    str(uuid.UUID(int=self.random.getrandbits(128), version=4))
                    for _ in range(table.rows)
                ]
            else:
                values = [str(table.index * IDS_PER_TABLE + n + 1) for n in range(table.rows)]
            self.ids[table.fq] = values

    def relationships(self) -> list[dict[str, object]]:
        found: list[dict[str, object]] = [
            {
                "source": table.fq,
                "source_columns": [column.name],
                "target": column.target,
                "target_columns": [self.tables[column.target].pk],
                "declared": True,
            }
            for table in self.tables.values()
            for column in table.columns
            if column.target
        ]
        for relationship in self.random.sample(found, round(len(found) * UNDECLARED_SHARE)):
            relationship["declared"] = False
        return found

    def sql_type(self, column: Column, fq: str) -> str:
        if column.kind in ("pk", "ref"):
            return "uuid" if (column.target or fq) in UUID_PK_TABLES else "integer"
        if column.kind == "outside_id":
            return "integer"
        return SQL_TYPES.get(column.kind, "text")

    def schema_sql(self, relationships: list[dict[str, object]]) -> str:
        lines = ["-- Generated by generate.py. Do not edit."]
        lines += [f"create schema {schema};" for schema in ["core", *ENTITIES]]
        for table in self.tables.values():
            columns = [
                f"  {c.name} {self.sql_type(c, table.fq)}"
                + (" primary key" if c.kind == "pk" else "")
                for c in table.columns
            ]
            lines.append(f"create table {table.fq} (\n" + ",\n".join(columns) + "\n);")
        lines.append("\\i /scale/data.sql")
        for r in relationships:
            if r["declared"]:
                source, target = r["source"], r["target"]
                source_column, target_column = r["source_columns"][0], r["target_columns"][0]  # type: ignore[index]
                lines.append(
                    f"alter table {source} add foreign key ({source_column})"
                    f" references {target} ({target_column});"
                )
        return "\n".join(lines) + "\n"

    def data_sql(self) -> str:
        lines = ["-- Generated by generate.py. Do not edit."]
        for table in self.tables.values():
            lines.append(
                f"copy {table.fq} ({', '.join(c.name for c in table.columns)}) from stdin;"
            )
            for row in range(table.rows):
                lines.append("\t".join(self.value(table, c, row) for c in table.columns))
            lines.append("\\.")
        return "\n".join(lines) + "\n"

    def value(self, table: Table, column: Column, row: int) -> str:
        pick = self.random
        if column.kind == "pk":
            return self.ids[table.fq][row]
        if column.target:
            return pick.choice(self.ids[column.target])
        if "|" in column.kind:
            return pick.choice(column.kind.split("|"))
        makers: dict[str, Callable[[], str]] = {
            "outside_id": lambda: str(pick.randint(5_000_000, 9_000_000)),
            "name": lambda: f"{pick.choice(FIRST)} {pick.choice(LAST)}",
            "label": lambda: f"{pick.choice(WORDS)} {pick.choice(WORDS)} {pick.randint(1, 99)}",
            "code": lambda: f"{pick.choice(WORDS)[:3].upper()}-{pick.randint(1000, 9999)}",
            "city": lambda: pick.choice(["Pune", "Lyon", "Leeds", "Austin", "Osaka"]),
            "country": lambda: pick.choice(["India", "France", "United Kingdom", "Japan"]),
            "email": lambda: f"{pick.choice(FIRST).lower()}{pick.randint(1, 999)}@example.com",
            "phone": lambda: f"+1-202-555-{pick.randint(100, 199):04d}",
            "ip": lambda: f"192.0.2.{pick.randint(1, 254)}",
            "date": lambda: (date(2022, 1, 1) + timedelta(days=pick.randint(0, 364))).isoformat(),
            "timestamp": lambda: (
                (datetime(2022, 1, 1) + timedelta(minutes=pick.randint(0, 525_000))).isoformat()
                + "Z"
            ),
            "money": lambda: f"{pick.randint(100, 500_000) / 100:.2f}",
            "decimal": lambda: f"{pick.random():.3f}",
            "integer": lambda: str(pick.randint(0, 500)),
            "boolean": lambda: pick.choice(["t", "f"]),
        }
        return makers[column.kind]()


FIRST = ["Asha", "Ben", "Chloe", "Dev", "Elena", "Farid", "Grace", "Hugo", "Ines", "Jonas"]
LAST = ["Kapoor", "Lewis", "Moreau", "Nakamura", "Okafor", "Patel", "Quinn", "Rossi", "Silva"]
WORDS = [
    "north",
    "amber",
    "delta",
    "harbor",
    "maple",
    "orbit",
    "pixel",
    "quartz",
    "river",
    "summit",
]


def generate(out: Path) -> None:
    generator = Generator()
    generator.build()
    relationships = generator.relationships()
    truth = {
        "seed": SEED,
        "relationships": relationships,
        "not_relationships": [{"source": fq, "column": column} for fq, column in DECOYS.items()],
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "schema.sql").write_text(generator.schema_sql(relationships), encoding="utf-8")
    (out / "data.sql").write_text(generator.data_sql(), encoding="utf-8")
    (out / "ground_truth.json").write_text(json.dumps(truth, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    generate(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "generated")

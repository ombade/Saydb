"""What else happens when rows of a table change: foreign key actions, triggers and rules.

These are fixed catalog queries written here, with values passed as parameters, like the ones in
ingest/introspect.py.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import psycopg

from proto.guard.models import TableRef

Event = Literal["insert", "update", "delete"]

TABLE_OID = """
select c.oid from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where n.nspname = %s and c.relname = %s
"""

# Changing a partitioned or inherited table also fires what is declared on its children.
FAMILY = """
with recursive family(oid) as (
  select %s::oid
  union
  select i.inhrelid from pg_catalog.pg_inherits i join family f on f.oid = i.inhparent
)
select array_agg(oid) from family
"""

# A parent constraint or trigger means this one is the copy Postgres made for a partition.
FOREIGN_KEYS = """
select c.conrelid, n.nspname, t.relname, c.confdeltype::text, c.confupdtype::text,
       array(select a.attname::text from unnest(c.conkey) with ordinality as k(attnum, position)
             join pg_catalog.pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum
             order by k.position),
       array(select a.attname::text from unnest(c.confkey) with ordinality as k(attnum, position)
             join pg_catalog.pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.attnum
             order by k.position)
from pg_catalog.pg_constraint c
join pg_catalog.pg_class t on t.oid = c.conrelid
join pg_catalog.pg_namespace n on n.oid = t.relnamespace
where c.contype = 'f' and c.confrelid = any(%s) and c.conparentid = 0
order by n.nspname, t.relname, c.conname
"""

TRIGGERS = """
select g.tgname, n.nspname, t.relname, g.tgtype::int
from pg_catalog.pg_trigger g
join pg_catalog.pg_class t on t.oid = g.tgrelid
join pg_catalog.pg_namespace n on n.oid = t.relnamespace
where g.tgrelid = any(%s) and not g.tgisinternal and g.tgparentid = 0 and g.tgenabled <> 'D'
order by n.nspname, t.relname, g.tgname
"""

RULES = """
select r.rulename, n.nspname, t.relname
from pg_catalog.pg_rewrite r
join pg_catalog.pg_class t on t.oid = r.ev_class
join pg_catalog.pg_namespace n on n.oid = t.relnamespace
where r.ev_class = any(%s) and r.ev_type = %s and r.ev_enabled <> 'D'
order by n.nspname, t.relname, r.rulename
"""

EVENT_BITS: dict[Event, int] = {"insert": 4, "delete": 8, "update": 16}  # pg_trigger.tgtype
RULE_EVENTS: dict[Event, str] = {"update": "2", "insert": "3", "delete": "4"}  # pg_rewrite.ev_type
BEFORE_BIT = 2

ACTIONS: dict[tuple[str, str], str] = {
    ("delete", "c"): "rows that point to a deleted row are deleted too",
    ("delete", "n"): "set to null in rows that point to a deleted row",
    ("delete", "d"): "set to its default in rows that point to a deleted row",
    ("update", "c"): "changed to match in rows that point to a changed row",
    ("update", "n"): "set to null in rows that point to a changed row",
    ("update", "d"): "set to its default in rows that point to a changed row",
}


@dataclass(frozen=True)
class SideEffects:
    cascades: tuple[str, ...]
    triggers: tuple[str, ...]


def find_side_effects(
    connection: psycopg.Connection, target: TableRef, event: Event, changed: Sequence[str] = ()
) -> SideEffects:
    """Follow the foreign keys from `target`, including cascades that cause further cascades.

    `changed` holds the columns an update sets; a key on other columns isn't affected. Disabled
    triggers are left out.
    """
    row = connection.execute(TABLE_OID, [target.schema_, target.name]).fetchone()
    if row is None:
        return SideEffects((), ())
    cascades: list[str] = []
    triggers: list[str] = []
    waiting: list[tuple[int, Event, frozenset[str]]] = [(row[0], event, frozenset(changed))]
    seen = set(waiting)
    while waiting:
        oid, event, columns = waiting.pop(0)
        family = (connection.execute(FAMILY, [oid]).fetchone() or ([],))[0]
        triggers += _triggers(connection, family, event)
        if event == "insert":
            continue
        for key in connection.execute(FOREIGN_KEYS, [family]).fetchall():
            child, schema, name, on_delete, on_update, source, referenced = key
            action = on_delete if event == "delete" else on_update
            if (event, action) not in ACTIONS:
                continue  # NO ACTION and RESTRICT stop the write, they don't change anything
            if event == "update" and columns.isdisjoint(referenced):
                continue
            table = TableRef(schema=schema, name=name)
            cascades.append(f"{table} ({', '.join(source)}): {ACTIONS[event, action]}")
            step: tuple[int, Event, frozenset[str]] = (child, "update", frozenset(source))
            if (event, action) == ("delete", "c"):
                step = (child, "delete", frozenset())
            if step not in seen:
                seen.add(step)
                waiting.append(step)
    return SideEffects(tuple(dict.fromkeys(cascades)), tuple(dict.fromkeys(triggers)))


def _triggers(connection: psycopg.Connection, family: list[int], event: Event) -> list[str]:
    found = []
    for name, schema, table, kind in connection.execute(TRIGGERS, [family]).fetchall():
        if kind & EVENT_BITS[event]:
            when = "before" if kind & BEFORE_BIT else "after"
            found.append(f"{name} on {schema}.{table} ({when} {event})")
    for name, schema, table in connection.execute(RULES, [family, RULE_EVENTS[event]]).fetchall():
        found.append(f"rule {name} on {schema}.{table} (on {event})")
    return found

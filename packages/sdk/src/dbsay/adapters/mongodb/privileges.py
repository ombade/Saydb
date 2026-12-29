"""Find out whether a MongoDB login can do more than read, and how to replace it if so.

The read-only user is the real safety boundary, as with SQL. This asks the server what the login
may do and never tries a write to see what happens.
"""

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from dbsay.adapters.sql.privileges import EXAMPLES, NEW_ROLE, PrivilegeReport

if TYPE_CHECKING:
    from pymongo import MongoClient

# What the built-in roles read and readAnyDatabase hold, and actions that only look at an index or
# a plan. An action that isn't here counts as unsafe, so one from a newer server does too.
READ_ACTIONS = frozenset(
    {
        "changeStream",
        "collStats",
        "dbHash",
        "dbStats",
        "find",
        "indexStats",
        "killCursors",
        "listCollections",
        "listDatabases",
        "listIndexes",
        "listSearchIndexes",
        # In the built-in read role since 9.0. It allows `rawData` on commands the user may run
        # anyway: a test on the local server shows that raw writes stay refused.
        "performRawDataOperations",
        "planCacheRead",
    }
)
SYSTEM_DATABASES = ("admin", "config", "local")


def check_mongodb(
    client: "MongoClient[dict[str, Any]]", databases: Sequence[str]
) -> PrivilegeReport:
    """Check the connected user. `databases` are the ones the fix script gives read access to."""
    status = client.admin.command("connectionStatus", showPrivileges=True)
    info = status["authInfo"]
    users = info["authenticatedUsers"]
    if not users:
        # Without a login the server either has none at all, or lets nobody do anything.
        reason = "is not a login: the server may let anyone do anything"
        return PrivilegeReport("(none)", (reason,), mongodb_fix_script(databases))
    reasons = unsafe_privileges(info["authenticatedUserPrivileges"])
    return PrivilegeReport(
        user=users[0]["user"],
        reasons=reasons,
        fix_script=mongodb_fix_script(databases) if reasons else None,
    )


def unsafe_privileges(privileges: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    """Say what is unsafe about the privileges, one reason for each place they apply to."""
    extra: dict[str, set[str]] = {}
    reasons = []
    for privilege in privileges:
        resource, actions = privilege["resource"], set(privilege["actions"])
        place = _place(resource)
        if actions - READ_ACTIONS:
            extra.setdefault(place, set()).update(actions - READ_ACTIONS)
        if "find" in actions and _holds_logins(resource):
            reasons.append(f"can read the server's logins (find on {place})")
    for place, names in sorted(extra.items()):
        # The ones that change data say the most, so they come first.
        ordered = sorted(names, key=lambda name: (name not in CHANGES, name))
        more = ", ..." if len(ordered) > EXAMPLES else ""
        reasons.append(f"has {', '.join(ordered[:EXAMPLES])}{more} on {place}")
    return tuple(dict.fromkeys(reasons))


CHANGES = {"insert", "update", "remove", "dropCollection", "dropDatabase", "anyAction"}


def _place(resource: Mapping[str, Any]) -> str:
    if resource.get("anyResource"):
        return "everything"
    if resource.get("cluster"):
        return "the server"
    if "db" not in resource:
        return "another kind of resource"
    database, collection = resource["db"], resource.get("collection", "")
    if not database:
        return f"{collection} in every database" if collection else "every database"
    return f"{database}.{collection or '*'}"


def _holds_logins(resource: Mapping[str, Any]) -> bool:
    """Users are in admin.system.users. A grant on a whole database leaves out system.*."""
    return bool(resource.get("anyResource")) or (
        resource.get("db") in ("admin", "") and resource.get("collection") == "system.users"
    )


def mongodb_fix_script(databases: Sequence[str], role: str = NEW_ROLE) -> str:
    """Return a mongosh script that creates a read-only user. It asks for the password."""
    names = [name for name in databases if name not in SYSTEM_DATABASES]
    roles = "".join(f'    {{ role: "read", db: {json.dumps(name)} }},\n' for name in names)
    return (
        "// Run in mongosh as an administrator, then use this user as the read credential,\n"
        "// with authSource=admin in the connection string.\n"
        'db.getSiblingDB("admin").createUser({\n'
        f"  user: {json.dumps(role)},\n"
        "  pwd: passwordPrompt(),\n"
        f"  roles: [\n{roles}  ],\n"
        "});\n"
    )

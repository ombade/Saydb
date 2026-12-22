"""People, tenants and memberships on the platform database."""

from dataclasses import dataclass
from uuid import uuid4

from dbsay.errors import NotFound
from dbsay.security.crypto import KeyProvider, new_data_key
from sqlalchemy import Engine, text

from dbsay_api.auth.github import GitHubUser
from dbsay_api.auth.tokens import Role
from dbsay_api.platform_db import tenant_transaction


@dataclass(frozen=True)
class Membership:
    tenant_id: str
    tenant_name: str
    role: Role


def sign_in(engine: Engine, keys: KeyProvider, person: GitHubUser) -> tuple[str, Membership]:
    """Find or create the person; on their first sign-in, create a tenant they administer.

    Returns their user id and the membership to start the session in: the oldest one.
    """
    user_id = _upsert_user(engine, person)
    memberships = memberships_of(engine, user_id)
    if memberships:
        return user_id, memberships[0]
    return user_id, _new_tenant(engine, keys, user_id, f"{person.login}'s workspace")


def memberships_of(engine: Engine, user_id: str) -> list[Membership]:
    """Every tenant the person belongs to, oldest first. Visible through `app_user()`."""
    with tenant_transaction(engine, None, user_id) as connection:
        rows = connection.execute(
            text(
                "select m.tenant_id, m.role from memberships m"
                " where m.user_id = :user order by m.created_at, m.tenant_id"
            ),
            {"user": user_id},
        ).all()
    found = []
    for row in rows:
        # The tenant's own row is visible only inside that tenant.
        with tenant_transaction(engine, str(row.tenant_id), user_id) as connection:
            name = connection.execute(text("select name from tenants")).scalar_one()
        found.append(Membership(str(row.tenant_id), name, row.role))
    return found


def membership(engine: Engine, user_id: str, tenant_id: str) -> Membership:
    """The person's membership in one tenant. Raises NotFound if they aren't a member."""
    for item in memberships_of(engine, user_id):
        if item.tenant_id == tenant_id:
            return item
    raise NotFound("you are not a member of that workspace")


def _upsert_user(engine: Engine, person: GitHubUser) -> str:
    with engine.begin() as connection:
        return str(
            connection.execute(
                text(
                    "insert into users (id, github_id, email, name)"
                    " values (:id, :github, :email, :name)"
                    " on conflict (github_id) do update set email = excluded.email,"
                    " name = excluded.name returning id"
                ),
                {
                    "id": str(uuid4()),
                    "github": str(person.id),
                    "email": person.email,
                    "name": person.name or person.login,
                },
            ).scalar_one()
        )


def _new_tenant(engine: Engine, keys: KeyProvider, user_id: str, name: str) -> Membership:
    tenant_id = str(uuid4())
    wrapped = keys.wrap(new_data_key(), {"tenant_id": tenant_id})
    with tenant_transaction(engine, tenant_id, user_id) as connection:
        connection.execute(
            text("insert into tenants (id, name, wrapped_data_key) values (:id, :name, :key)"),
            {"id": tenant_id, "name": name, "key": wrapped},
        )
        connection.execute(
            text(
                "insert into memberships (tenant_id, user_id, role)"
                " values (:tenant, :user, 'admin')"
            ),
            {"tenant": tenant_id, "user": user_id},
        )
    return Membership(tenant_id, name, "admin")

"""Print a Pagila DSN as the executor in compose reaches it, for the end-to-end tests.

`python scripts/e2e_env.py [read|write]`, read by default. `make e2e` puts the output straight
into an environment variable; it is never shown. The password comes from .env, which
`make setup` wrote.
"""

import sys

from dbsay.evals.local import USERS, Role, load_settings


def main() -> None:
    wanted = sys.argv[1] if len(sys.argv) > 1 else "read"
    roles: dict[str, Role] = {"read": "read", "write": "write"}
    if wanted not in roles:
        raise SystemExit("usage: e2e_env.py [read|write]")
    role = roles[wanted]
    settings = load_settings()
    user, password = USERS[role], settings.passwords[role]
    # "pagila" is the service name on the customers network, where the executor runs.
    sys.stdout.write(f"postgresql://{user}:{password}@pagila:5432/pagila")


if __name__ == "__main__":
    main()

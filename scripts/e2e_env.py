"""Print the Pagila read DSN as the executor in compose reaches it, for the end-to-end tests.

`make e2e` puts the output straight into an environment variable; it is never shown. The
password comes from .env, which `make setup` wrote.
"""

import sys

from dbsay.evals.local import USERS, load_settings


def main() -> None:
    settings = load_settings()
    user, password = USERS["read"], settings.passwords["read"]
    # "pagila" is the service name on the customers network, where the executor runs.
    sys.stdout.write(f"postgresql://{user}:{password}@pagila:5432/pagila")


if __name__ == "__main__":
    main()

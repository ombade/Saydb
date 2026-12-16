#!/usr/bin/env bash
# Same split as Postgres: dbsay_read only selects, dbsay_write only touches the sandbox.
set -euo pipefail

for password in "$DBSAY_READ_PASSWORD" "$DBSAY_WRITE_PASSWORD"; do
  if [[ ! "$password" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "database passwords may only contain letters, digits, _ and -" >&2
    exit 1
  fi
done

MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql --protocol=socket -uroot <<SQL
create user 'dbsay_read'@'%' identified by '$DBSAY_READ_PASSWORD';
create user 'dbsay_write'@'%' identified by '$DBSAY_WRITE_PASSWORD';
grant select on sakila.* to 'dbsay_read'@'%';
grant select on sandbox.* to 'dbsay_read'@'%';
grant select, insert, update, delete on sandbox.* to 'dbsay_write'@'%';
SQL

#!/usr/bin/env bash
# Download the Pagila and Sakila dumps at pinned commits and check their hashes.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
out="$here/downloads"
# The last Pagila schema that runs on Postgres 17. Later ones use uuidv7() and virtual columns from 18.
pagila="https://raw.githubusercontent.com/devrimgunduz/pagila/e0e35a666f31a786b9d3c06cb83799fc46db25d4"
sakila="https://raw.githubusercontent.com/jOOQ/sakila/e089a5b1ec9af0df7a9c6a5d47d49fa1736a4e84/mysql-sakila-db"
mkdir -p "$out"

fetch() { # url sha256 file
  local target="$out/$3"
  if ! echo "$2  $target" | sha256sum --check --status 2>/dev/null; then
    curl --silent --show-error --fail --location --retry 3 "$1" --output "$target"
    echo "$2  $target" | sha256sum --check --quiet
  fi
}

fetch "$pagila/pagila-schema.sql" 8ce358e4c8014087b85296694a0893887bd7a4190e3ce407f2721b86b98e5707 pagila-schema.sql
fetch "$pagila/pagila-data.sql" 880580fb2cd4daaa99f290ced264988cdd657b3158be63cd281466f796f6dbf2 pagila-data.sql
fetch "$sakila/mysql-sakila-schema.sql" f2c41c3bf6d6c239941b4f98fb37afad21f6be12b82bf586202529a793ccc2ee sakila-schema.sql
fetch "$sakila/mysql-sakila-insert-data.sql" 353ef858e4d2d1a60549969283434da15b905aef3ca7099d82b649b75f8de99f sakila-data.sql

chmod 644 "$out"/*.sql

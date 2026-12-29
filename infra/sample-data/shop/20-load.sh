#!/usr/bin/env bash
# The image's entrypoint sources this while the server has no logins yet and listens on loopback.
set -euo pipefail

load() { # database collection
  mongoimport --quiet --host 127.0.0.1 --db "$1" --collection "$2" --stopOnError \
    --file "/shop/$2.jsonl"
}

for name in suppliers stores products customers orders reviews tickets page_views; do
  load shop "$name"
done
# Writes are only allowed here, so the shop's own numbers never change.
for name in customers orders; do
  load sandbox "$name"
done

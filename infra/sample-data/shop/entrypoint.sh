#!/usr/bin/env bash
# A replica set with logins needs a key file, even with one member. Transactions need the set.
set -euo pipefail

key=/tmp/replica-set.key
rm -f "$key" # left by an earlier start, and even root may not write to it in /tmp
printf '%s' "$MONGO_INITDB_ROOT_PASSWORD" | sha256sum | cut -d' ' -f1 >"$key"
chown mongodb:mongodb "$key"
chmod 400 "$key"

# Server-side JavaScript stays on, so the guard's refusal of it is tested where it would work.
exec docker-entrypoint.sh mongod --replSet rs0 --keyFile "$key" --bind_ip_all \
  --wiredTigerCacheSizeGB 0.25

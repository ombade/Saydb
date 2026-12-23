#!/usr/bin/env bash
# Proves the network isolation of LLD 15.1 on a running `make up-full`:
# the executor can't reach the platform database, and the api and pipeline worker can't reach a
# customer database. Each refusal has a control that must connect, so a broken probe can't pass.
set -uo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose --env-file .env -f infra/docker-compose.yml --profile full)
failures=0

# Exit 0 if a TCP connection from inside $1 to $2:$3 opens within 3 s.
connects() {
  "${compose[@]}" exec -T "$1" python -c \
    "import socket, sys; socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=3)" \
    "$2" "$3" >/dev/null 2>&1
}

address_on() { # service network
  docker inspect -f "{{(index .NetworkSettings.Networks \"dbsay_$2\").IPAddress}}" \
    "$("${compose[@]}" ps -q "$1")"
}

gateway_of() { # network
  docker network inspect -f '{{(index .IPAM.Config 0).Gateway}}' "dbsay_$1"
}

expect() { # open|closed service host port description
  if connects "$2" "$3" "$4"; then outcome=open; else outcome=closed; fi
  if [[ $outcome == "$1" ]]; then
    printf 'ok    %-6s %s\n' "$1" "$5"
  else
    printf 'FAIL  %-6s %s (expected %s)\n' "$outcome" "$5" "$1"
    failures=$((failures + 1))
  fi
}

platform_ip=$(address_on platform platform)
platform_host_ip=$(address_on platform host)
pagila_ip=$(address_on pagila customers)

expect open   executor redis 6379             "executor -> redis (control)"
expect open   executor pagila 5432            "executor -> pagila (control)"
expect closed executor platform 5432          "executor -> platform by name"
expect closed executor "$platform_ip" 5432    "executor -> platform at $platform_ip"
expect closed executor "$platform_host_ip" 5432 "executor -> platform at $platform_host_ip"
expect closed executor "$(gateway_of customers)" "${DBSAY_PLATFORM_PORT:-55434}" \
  "executor -> platform's published port on the host"

expect open   api platform 5432               "api -> platform (control)"
expect closed api pagila 5432                 "api -> pagila by name"
expect closed api "$pagila_ip" 5432           "api -> pagila at $pagila_ip"
expect closed api "$(gateway_of internet)" "${DBSAY_PAGILA_PORT:-55432}" \
  "api -> pagila's published port on the host"
expect closed pipeline-worker "$pagila_ip" 5432 "pipeline-worker -> pagila at $pagila_ip"

if ((failures > 0)); then
  echo "$failures isolation check(s) failed"
  exit 1
fi
echo "isolation holds"

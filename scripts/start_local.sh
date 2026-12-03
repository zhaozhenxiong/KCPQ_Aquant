#!/usr/bin/env bash
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
cd "$ROOT"

PYTHON_BIN="${PYTHON_BIN:-python3}"
"$PYTHON_BIN" scripts/bootstrap_env.py --enable-local-auto-login

export BUILD_REGION="${BUILD_REGION:-cn}"
export BACKEND_LOCAL_IMAGE="${BACKEND_LOCAL_IMAGE:-kcpq-backend:local}"
export NPM_CONFIG_REGISTRY="${NPM_CONFIG_REGISTRY:-https://registry.npmmirror.com}"
export DB_PORT="${KCPQ_DB_PORT:-127.0.0.1:15432}"
export REDIS_BIND="${KCPQ_REDIS_BIND:-127.0.0.1:16379}"
export KAFKA_PORT="${KCPQ_KAFKA_PORT:-127.0.0.1:29093}"
export BACKEND_PORT="${KCPQ_BACKEND_PORT:-127.0.0.1:15000}"
export FRONTEND_PORT="${KCPQ_FRONTEND_PORT:-18888}"
export MOBILE_PORT="${KCPQ_MOBILE_PORT:-18889}"

exec docker compose \
  -f docker-compose.yml \
  -f docker-compose.build.yml \
  -f docker-compose.local.yml \
  up -d --build "$@"

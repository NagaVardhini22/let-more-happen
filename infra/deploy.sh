#!/usr/bin/env bash
set -euo pipefail

cd /opt/creator-brahma/infra
sed -i 's/\r$//' init-db.sh
chmod +x init-db.sh

if [ ! -f .env ]; then
  cp .env.example .env
  sed -i "s/CHANGE_ME_GENERATE_64_HEX_CHARS/$(openssl rand -hex 32)/" .env
  sed -i "s/CHANGE_ME_GENERATE_FERNET_KEY/$(openssl rand -hex 32)/" .env
  sed -i "s/CHANGE_ME_MIGRATOR_PASS/$(openssl rand -hex 16)/" .env
  sed -i "s/CHANGE_ME_APP_PASS/$(openssl rand -hex 16)/" .env
  sed -i "s/CHANGE_ME_DISPATCHER_PASS/$(openssl rand -hex 16)/" .env
  sed -i "s/CHANGE_ME_REDIS_PASS/$(openssl rand -hex 16)/" .env
  chmod 600 .env
fi

echo "=== BUILDING IMAGES ==="
docker compose build

echo "=== RUNNING PYTEST SUITE ==="
docker compose run --rm --no-deps -v /opt/creator-brahma/tests:/tests:ro -e PYTHONPATH=/app api pytest -v /tests/test_creator_brahma.py

echo "=== STARTING POSTGRES & REDIS ==="
docker compose up -d postgres redis
sleep 6

echo "=== RUNNING ALEMBIC MIGRATIONS & RLS ==="
docker compose run --rm api alembic upgrade head

echo "=== STARTING FULL STACK ==="
docker compose up -d
sleep 6

docker compose ps
echo "=== HEALTH CHECK ==="
curl -fsS http://127.0.0.1/api/v1/health/ready
echo ""
curl -fsS -I http://127.0.0.1/ | head -n 5
echo "=== DEPLOY_VERIFIED ==="

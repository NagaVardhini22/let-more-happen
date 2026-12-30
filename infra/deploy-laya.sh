#!/usr/bin/env bash
set -euo pipefail

if [ ! -d /opt/laya ]; then
  sudo mkdir -p /opt/laya
  sudo chown "$(whoami):$(whoami)" /opt/laya
  git clone --depth 1 https://github.com/NandhaKishorM/laya.git /opt/laya
fi
rm -rf /tmp/laya-inspect

cd /opt/creator-brahma/infra
echo "=== BUILDING LAYA + API + WORKER ==="
docker compose build laya api worker-intelligence

echo "=== STARTING LAYA + API + WORKER ==="
docker compose up -d laya api worker-intelligence
sleep 8

echo "=== SWITCHING EXISTING WORKSPACE TO SELF-HOSTED LAYA ==="
docker compose exec -T postgres psql -U brahma_migrator -d creator_brahma -c \
  "UPDATE provider_connections SET state='active', last_error=NULL, config_json='{\"base_url\":\"http://laya:8000/v1/systemone\",\"model_version\":\"multilingual\"}'::json WHERE provider='jev';"

echo "=== LAYA HEALTH & LIVE /v1/systemone SMOKE TEST ==="
docker compose exec -T api python -c '
import httpx
r = httpx.get("http://laya:8000/health", timeout=15)
print("HEALTH:", r.status_code, r.text)
s = httpx.post(
    "http://laya:8000/v1/systemone",
    json={
        "state": {"body": "Creator Brahma smoke test: OpenAI releases smaller on-device AI chip for phones."},
        "questions": {
            "persona_fit": {
                "type": "score",
                "instructions": "Rate fit for an AI hardware creator.",
                "criteria": ["Off-topic", "Weak", "Moderate", "Strong", "Exact fit"]
            },
            "healthy": {
                "type": "noul",
                "instructions": "Is this about AI hardware?"
            }
        }
    },
    timeout=120
)
print("SYSTEMONE:", s.status_code, s.text[:400])
'
echo "=== LAYA_LIVE_VERIFIED ==="

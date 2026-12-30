# Let More Happen — Creator Intelligence & Brand Revenue OS

A multi-tenant web application combining two creator-business products in one workspace:

1. **Content Intelligence:** Persona-driven 144-hour trend discovery (Google News, Google Trends, curated RSS, Hacker News, GitHub Releases, arXiv, and policy-compliant YouTube raw references), event clustering, self-hosted **Laya** (or TypeSafe **Jev**) shortlisting with per-persona calibration, independent **Gemini** validation (`> 5.0/10`, `reliability >= 7`, `confidence >= 0.70`, never padded), and Instagram-ready script generation in the creator's spoken language/style.
2. **Brand Revenue OS:** Brand/agency CRM, deal pipeline, deliverables, rights expiries, integer minor-unit ledger with `Decimal` tax arithmetic, anchored Net-day payment terms, append-only receipts, collections aging, and unified Calendar.

## Architecture

- **Frontend:** React + TypeScript + Vite (`apps/web`)
- **Backend:** Python 3.12 + FastAPI + SQLAlchemy 2 + Alembic (`services/api`)
- **Database:** PostgreSQL 17 + `pgvector` with enforced Row-Level Security (`FORCE ROW LEVEL SECURITY`)
- **Background Jobs:** Celery + Redis (AOF) across `ingestion`, `intelligence`, and `notifications` queues
- **Decision & Generative AI:** Self-hosted `laya` container + Google Gemini API (`gemini-3.5-flash-lite`)
- **Edge:** Caddy 2 automatic HTTPS reverse proxy (`infra/Caddyfile`)

## Quick Start (Docker Compose)

1. Copy the environment template and fill in your own secrets (**never commit `.env`**):
   ```bash
   cp infra/.env.example infra/.env
   ```
2. Configure required values in `infra/.env`:
   - `OWNER_EMAIL`: Email address granted unlimited owner & admin privileges.
   - `PUBLIC_ORIGIN` and `CADDY_SITE_ADDRESS`: Your domain (or `:80` for local/HTTP testing).
   - `SESSION_SECRET`, `MASTER_ENCRYPTION_KEY`, PostgreSQL & Redis passwords.
   - `GEMINI_API_KEY` (server-side fallback key for AI validation and script generation).
3. Start the stack and apply database migrations:
   ```bash
   cd infra
   docker compose up -d --build
   docker compose run --rm api alembic upgrade head
   ```

## Security Notes

- All secrets, API keys, and credentials live exclusively in `infra/.env` (gitignored) or envelope-encrypted in PostgreSQL.
- Public users (`USER`) receive configurable free trial credits enforced atomically server-side (`credit_transactions`) and have zero access to Settings/API Keys or Admin endpoints (`403 Forbidden`).
- Run the test suite with:
  ```bash
  pytest tests/
  ```

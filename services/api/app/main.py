from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.core.config import get_settings
from app.db.models import Base
from app.db.session import SessionLocal, engine
from app.domains import admin, auth, content, revenue, settings as settings_routes

cfg = get_settings()

app = FastAPI(
    title="Creator Brahma API",
    version="1.0.0",
    description="Multi-tenant Creator Content Intelligence & Brand Revenue OS",
    docs_url="/api/v1/docs",
    openapi_url="/api/v1/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[cfg.public_origin, "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Ensure tables exist in local SQLite dev mode automatically
if cfg.database_url.startswith("sqlite"):
    Base.metadata.create_all(bind=engine)

app.include_router(auth.router, prefix="/api/v1")
app.include_router(admin.router, prefix="/api/v1")
app.include_router(settings_routes.router, prefix="/api/v1")
app.include_router(content.router, prefix="/api/v1")
app.include_router(revenue.router, prefix="/api/v1")


@app.get("/api/v1/health/live")
def health_live():
    return {"status": "ok", "service": "creator-brahma-api"}


@app.get("/api/v1/health/ready")
def health_ready():
    with SessionLocal() as db:
        db.execute(text("SELECT 1"))
    return {"status": "ready", "database": "connected"}

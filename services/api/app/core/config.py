from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    app_name: str = "Creator Brahma"
    public_origin: str = "http://localhost:5173"
    owner_email: str = ""
    session_secret: str = "dev-insecure-session-secret-change-me"
    master_encryption_key: str = ""
    master_key_version: str = "v1"
    demo_mode_enabled: bool = True

    database_url: str = "sqlite:///./creator_brahma_dev.db"
    migration_database_url: str = ""
    dispatcher_database_url: str = ""
    redis_url: str = "redis://localhost:6379/0"
    local_storage_dir: str = "./storage"

    # Optional env-level fallback keys (workspace Settings -> API Keys take precedence)
    typesafe_api_key: str = ""
    typesafe_api_base_url: str = "https://api.typesafe.ai/v1/systemone"
    typesafe_model_version: str = ""

    gemini_api_key: str = ""
    gemini_writer_model: str = "gemini-3.5-flash-lite"
    gemini_validator_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"

    youtube_api_key: str = ""
    github_token: str = ""

    s3_endpoint: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"

    email_provider: str = "sandbox"
    resend_api_key: str = ""
    email_from_address: str = "noreply@creatorbrahma.local"

    session_ttl_hours: int = 168  # 7 days


@lru_cache
def get_settings() -> Settings:
    return Settings()

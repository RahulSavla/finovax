"""Application configuration using Pydantic Settings.

All environment variables are loaded from .env (or .env.example if .env missing).
The settings object is imported throughout the codebase.
"""

import os
from pathlib import Path
from typing import List

from pydantic import PostgresDsn, Field, validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Basic app info
    app_name: str = "FinovaX"
    app_version: str = "0.1.0"
    log_level: str = "INFO"

    cloud: bool = Field(default=False, alias="FINOVAX_CLOUD")

    # Database configuration (PostgreSQL)
    postgres_user: str = Field(default="test_user", alias="POSTGRES_USER")
    postgres_password: str = Field(default="test_pass", alias="POSTGRES_PASSWORD")
    postgres_host: str = Field(default="localhost", alias="POSTGRES_HOST")
    postgres_port: int = Field(default=5432, alias="POSTGRES_PORT")
    postgres_db: str = Field(default="test_db", alias="POSTGRES_DB")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def sqlite_url(self) -> str:
        return "sqlite+aiosqlite:///./finnovax.db"

    # ChromaDB configuration
    chromadb_host: str = Field(default="localhost", alias="CHROMADB_HOST")
    chromadb_port: int = Field(default=8000, alias="CHROMADB_PORT")
    chromadb_collection: str = Field(default="finnovax_documents", alias="CHROMADB_COLLECTION")

    # Embedding model
    embedding_model: str = Field(default="sentence-transformers/all-MiniLM-L6-v2", alias="EMBEDDING_MODEL")

    # LLM configuration
    llm_provider: str = Field(default="google", alias="LLM_PROVIDER")
    llm_model: str = Field(default="gemini-1.5-pro", alias="LLM_MODEL")
    google_api_key: str = Field(default="test_key", alias="GOOGLE_API_KEY")

    openrouter_api_key: str = Field(default="", alias="OPENROUTER_API_KEY")
    openrouter_fallback: bool = Field(default=False, alias="OPENROUTER_FALLBACK")

    @property
    def router_backup_enabled(self):
        return bool(self.active_provider == "google" and self.openrouter_fallback
                    and self.openrouter_api_key.strip() not in ("", "test_key")
                    and self.openrouter_model.strip())

    gemini_fallback: bool = Field(default=False, alias="GEMINI_FALLBACK")
    openrouter_model: str = Field(default="", alias="OPENROUTER_MODEL")

    @property
    def active_provider(self):
        provider = self.llm_provider.strip().lower()
        return "google" if provider == "gemini" else provider

    @property
    def active_model(self):
        return self.openrouter_model if self.active_provider == "openrouter" else self.llm_model

    @property
    def model_configured(self):
        key = {"google": self.google_api_key, "openrouter": self.openrouter_api_key}.get(self.active_provider, "")
        return bool(self.active_model.strip() and key.strip().lower() not in {"", "test_key", "dummy", "placeholder"})

    # RAG parameters
    rag_top_k: int = Field(default=8, alias="RAG_TOP_K")
    rag_similarity_threshold: float = Field(default=0.25, alias="RAG_SIMILARITY_THRESHOLD")
    chunk_size: int = Field(default=800, alias="CHUNK_SIZE")  # characters
    chunk_overlap: int = Field(default=200, alias="CHUNK_OVERLAP")

    # File upload limits
    max_upload_size_mb: int = Field(default=30, alias="MAX_UPLOAD_SIZE_MB")
    allowed_extensions: str = Field(default="pdf,docx,xlsx,csv,txt", alias="ALLOWED_EXTENSIONS")

    # CORS settings (comma‑separated origins)
    cors_origins: str = Field(default="http://localhost:5173,http://127.0.0.1:5173", alias="CORS_ORIGINS")

    # Debug mode
    debug: bool = Field(default=False, alias="DEBUG")

    # JWT Authentication
    jwt_secret_key: str = Field(default="test_jwt_secret", alias="JWT_SECRET_KEY")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_access_token_expire_minutes: int = Field(default=1440, alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES")

    # Derived fields
    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def allowed_extensions_list(self) -> List[str]:
        return [ext.strip().lower() for ext in self.allowed_extensions.split(",") if ext.strip()]

    @property
    def cors_origins_list(self) -> List[str]:
        # Split and strip, allow '*' as wildcard
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins if origins else ["*"]

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore"
    )

# Export a singleton settings instance for convenience
settings = Settings()



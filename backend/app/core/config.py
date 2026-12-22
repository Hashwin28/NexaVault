"""
Application Configuration Module.

Utilizes Pydantic BaseSettings to parse environment variables,
manage security keys, cache configurations, and configure CORS origins.
"""

import os
from typing import List, Optional, Union
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    """
    Central application settings container with validation for CORS and database schemas.
    """
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "NexaVault Platform"
    ENVIRONMENT: str = os.getenv("ENVIRONMENT", "development").lower()
    BUILDING_MODE: bool = os.getenv("BUILDING_MODE", "false").lower() in ("1", "true", "yes")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()
    RELEASE_VERSION: str = os.getenv("RELEASE_VERSION", "dev")
    SENTRY_DSN: Optional[str] = os.getenv("SENTRY_DSN") or None
    SENTRY_TRACES_SAMPLE_RATE: float = float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.1"))
    
    # Environment-based JWT settings
    JWT_SECRET: str = os.getenv("JWT_SECRET", "nexavault_secret_key_production_grade_32_chars_min")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

    # Rate Limiting (SlowAPI)
    RATE_LIMIT_ENABLED: bool = os.getenv("RATE_LIMIT_ENABLED", "true").lower() in ("1", "true", "yes")
    RATE_LIMIT_LOGIN: str = os.getenv("RATE_LIMIT_LOGIN", "10/minute")
    RATE_LIMIT_REGISTER: str = os.getenv("RATE_LIMIT_REGISTER", "5/minute")
    RATE_LIMIT_REFRESH: str = os.getenv("RATE_LIMIT_REFRESH", "30/minute")
    RATE_LIMIT_SEARCH: str = os.getenv("RATE_LIMIT_SEARCH", "30/minute")
    RATE_LIMIT_PUBLISH: str = os.getenv("RATE_LIMIT_PUBLISH", "10/minute")
    RATE_LIMIT_IMPORT: str = os.getenv("RATE_LIMIT_IMPORT", "10/minute")
    CSV_IMPORT_MAX_ROWS: int = int(os.getenv("CSV_IMPORT_MAX_ROWS", "5000"))
    CSV_EXPORT_MAX_ROWS: int = int(os.getenv("CSV_EXPORT_MAX_ROWS", "10000"))
    TRUST_PROXY_HEADERS: bool = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in ("1", "true", "yes")
    TRUSTED_PROXY_HOPS: int = max(1, int(os.getenv("TRUSTED_PROXY_HOPS", "1")))
    
    # PostgreSQL Database URL
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/nexavault_db")
    
    # In-memory Cache settings
    CACHE_ENABLED: bool = os.getenv("CACHE_ENABLED", "true").lower() in ("1", "true", "yes")
    CACHE_DEFAULT_TTL: int = int(os.getenv("CACHE_DEFAULT_TTL", "300"))  # 5 minutes
    CACHE_MAX_ENTRIES: int = int(os.getenv("CACHE_MAX_ENTRIES", "2000"))
    
    # Image Storage & Upload Settings
    UPLOAD_DIR: str = os.getenv(
        "UPLOAD_DIR",
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "uploads")
    )
    MAX_IMAGE_SIZE_BYTES: int = int(os.getenv("MAX_IMAGE_SIZE_BYTES", str(5 * 1024 * 1024)))  # 5MB
    NOTICE_EXPIRATION_HOURS: int = int(os.getenv("NOTICE_EXPIRATION_HOURS", "24"))

    # GitHub API & Webhook Integration Settings (Secrets must come from environment variables)
    GITHUB_API_TOKEN: Optional[str] = os.getenv("GITHUB_API_TOKEN") or os.getenv("GITHUB_TOKEN") or None
    GITHUB_WEBHOOK_SECRET: Optional[str] = os.getenv("GITHUB_WEBHOOK_SECRET") or None
    GITHUB_API_BASE_URL: str = os.getenv("GITHUB_API_BASE_URL", "https://api.github.com").rstrip("/")
    GITHUB_SYNC_MAX_PAGES: int = int(os.getenv("GITHUB_SYNC_MAX_PAGES", "200"))
    
    # CORS Origins for Vite Frontend
    CORS_ORIGINS: Union[List[str], str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://nexa-vault-chi.vercel.app",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        import json
        if isinstance(v, str):
            v_str = v.strip()
            if v_str.startswith("[") and v_str.endswith("]"):
                try:
                    parsed = json.loads(v_str)
                    if isinstance(parsed, list):
                        return [str(item).strip().rstrip("/") for item in parsed if str(item).strip()]
                except Exception:
                    pass
            return [i.strip().rstrip("/") for i in v_str.split(",") if i.strip()]
        elif isinstance(v, list):
            return [str(item).strip().rstrip("/") for item in v if str(item).strip()]
        return [v]

    def model_post_init(self, __context):
        # Mandatory JWT_SECRET enforcement in production environments (ADR-006)
        if self.ENVIRONMENT in ("production", "prod", "staging"):
            if not self.JWT_SECRET or self.JWT_SECRET == "nexavault_secret_key_production_grade_32_chars_min" or len(self.JWT_SECRET) < 32:
                raise ValueError(
                    "CRITICAL SECURITY CONFIGURATION ERROR: A secure, unique JWT_SECRET of at least 32 characters must be provided in production environments. "
                    "The default fallback secret is strictly prohibited."
                )

        if self.DATABASE_URL.startswith("postgres://"):
            self.DATABASE_URL = self.DATABASE_URL.replace("postgres://", "postgresql://", 1)
        if "localhost" not in self.DATABASE_URL and "127.0.0.1" not in self.DATABASE_URL and "db" not in self.DATABASE_URL and "sqlite" not in self.DATABASE_URL:
            if "sslmode" not in self.DATABASE_URL:
                delimiter = "&" if "?" in self.DATABASE_URL else "?"
                self.DATABASE_URL += f"{delimiter}sslmode=require"

    model_config = SettingsConfigDict(case_sensitive=True)

settings = Settings()


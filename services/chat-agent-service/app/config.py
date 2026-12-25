"""
Configuration module for Chat Agent Service.
Reads settings from environment variables with sensible defaults.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,  # compose passes unset variables as empty strings
    )

    # Service info
    service_name: str = "chat-agent-service"
    version: str = "0.1.0"
    environment: Literal["development", "staging", "production"] = "development"

    # Server settings
    host: str = "0.0.0.0"
    port: int = 8006
    debug: bool = False

    # Signs the access tokens; the same value as in user-service and api-gateway.
    jwt_secret: str = ""

    # Questions a minute: for one user, and answers of the model for all of them
    # together. More than that are answered by rules.
    chat_rate_per_minute: int = Field(5, ge=1)
    chat_global_per_minute: int = Field(7, ge=1)
    # Model tokens one user may use a day, counted from midnight UTC.
    chat_daily_tokens_per_user: int = Field(200_000, ge=1)

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # MongoDB: the articles to index, and the conversations
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_databases: str = "tradex_sentiment,tradex"
    collected_news_collection: str = "collected_news"
    # New articles are indexed this often; 0 leaves it to scripts/ingest_news.py.
    ingest_interval_seconds: int = Field(300, ge=0)

    # Qdrant
    # Either a running server (qdrant_url) or an embedded on-disk store
    # (qdrant_path). The embedded mode exists so the ingestion and search paths
    # can be exercised without Docker; the API is identical either way.
    qdrant_url: str = "http://localhost:6333"
    qdrant_path: str = ""  # non-empty -> embedded local mode, ignores qdrant_url
    qdrant_api_key: str = ""
    qdrant_collection: str = "news_chunks"
    qdrant_timeout: int = 30

    # Embeddings. Indexing and search must use the same model: after changing
    # one of these, rebuild the index with scripts/ingest_news.py --recreate.
    # "local" is a small sentence encoder on CPU that needs no API key.
    embedding_backend: Literal["gemini", "local"] = "gemini"
    gemini_api_key: str = ""
    gemini_embedding_model: str = "models/gemini-embedding-001"
    local_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_batch_size: int = 16

    # Chunking — one chunk per article at this corpus's length
    max_chunk_chars: int = 2000

    # Downstream services called by the agent tools
    prediction_service_url: str = "http://localhost:8002"
    sentiment_service_url: str = "http://localhost:8001"
    tool_timeout: float = 10.0

    # Agent
    # "gemini" answers with the model and falls back to "rules" when it fails;
    # "rules" picks tools by keyword and never calls a model.
    agent_backend: Literal["gemini", "rules"] = "gemini"
    # Google retires models often; change it with GEMINI_MODEL. The larger Flash
    # models allow only 20 requests a day on the free tier.
    gemini_model: str = "gemini-3.5-flash-lite"
    max_tool_rounds: int = 3
    # For all model calls of one answer. Keep it below CHAT_AGENT_TIMEOUT_MS of
    # the web proxy (60s), which would cut the stream before the fallback.
    gemini_timeout_seconds: float = 45.0

    # Conversations are deleted this long after their last message.
    memory_database: str = "tradeus_chat"
    memory_ttl_days: int = 7

    # Records of the turns: counts and times, no text (scripts/trace_report.py).
    trace_ttl_days: int = Field(30, ge=1)
    # US dollars per million tokens. Without both, the cost stays unknown.
    llm_price_input_per_m: float | None = None
    llm_price_output_per_m: float | None = None

    # CORS
    cors_origins: str = "*"

    @property
    def mongodb_databases_list(self) -> list[str]:
        """Parse the comma-separated database list."""
        return [db.strip() for db in self.mongodb_databases.split(",") if db.strip()]

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse CORS origins as a list."""
        if self.cors_origins == "*":
            return ["*"]
        return [origin.strip() for origin in self.cors_origins.split(",")]


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


# Export settings instance
settings = get_settings()

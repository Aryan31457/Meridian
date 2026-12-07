from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class MeridianSettings(BaseSettings):
    """Typed environment-driven settings across Meridian services."""

    model_config = SettingsConfigDict(
        env_prefix="MERIDIAN_",
        env_file=".env",
        extra="ignore",
    )

    env: str = "development"
    log_level: str = "INFO"

    # Database
    database_url: str = "sqlite+aiosqlite:///./meridian_dev.db"

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_required: bool = False
    redis_timeout_ms: int = 150

    # Kafka / Redpanda
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_enabled: bool = False
    analytics_ingest_url: str = ""
    event_queue_size: int = 10000
    event_spill_dir: str = ".meridian_spill"

    # ClickHouse
    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_database: str = "meridian"
    clickhouse_user: str = "default"
    clickhouse_password: str = ""
    clickhouse_enabled: bool = False

    # Security / Encryption
    master_key: str = "bWVyaWRpYW4tZGV2LW1hc3Rlci1rZXktMzItYnl0ZXMh"
    admin_token: str = "meridian-dev-admin-token"  # noqa: S105
    allow_private_webhook_urls: bool = False

    # Gateway tuning
    gateway_host: str = "0.0.0.0"  # noqa: S104
    gateway_port: int = 8000
    control_plane_port: int = 8001
    max_request_bytes: int = 2_000_000
    max_prompt_tokens: int = 128_000
    connect_timeout_s: float = 5.0
    first_byte_timeout_s: float = 30.0
    total_timeout_s: float = 120.0
    idle_stream_timeout_s: float = 30.0
    hedging_enabled: bool = False
    hedging_max_pct: float = 0.05

    # Provider defaults for dev / smoke
    openai_api_key: str = Field(default="", validation_alias="OPENAI_API_KEY")
    anthropic_api_key: str = Field(default="", validation_alias="ANTHROPIC_API_KEY")
    gemini_api_key: str = Field(default="", validation_alias="GEMINI_API_KEY")
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias="OLLAMA_BASE_URL",
    )
    fake_provider_base_url: str = Field(
        default="http://localhost:9100",
        validation_alias="FAKE_PROVIDER_BASE_URL",
    )

    # Telemetry
    otel_exporter_endpoint: str = ""
    service_name: str = "meridian"

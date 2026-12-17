"""Application settings, read from the environment and the repo-root ``.env``.

LLM provider keys (ANTHROPIC_API_KEY and friends) are read by their SDKs inside
``app.llm``, so unknown variables are ignored here.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]

# HS256 needs a secret at least as long as the hash output (32 bytes).
MIN_JWT_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # A failed check must not echo the raw values (JWT_SECRET) into logs or a traceback.
        hide_input_in_errors=True,
    )

    # AWS: either AWS_PROFILE or the key pair; with neither, boto3's default chain applies.
    aws_region: str | None = None
    aws_profile: str | None = None
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_session_token: SecretStr | None = None

    s3_bucket: str = ""
    # One prefix per developer (for example ``dev/abhay/``) and one for the demo.
    s3_prefix: str = "dev/local/"

    database_url: str = "postgresql+asyncpg://copilot:copilot@localhost:5432/copilot"
    redis_url: str = "redis://localhost:6379/0"

    # The rulebook graph in Neo4j: a derived, read-only copy of the guideline links and concepts
    # (CLAUDE.md rule 7 is about model SDKs; the driver is imported only under app/services/graph).
    # Unset means "no graph": the guideline assistant uses the same links from memory.
    neo4j_uri: str | None = None
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("copilot-graph")

    # The replicated SAP FS-CML database held in another project's Supabase. It is read through
    # Supabase's REST API with the project's publishable (anon) key, which only reads what the
    # project's Row-Level Security allows. Unset means "no replica": nothing else changes.
    supabase_url: str | None = None
    publishable_key: SecretStr | None = None
    # The Postgres schema the SAP tables are exposed in (sent as the Accept-Profile header).
    supabase_schema: str = "public"
    # The SAP client (MANDT) of the replica. A replica taken from one client leaves the column out,
    # so the loader fills it with this value. Three digits, as SAP writes it.
    sap_client: str = Field(default="100", pattern=r"^\d{3}$")

    # Which reader the document pipeline uses for classify and extract. "auto" uses the real LLM
    # task when app.llm provides it and the rule-based fake when it does not (per task, and the
    # worker logs which); "fake" forces the fake (offline development, tests).
    pipeline_llm: Literal["auto", "fake"] = "auto"

    # Who lays out the cards under a staff chat answer: "model" asks a small model to choose among
    # the data code made (one more model call per answer; any failure falls back to the fixed
    # cards), "fixed" always uses the fixed templates.
    chat_cards: Literal["model", "fixed"] = "model"

    # Model routing (config/routing.yaml). Unset means the file's own ``enabled``.
    model_routing: bool | None = None

    # Who reads uploaded documents (config/document_reader.yaml): "claude", or "d1" for the decision
    # model, with Claude taking over when a d1 call fails. Unset means the file's own ``enabled``.
    # Synthetic data only with "d1".
    document_reader: Literal["claude", "d1"] | None = None

    # Which engine reads pages that have no text layer: "tesseract" (needs the tesseract program;
    # without it such pages fail with the DI-E301 flag) or "none" (tests, and machines without it).
    ocr_engine: Literal["tesseract", "none"] = "tesseract"

    # arq job limits. One job reads every document of an upload and a real model call can take
    # minutes (Gemini classify took 75 to 142 s each when tested), so arq's default timeout of
    # 300 s would cut a job off part way. Seconds, and how many jobs one worker runs at once.
    worker_job_timeout: int = Field(default=1800, gt=0)
    worker_max_jobs: int = Field(default=4, gt=0)

    # "production" refuses to start with a weak signing secret or the demo password (see
    # ``_production_needs_real_secrets``); "dev" (the default) keeps the demo defaults working.
    app_env: Literal["dev", "production"] = "dev"
    jwt_secret: SecretStr = SecretStr("change-me")
    # Password for the seeded demo logins (synthetic demo only).
    demo_password: SecretStr = SecretStr("demo")

    # Browser origins allowed to call the API, comma-separated. The frontend (Next.js) runs on
    # http://localhost:3000 and the API on :8000, which a browser treats as different origins.
    cors_origins: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        """``cors_origins`` as a list: trimmed, blanks dropped, no trailing slash."""
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origin(cls, value: str) -> str:
        # The API is called with a bearer token, so "any origin" is never what is wanted.
        if any(part.strip() == "*" for part in value.split(",")):
            raise ValueError("CORS_ORIGINS must list origins; a wildcard is not allowed")
        return value

    @model_validator(mode="after")
    def _production_needs_real_secrets(self) -> Settings:
        if self.app_env != "production":
            return self
        problems = []
        secret = self.jwt_secret.get_secret_value()
        if secret == "change-me" or len(secret) < MIN_JWT_SECRET_LENGTH:
            problems.append(f"JWT_SECRET must be set to {MIN_JWT_SECRET_LENGTH} or more characters")
        if self.demo_password.get_secret_value() == "demo":
            problems.append("DEMO_PASSWORD must not be the default")
        if problems:
            raise ValueError("APP_ENV=production: " + "; ".join(problems))
        return self

    @field_validator("model_routing", "document_reader", mode="before")
    @classmethod
    def _blank_routing_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("supabase_url", "publishable_key", mode="before")
    @classmethod
    def _blank_replica_setting_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("supabase_url")
    @classmethod
    def _replica_url_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("SUPABASE_URL must start with https:// (the project URL)")
        # Pasting the REST address instead of the project URL is a common slip.
        return value.removesuffix("/rest/v1")

    @property
    def replica_configured(self) -> bool:
        return self.supabase_url is not None and self.publishable_key is not None

    @field_validator("aws_profile", "aws_region", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # `AWS_PROFILE=` copied from .env.example arrives as "", which boto3 would treat as a
        # profile named "". A blank value means "not set".
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("s3_prefix")
    @classmethod
    def _normalise_prefix(cls, value: str) -> str:
        value = value.strip().lstrip("/")
        return value if value.endswith("/") or not value else f"{value}/"


@lru_cache
def get_settings() -> Settings:
    return Settings()

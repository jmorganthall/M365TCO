"""Application configuration.

No secrets in config files (PRD 12). The OpenRouter key lives in the encrypted
secret store (app/services/secrets.py), not here. This module holds only
non-secret operational settings, sourced from environment variables so the same
image runs on Unraid or Azure Container Apps. (Price-sheet sync reads its own
env vars in app/pricesync/config.py.)
"""

from __future__ import annotations

from typing import Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TCO_", env_file=".env", extra="ignore")

    # Persistence. SQLite for v1 single-container; swap to Postgres via this URL
    # only (SQLAlchemy keeps it a configuration change, not a code change).
    database_url: str = "sqlite:////data/tco.db"

    # Directory for the encrypted secret store and any local artifacts.
    data_dir: str = "/data"

    # SQLite journal mode for a file database. WAL (the default) suits a local
    # disk, as on Unraid. WAL needs shared memory, which network file shares
    # (Azure Files / SMB, NFS) don't provide, so a deployment whose /data is a
    # network share sets DELETE instead. Ignored for Postgres and in-memory DBs.
    sqlite_journal_mode: Literal["WAL", "DELETE", "TRUNCATE", "PERSIST"] = "WAL"

    @field_validator("sqlite_journal_mode", mode="before")
    @classmethod
    def _upper_journal_mode(cls, v):
        return v.strip().upper() if isinstance(v, str) else v

    # Master secret that unlocks the local encrypted secret store. Operator
    # supplied (env var or Docker/Unraid secret). If unset, the secret store is
    # read-only/empty and AI assist is disabled gracefully.
    master_secret: str | None = None

    # Comma-separated origins allowed to call the API cross-origin (CORS).
    # Empty (the default) adds no CORS headers at all: the built UI is served by
    # this same app and the Vite dev server proxies /api, so neither needs CORS.
    # Set only for a front end hosted on a different origin. "*" is honoured but
    # never with credentials.
    cors_origins: str = ""

    # OpenRouter model used for coverage suggestions (key comes from secret store).
    openrouter_model: str = "anthropic/claude-3.5-sonnet"
    # Default model for the pre-readout sanity check — a deliberately inexpensive
    # model, since the check is a cheap "does this make sense?" pass run often.
    # Overridable per install in Settings (GlobalDefaults.sanity_check_model);
    # empty there falls back to this.
    sanity_check_model: str = "deepseek/deepseek-chat"
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    # Default market/currency (PRD 14: US/USD assumed).
    default_market: str = "US"
    default_currency: str = "USD"

    # Build provenance, baked into the image at publish time (Dockerfile ARG ->
    # ENV). Empty on local/dev builds, which suppresses the update check.
    build_sha: str = ""       # full git sha of the running image
    build_version: str = ""   # semver like "1.2.3" when built from a v* tag, else ""
    build_ref: str = ""       # the git ref built (e.g. "refs/tags/v1.2.3" or a branch)

    # Repo the update check queries (owner/name). Matches the ghcr image slug the
    # publish workflow uses. Overridable so a fork points at its own repo.
    update_repo: str = "jmorganthall/m365tco"
    # Branch the update check treats as "latest" — the active trunk that publishes
    # :latest, NOT the repo's default branch (which may be a stale side branch).
    # An update is reported only when this branch is strictly AHEAD of the build.
    update_branch: str = "main"
    # How long to cache the "latest" lookup, in seconds (default 6h).
    update_check_ttl_seconds: int = 21600

    # One-click update. The app runs INSIDE the container it would update, so it
    # can't pull a new image and recreate itself. Instead a Watchtower instance
    # (a compose sidecar, or a shared/central Watchtower on the host) watches this
    # container and exposes an authenticated HTTP API; the "Update now" button POSTs
    # to it. This is that Watchtower's base URL (operational config). Empty disables
    # the action (the banner then just advises pulling the newest image).
    # Accepts either env name: the app-prefixed TCO_WATCHTOWER_URL or the bare
    # WATCHTOWER_URL (handy when a shared Watchtower is wired the same way across
    # several apps on one host).
    watchtower_url: str = Field(
        default="",
        validation_alias=AliasChoices("TCO_WATCHTOWER_URL", "WATCHTOWER_URL"),
    )
    # The Watchtower HTTP-API bearer token, as OPERATIONAL config from the deploy
    # environment. This is the fallback source: the encrypted secret store
    # (secrets.WATCHTOWER_API_TOKEN, entered in Settings › Secrets) is preferred and
    # wins when both are set. The env path exists so a shared, host-managed
    # Watchtower token can be injected once through the environment (e.g. from the
    # host's secret manager) instead of pasted into each app's GUI. Accepts
    # TCO_WATCHTOWER_TOKEN or the bare WATCHTOWER_TOKEN. Never commit a real value.
    watchtower_token: str = Field(
        default="",
        validation_alias=AliasChoices("TCO_WATCHTOWER_TOKEN", "WATCHTOWER_TOKEN"),
    )


settings = Settings()

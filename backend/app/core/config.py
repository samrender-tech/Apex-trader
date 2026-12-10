"""Runtime configuration, read from the environment (12-factor)."""
from functools import lru_cache
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Query parameters some hosted Postgres URLs carry that asyncpg does not
# understand (it would forward them as server settings and fail).
_DROP_PARAMS = {"channel_binding", "pgbouncer", "connect_timeout"}


def _clean_url(url: str, user: str | None = None, password: str | None = None) -> str:
    """Normalise a hosted-Postgres URL for asyncpg, optionally swapping the role."""
    parts = urlsplit(url)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in _DROP_PARAMS])
    netloc = parts.netloc
    if user is not None:
        host = netloc.rsplit("@", 1)[-1]
        netloc = f"{quote(user, safe='')}:{quote(password or '', safe='')}@{host}"
    scheme = "postgresql" if parts.scheme.startswith("postgres") else parts.scheme
    return urlunsplit((scheme, netloc, parts.path, query, parts.fragment))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="APEX_", extra="ignore")

    # --- database ---
    # The API connects as apex_app, NOT as the owner/superuser, because
    # both of those bypass Row Level Security and would defeat the whole
    # tenant-isolation design.
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "apex_trader"
    db_user: str = "apex_app"
    db_password: str = "apex_app_pw"
    db_pool_min: int = 2
    db_pool_max: int = 16

    # Elevated connection used only by the ingestion worker and the
    # end-of-day batch, which legitimately write across all tenants.
    db_admin_user: str = "apex"
    db_admin_password: str = "apex_dev_pw"

    # --- hosted database (Vercel / Neon) ---
    # When a connection URL is provided it is the OWNER connection; the
    # API's own pool reuses its host but logs in as apex_app with
    # APEX_DB_PASSWORD, so Row Level Security still applies to every
    # request. Use the direct (unpooled) URL: the per-request tenant
    # setting is session-scoped and does not survive a transaction pooler.
    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "APEX_DATABASE_URL", "DATABASE_URL_UNPOOLED",
            "POSTGRES_URL_NON_POOLING", "DATABASE_URL"))

    # Serverless mode (set automatically on Vercel): no long-running
    # ingestion task and no WebSocket hub. Prices advance on request
    # instead, and the dashboard polls.
    serverless: bool = Field(
        default=False, validation_alias=AliasChoices("APEX_SERVERLESS", "VERCEL"))
    serverless_tick_seconds: float = 4.0

    # --- auth ---
    jwt_secret: str = "change-me-in-production-this-is-a-dev-default"
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 14

    # --- market data feed ---
    # Set APEX_FINNHUB_API_KEY to use the live feed. With no key the
    # system falls back to the deterministic simulator, so the project
    # runs and demos with no network access at all.
    finnhub_api_key: str | None = None
    # auto | yahoo | finnhub | simulator.
    # "auto" picks Finnhub when a key is set, otherwise Yahoo.
    feed_provider: str = "auto"

    # Allow searching a provider for symbols this venue does not list yet,
    # and importing them into reference.instrument on demand.
    allow_instrument_import: bool = True
    # Cap how many instruments can be imported, so a runaway client cannot
    # fill the security master.
    max_instruments: int = 200
    feed_poll_seconds: float = 3.0

    # Demo mode exposes the seeded accounts on the login screen so the
    # UI always matches whatever the seeder actually created. Turn it off
    # for anything resembling production -- it lists real account emails.
    demo_mode: bool = True

    api_title: str = "Apex Trader"
    cors_origins: str = "*"

    @property
    def dsn(self) -> str:
        if self.database_url:
            return _clean_url(self.database_url, self.db_user, self.db_password)
        return (f"postgresql://{self.db_user}:{self.db_password}"
                f"@{self.db_host}:{self.db_port}/{self.db_name}")

    @property
    def admin_dsn(self) -> str:
        if self.database_url:
            return _clean_url(self.database_url)
        return (f"postgresql://{self.db_admin_user}:{self.db_admin_password}"
                f"@{self.db_host}:{self.db_port}/{self.db_name}")


@lru_cache
def get_settings() -> Settings:
    return Settings()

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-secret-change-me"  # noqa: S105
DEMO_PASSWORD = "demo-password-123"  # noqa: S105


class Settings(BaseSettings):
    # Without hide_input_in_errors, a wrong setting would write parts of the keys to the log.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    environment: str = "development"
    vercel: str = ""  # set by Vercel itself
    database_url: str = "postgresql+psycopg://gem:gem@localhost:5432/gem_bids"
    db_connections: int = 20  # the most that one process opens at the same time
    secret_key: str = DEV_SECRET

    session_hours: int = 12
    max_failed_logins: int = 5  # for one account from one network address
    max_failed_logins_per_account: int = 50  # for one account from everywhere
    lockout_minutes: int = 15
    max_failed_logins_per_address: int = 20  # from one network address, for all accounts together
    max_wrong_codes_per_day: int = 20  # phone codes after the right password, for one account

    storage_backend: str = "local"  # local | s3
    local_storage_path: Path = Path("./storage")
    s3_bucket: str = ""
    s3_endpoint_url: str | None = None
    s3_region: str = "ap-south-1"
    file_link_seconds: int = 300

    max_upload_mb: int = 50
    max_files_per_upload: int = 100
    max_import_rows: int = 20_000

    keep_bid_pdfs: bool = False  # otherwise a bid PDF is removed once it was read without problems
    downloads_path: Path | None = None  # this computer's Downloads folder, set by compose.downloads.yaml

    # Getting bids from GeM through Apify, a paid service. Without a token, bids come in by hand only.
    apify_token: SecretStr = SecretStr("")
    apify_url: str = "https://api.apify.com"  # browser tests use a stand-in

    # The two price sheets of the company. Only this address is ever asked for them.
    google_sheets_url: str = "https://docs.google.com"  # browser tests use a stand-in

    # Reading bid PDFs. "mock" gives invented answers and is for tests only.
    llm_provider: str = "anthropic"  # anthropic | mock
    llm_model: str = "claude-opus-5-6"
    anthropic_api_key: str = ""
    ai_reads_per_day: int = 50
    max_ai_pages: int = 200

    # Alerts by email. Without SMTP_HOST and EMAIL_FROM, alerts are shown in the app only.
    app_url: str = "http://localhost:3000"  # for the links in emails
    email_from: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = ""

    backup_warn_hours: int = 48  # admins are warned when no backup was reported for this long

    # Used once, by `python -m app.bootstrap`, when the database has no users.
    bootstrap_company: str = "My Company"
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""
    seed_demo_data: bool = False

    @property
    def is_production(self) -> bool:
        # A Vercel address is open to everyone, so test settings are never accepted there.
        return self.environment == "production" or bool(self.vercel)

    @model_validator(mode="after")
    def refuse_unsafe_production(self) -> "Settings":
        if self.is_production:
            if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
                raise ValueError("SECRET_KEY must be a random value of 32+ characters in production")
            if ":gem@" in self.database_url:
                raise ValueError("DB_PASSWORD must be changed in production")
            if not self.app_url.startswith("https://"):
                raise ValueError("APP_URL must start with https:// in production")
            if self.seed_demo_data:
                raise ValueError("SEED_DEMO_DATA must be off in production")
            if self.llm_provider == "mock":
                raise ValueError("LLM_PROVIDER=mock is for tests only")
            if self.smtp_password and self.smtp_security == "none":
                raise ValueError("SMTP_SECURITY=none would send the mail password unprotected")
        if self.vercel and self.storage_backend != "s3":
            raise ValueError("STORAGE_BACKEND must be s3 on Vercel, which does not keep files")
        if self.storage_backend == "s3" and not self.s3_bucket:
            raise ValueError("S3_BUCKET is required when STORAGE_BACKEND=s3")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

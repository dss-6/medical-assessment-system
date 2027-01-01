from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql://localhost/medexam"
    admin_email: str = ""
    # One-time code that lets the owner create the first admin account from the browser.
    setup_code: str = ""
    google_service_account_json: str = ""
    public_app_url: str = "http://localhost:5173"
    cookie_secure: bool = True
    session_hours: int = 24 * 7
    invite_hours: int = 72
    max_file_mb: int = 400
    enable_ocr: bool = True
    worker_enabled: bool = True
    app_timezone: str = "Asia/Kolkata"

    @property
    def sqlalchemy_url(self) -> str:
        u = self.database_url
        for p in ("postgres://", "postgresql://"):
            if u.startswith(p):
                return "postgresql+psycopg://" + u[len(p):]
        return u


@lru_cache
def settings() -> Settings:
    return Settings()

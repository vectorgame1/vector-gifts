"""Centralized, typed application configuration."""
from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    app_env: str = "development"
    bot_token: str = ""
    bot_username: str = "vctorw"
    admin_password: str = ""
    database_url: str = "sqlite+aiosqlite:///./vector_gifts.db"
    log_level: str = "INFO"
    admin_ids: list[int] = Field(default_factory=list)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

settings = get_settings()

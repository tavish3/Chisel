from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    gemini_api_key: str = ""
    rime_api_key: str = ""
    rime_tts_url: str = "https://mist.api.rime.ai/"

    postgres_user: str = "interviewer"
    postgres_password: str = "interviewer_local_pass"
    postgres_db: str = "interviewer_db"
    database_url: str = (
        "postgresql+asyncpg://interviewer:interviewer_local_pass@postgres:5432/interviewer_db"
    )
    checkpointer_db_url: str = (
        "postgresql://interviewer:interviewer_local_pass@postgres:5432/interviewer_db"
    )

    langgraph_strict_msgpack: bool = True

    jwt_secret_key: str = "change_me_to_a_long_random_hex_string"
    jwt_expire_hours: int = 24
    storage_dir: str = "/app/data"

    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "ai-self-interviewer"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

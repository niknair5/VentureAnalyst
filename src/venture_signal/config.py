from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str = "postgresql://venture:venture@localhost:5433/venture_signal"
    gemini_api_key: str = ""
    news_api_key: str = ""

    @property
    def llm_model(self) -> str:
        if self.env == "production":
            return "gemini-1.5-flash"
        return "llama3.1"

    @property
    def llm_base_url(self) -> str:
        if self.env == "production":
            return "https://generativelanguage.googleapis.com/v1beta"
        return "http://localhost:11434/v1"

    @property
    def embedding_model(self) -> str:
        return "BAAI/bge-m3"


@lru_cache
def get_settings() -> Settings:
    return Settings()

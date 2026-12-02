from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parent.parent / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    model_device: str = Field(default="cpu", pattern=r"^(cpu|cuda(?::\d+)?)$")
    base_model: str = "Qwen/Qwen2.5-Coder-3B-Instruct"
    adapter_path: Path = Path("model/e1_qlora_final")
    spider_db_path: Path = Path("database/spider")
    # Query execution is required by the CLI; set false to inspect schemas only.
    spider_execute_enabled: bool = True


@lru_cache
def get_settings() -> Settings:
    return Settings()

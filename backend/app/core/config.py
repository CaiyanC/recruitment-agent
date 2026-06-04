from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Recruitment Agent MVP"
    environment: str = "development"
    database_url: str = "sqlite:///./recruitment_agent.db"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-v4-pro"
    tesseract_cmd: str = ""
    tesseract_lang: str = "chi_sim+eng"
    pdf_ocr_max_pages: int = 8


@lru_cache
def get_settings() -> Settings:
    return Settings()

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """全部配置来自 backend/.env；缺省值只用于本机裸跑。"""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://postgres:postgres@127.0.0.1:5432/pipe"

    jwt_secret: str = "dev-only-change-me"
    jwt_expire_minutes: int = 10080

    upload_dir: Path = BACKEND_DIR / "uploads"
    max_image_mb: int = 1
    max_audio_mb: int = 5

    # —— LLM（DeepSeek / 任何 OpenAI 兼容端点）
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-chat"
    llm_timeout: int = 60
    llm_max_rounds: int = 4
    llm_max_tokens: int = 2048

    # —— AI 只读 SQL 护栏
    ai_sql_timeout_ms: int = 3000
    ai_sql_row_cap: int = 200

    @field_validator("upload_dir", mode="after")
    @classmethod
    def _absolute_upload_dir(cls, value: Path) -> Path:
        # .env 里写的是 ./uploads；不管从哪个 cwd 启动都锚到 backend/
        return value if value.is_absolute() else (BACKEND_DIR / value).resolve()

    @property
    def public_url_prefix(self) -> str:
        """本地驱动返回给前端的相对路径前缀，必须走 Vite 代理，不能带 host。"""
        return "/api/uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", populate_by_name=True)

    # LLM provider: any OpenAI-compatible endpoint. LLM_* is the primary name;
    # the old CODEX_* variables keep working so existing .env files still load.
    #   llm_api = "responses" -> POST {base_url}/responses   (OpenAI Responses API)
    #   llm_api = "chat"      -> POST {base_url}/chat/completions (Ollama, LM Studio,
    #                            OpenRouter, vLLM and most other providers)
    llm_api: Literal["responses", "chat"] = Field("responses", validation_alias=AliasChoices("LLM_API", "llm_api"))
    llm_api_key: str = Field("", validation_alias=AliasChoices("LLM_API_KEY", "CODEX_API_KEY", "llm_api_key"))
    llm_base_url: str = Field(
        "https://codex.sale/v1", validation_alias=AliasChoices("LLM_BASE_URL", "CODEX_BASE_URL", "llm_base_url")
    )
    llm_model: str = Field("gpt-6.1-sol", validation_alias=AliasChoices("LLM_MODEL", "CODEX_MODEL", "llm_model"))
    llm_timeout: float = Field(180.0, validation_alias=AliasChoices("LLM_TIMEOUT", "CODEX_TIMEOUT", "llm_timeout"))
    llm_retries: int = Field(3, validation_alias=AliasChoices("LLM_RETRIES", "CODEX_RETRIES", "llm_retries"))
    # Hard cap on LLM requests in flight for the whole process. The provider
    # limits concurrent requests per user (429 gateway_concurrency_limit), and
    # several chapters translating at once would otherwise exceed it.
    llm_concurrency: int = Field(
        4, validation_alias=AliasChoices("LLM_CONCURRENCY", "CODEX_CONCURRENCY", "llm_concurrency")
    )

    # Extra origins allowed to call the API from a browser. The SPA is served
    # by this same server, so none are needed by default; an open "*" would let
    # any website you visit drive the local API (and spend the LLM key).
    cors_origins: list[str] = []

    # Detector: ogkalu/comic-text-and-bubble-detector (RT-DETR v2, ONNX)
    detector_repo: str = "ogkalu/comic-text-and-bubble-detector"
    detector_file: str = "detector.onnx"
    # Pin a commit hash for reproducible downloads; empty = latest revision
    detector_revision: str = ""
    detector_threshold: float = 0.4
    # CoreML is available on Apple Silicon, but this detector fails at run time
    # on some pages: keep it off by default and fall back to CPU automatically.
    detector_use_coreml: bool = False

    data_dir: Path = ROOT / "data"
    models_dir: Path = ROOT / "models"

    # Max side of the page image sent to the LLM
    llm_image_side: int = 1600
    llm_image_quality: int = 80
    # Recognition already sends the page image; the translation pass works from
    # the recognized text, so it does not need the picture again.
    llm_translate_with_image: bool = False

    # Font used to typeset the translation (must have Cyrillic); empty = auto-detect
    font_path: str = ""

    # MangaDex integration
    mangadex_api: str = "https://api.mangadex.org"
    mangadex_uploads: str = "https://uploads.mangadex.org"
    mangadex_lang: str = "en"
    mangadex_user_agent: str = "MangaTranslate/1.0 (local tool)"

    # How many pages of a chapter are processed in parallel
    chapter_workers: int = 3

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()

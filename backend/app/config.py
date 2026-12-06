from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # codex.sale (OpenAI-compatible Responses API)
    codex_api_key: str = ""
    codex_base_url: str = "https://codex.sale/v1"
    codex_model: str = "gpt-6.1-sol"
    codex_timeout: float = 180.0
    codex_retries: int = 3
    # Hard cap on LLM requests in flight for the whole process. The provider
    # limits concurrent requests per user (429 gateway_concurrency_limit), and
    # several chapters translating at once would otherwise exceed it.
    codex_concurrency: int = 4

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

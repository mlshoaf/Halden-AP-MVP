import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path = ROOT
    cache_dir: Path = ROOT / ".cache"
    api_key: str = ""
    model: str = "gpt-6.1-terra"
    reasoning_effort: str = "low"
    timeout: float = 45
    concurrency: int = 4
    max_batch: int = 100
    results_db: Path = ROOT / "evaluation/results.sqlite"
    verification_mode: str = "single"

    def __post_init__(self):
        if self.verification_mode not in {"single", "two_pass"}:
            raise ValueError("AP_VERIFICATION_MODE must be single or two_pass")

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env", override=False)
        return cls(
            data_dir=Path(os.getenv("AP_DATA_DIR", str(ROOT))),
            cache_dir=Path(os.getenv("AP_CACHE_DIR", str(ROOT / ".cache"))),
            api_key=os.getenv("OPENAI_API_KEY", ""),
            model=os.getenv("OPENAI_MODEL", "gpt-6.1-terra"),
            reasoning_effort=os.getenv("OPENAI_REASONING_EFFORT", "low"),
            timeout=max(1, min(120, float(os.getenv("MODEL_TIMEOUT_SECONDS", "45")))),
            concurrency=max(1, min(16, int(os.getenv("MODEL_CONCURRENCY", "4")))),
            max_batch=max(1, min(100, int(os.getenv("MAX_BATCH_SIZE", "100")))),
            results_db=Path(os.getenv("AP_RESULTS_DB", str(ROOT / "evaluation/results.sqlite"))),
            verification_mode=os.getenv("AP_VERIFICATION_MODE", "single"),
        )

import getpass
import os
import sys
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    data_dir: Path = ROOT
    cache_dir: Path = ROOT / ".cache"
    api_key: str = field(default="", repr=False)
    model: str = "gpt-6.1-terra"
    reasoning_effort: str = "low"
    timeout: float = 45
    concurrency: int = 7
    max_batch: int = 100
    model_batch_size: int = 5
    results_db: Path = ROOT / "evaluation/results.sqlite"

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env", override=False)
        return cls(
            data_dir=Path(os.getenv("AP_DATA_DIR", str(ROOT))),
            cache_dir=Path(os.getenv("AP_CACHE_DIR", str(ROOT / ".cache"))),
            api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            model=os.getenv("OPENAI_MODEL", "gpt-6.1-terra"),
            reasoning_effort=os.getenv("OPENAI_REASONING_EFFORT", "low"),
            timeout=max(1, min(120, float(os.getenv("MODEL_TIMEOUT_SECONDS", "45")))),
            concurrency=max(1, min(16, int(os.getenv("MODEL_CONCURRENCY", "7")))),
            model_batch_size=max(1, min(20, int(os.getenv("MODEL_BATCH_SIZE", "5")))),
            max_batch=max(1, min(100, int(os.getenv("MAX_BATCH_SIZE", "100")))),
            results_db=Path(os.getenv("AP_RESULTS_DB", str(ROOT / "evaluation/results.sqlite"))),
        )

    @classmethod
    def for_cli(cls, *, allow_skip=False):
        """Only interactive commands that need credentials may prompt."""
        settings = cls.from_env()
        if settings.api_key or not sys.stdin or not sys.stdin.isatty():
            return settings
        print("Halden AP setup", file=sys.stderr, flush=True)
        print("Paste your OpenAI API key and press Enter. Input is hidden and stays in memory for this run.", file=sys.stderr, flush=True)
        if allow_skip:
            print("Press Enter without a key to preview CSV files and explore the API docs.", file=sys.stderr, flush=True)
        while True:
            try:
                with warnings.catch_warnings():
                    # Never fall back to visible input if the terminal cannot disable echo.
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    key = getpass.getpass("OpenAI API key: ").strip()
            except (getpass.GetPassWarning, OSError, EOFError):
                raise SystemExit("Hidden input is unavailable. Set OPENAI_API_KEY and restart.") from None
            if not key:
                return settings
            if key.startswith("OPENAI_API_KEY=") or not key.isascii() or not key.isprintable() or " " in key:
                print("Paste just the key value, with no variable name or spaces.", file=sys.stderr, flush=True)
                continue
            return replace(settings, api_key=key)

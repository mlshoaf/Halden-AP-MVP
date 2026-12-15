import getpass
import os
import sys
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def interactive_input():
    if not sys.stdin or not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    # Windows reports isatty() for NUL too. Only a console can take a hidden key.
    import ctypes
    import msvcrt

    handle = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong())))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = ROOT
    policy_release: Path | None = None
    cache_dir: Path = ROOT / ".cache"
    api_key: str = field(default="", repr=False)
    model: str = "gpt-6-luna"
    reasoning_effort: str = "low"
    timeout: float = 45
    concurrency: int = 7
    max_batch: int = 100
    model_batch_size: int = 5
    results_db: Path = ROOT / "evaluation/results.sqlite"

    @property
    def bulk_slots(self):
        """Keep one slot for interactive work when concurrency allows it."""
        return min(self.max_batch, max(1, self.concurrency - 1))

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env", override=False)
        return cls(
            data_dir=Path(os.getenv("AP_DATA_DIR", str(ROOT))),
            policy_release=Path(os.environ["AP_POLICY_RELEASE"]) if os.getenv("AP_POLICY_RELEASE") else None,
            cache_dir=Path(os.getenv("AP_CACHE_DIR", str(ROOT / ".cache"))),
            api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            model=os.getenv("OPENAI_MODEL", cls.model),
            reasoning_effort=os.getenv("OPENAI_REASONING_EFFORT", cls.reasoning_effort),
            timeout=max(1, min(120, float(os.getenv("MODEL_TIMEOUT_SECONDS", cls.timeout)))),
            concurrency=max(1, min(16, int(os.getenv("MODEL_CONCURRENCY", cls.concurrency)))),
            model_batch_size=max(1, min(20, int(os.getenv("MODEL_BATCH_SIZE", cls.model_batch_size)))),
            max_batch=max(1, min(100, int(os.getenv("MAX_BATCH_SIZE", cls.max_batch)))),
            results_db=Path(os.getenv("AP_RESULTS_DB", str(ROOT / "evaluation/results.sqlite"))),
        )

    @classmethod
    def for_cli(cls, *, allow_skip=False):
        """Only interactive commands that need credentials may prompt."""
        settings = cls.from_env()
        if settings.api_key or not interactive_input():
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

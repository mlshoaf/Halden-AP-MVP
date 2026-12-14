"""One-command launcher. Creates an isolated environment and installs pinned dependencies."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Use Python 3.11 or newer. The tested version is Python 3.12.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["serve", "smoke", "test", "evaluate", "spec", "rules", "confidence", "benchmark"], default="serve")
    parser.add_argument("--no-bootstrap", action="store_true", help="Use the current preconfigured Python environment")
    args, rest = parser.parse_known_args()
    if not args.no_bootstrap:
        env = ROOT / ".venv"
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.exists():
            print("First start: creating .venv in the project directory...", flush=True)
            try:
                venv.EnvBuilder(with_pip=True).create(env)
            except (OSError, subprocess.SubprocessError) as exc:
                raise SystemExit("Could not create .venv. Extract to a writable folder and install Python with venv and pip.") from exc
        lock = ROOT / "requirements.txt"
        digest = hashlib.sha256(lock.read_bytes()).hexdigest()
        stamp = env / ".requirements-sha256"
        if not stamp.exists() or stamp.read_text() != digest:
            print("Installing pinned dependencies. Internet access is required...", flush=True)
            installed = subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                                        "--cache-dir", str(ROOT / ".cache" / "pip"), "-r", str(lock)])
            if installed.returncode:
                raise SystemExit("Installation failed. Check Python version, package index access and the pip message above.")
            stamp.write_text(digest)
        return subprocess.call([str(python), str(Path(__file__).resolve()), args.command, "--no-bootstrap", *rest], cwd=ROOT)
    if args.command == "smoke":
        from ap_coder.smoke import main as smoke
        return smoke(rest)
    if args.command == "test":
        return subprocess.call([sys.executable, "-m", "pytest", *rest], cwd=ROOT)
    if args.command == "evaluate":
        return subprocess.call([sys.executable, "-m", "ap_coder.evaluate", *rest], cwd=ROOT)
    if args.command == "spec":
        return subprocess.call([sys.executable, "-m", "ap_coder.phase1_spec", *rest], cwd=ROOT)
    if args.command == "rules":
        return subprocess.call([sys.executable, "-m", "ap_coder.deterministic", *rest], cwd=ROOT)
    if args.command == "confidence":
        return subprocess.call([sys.executable, "-m", "ap_coder.confidence", *rest], cwd=ROOT)
    if args.command == "benchmark":
        return subprocess.call([sys.executable, "-m", "ap_coder.gold", *rest], cwd=ROOT)
    if rest:
        parser.error("serve accepts configuration through environment variables, not additional arguments")
    import uvicorn
    from ap_coder.config import Settings
    settings = Settings.from_env()
    port = int(os.getenv("PORT", "8000"))
    print(f"Open http://127.0.0.1:{port}/docs after startup. Press Ctrl+C to stop.", flush=True)
    if not settings.api_key:
        print("OPENAI_API_KEY is missing. Set it in your environment or .env and restart for live coding.", flush=True)
    uvicorn.run("ap_coder.api:app", host=os.getenv("HOST", "127.0.0.1"), port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

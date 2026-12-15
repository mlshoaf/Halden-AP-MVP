"""Run the Halden AP API or its checks using an isolated Python environment."""
import argparse
from datetime import date
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
COMMANDS = {
    "smoke": "ap_coder.smoke",
    "test": "pytest",
    "evaluate": "ap_coder.evaluate",
    "spec": "ap_coder.spec",
    "policy": "ap_coder.policy",
    "benchmark": "ap_coder.gold",
    "throughput": "evaluation.throughput",
}


def environment_python():
    env = ROOT / ".venv"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        print("First start: creating the local Python environment...", flush=True)
        try:
            venv.EnvBuilder(with_pip=True).create(env)
        except (OSError, subprocess.SubprocessError) as exc:
            raise SystemExit("Could not create .venv. Extract to a writable folder and install Python with venv and pip.") from exc
    lock = ROOT / "requirements.txt"
    digest = hashlib.sha256(lock.read_bytes()).hexdigest()
    stamp = env / ".requirements-sha256"
    if not stamp.exists() or stamp.read_text() != digest:
        print("Installing pinned dependencies. Internet access is required...", flush=True)
        result = subprocess.run([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                                 "--cache-dir", str(ROOT / ".cache" / "pip"), "-r", str(lock)])
        if result.returncode:
            raise SystemExit("Installation failed. Check Python version, package index access and the pip message above.")
        stamp.write_text(digest)
    return python


def serve(history_before=None):
    import uvicorn
    from ap_coder.api import create_app
    from ap_coder.config import Settings

    settings = Settings.for_cli(allow_skip=True)
    if not settings.api_key:
        print("Preview mode. API docs and file validation are available. Restart with a key to code invoices.", flush=True)
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    print(f"\nHalden AP  |  {settings.model}  |  {settings.reasoning_effort} reasoning", flush=True)
    if history_before:
        print(f"Historical examples restricted to dates before {history_before}.", flush=True)
    slots = settings.bulk_slots
    print(f"Bulk jobs: up to {settings.model_batch_size} lines per model call, {slots} concurrent calls.", flush=True)
    print(f"Open http://127.0.0.1:{port}/ for API Direct, CSV Upload and System Health.", flush=True)
    print(f"API docs: http://127.0.0.1:{port}/docs    Press Ctrl+C to stop.\n", flush=True)
    uvicorn.run(create_app(settings, history_before=history_before), host=host, port=port)
    return 0


def main(argv=None):
    if sys.version_info < (3, 11):
        raise SystemExit("Use Python 3.11 or newer. The tested version is Python 3.12.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", nargs="?", choices=["serve", *COMMANDS], default="serve")
    parser.add_argument("--no-bootstrap", action="store_true", help="Use a preconfigured Python environment")
    parser.add_argument("--history-before", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="For manual comparisons, retrieve examples strictly before this date")
    args, rest = parser.parse_known_args(argv)
    if args.history_before and args.command != "serve":
        parser.error("--history-before applies to the server only")
    if args.command == "serve" and rest:
        parser.error("Use python run.py to start. Enter a key only at the hidden prompt.")
    python = sys.executable if args.no_bootstrap else str(environment_python())
    if args.command != "serve":
        return subprocess.call([python, "-m", COMMANDS[args.command], *rest], cwd=ROOT)
    if not args.no_bootstrap:
        command = [python, str(Path(__file__).resolve()), "serve", "--no-bootstrap"]
        if args.history_before:
            command.extend(["--history-before", args.history_before.isoformat()])
        return subprocess.call(command, cwd=ROOT)
    return serve(args.history_before)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130) from None

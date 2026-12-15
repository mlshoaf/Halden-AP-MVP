"""Exercise startup and routing without storing a real key or contacting a model."""
import io
import json
import os
import subprocess
import sys
import warnings
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

import run
from ap_coder import config
from ap_coder.api import create_app
from ap_coder.config import Settings
from ap_coder.gold import main as benchmark


@pytest.fixture
def prompt(tmp_path, monkeypatch):
    monkeypatch.setenv("AP_DATA_DIR", str(run.ROOT))
    monkeypatch.setenv("AP_RESULTS_DB", str(tmp_path / "startup.sqlite"))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("AP_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(config, "interactive_input", lambda: True)
    reader = Mock(return_value="  testing-only-value  ")
    monkeypatch.setattr(config.getpass, "getpass", reader)
    return reader


def test_interactive_key_is_session_only(prompt, tmp_path, capsys):
    settings = Settings.for_cli(allow_skip=True)
    prompt.assert_called_once()
    assert settings.api_key == "testing-only-value"
    assert not os.getenv("OPENAI_API_KEY")
    assert not list(tmp_path.iterdir())
    log = capsys.readouterr()
    assert settings.api_key not in log.out + log.err + repr(settings)
    assert "hidden" in log.err


@pytest.mark.parametrize("source", ["env", "file", "both"])
def test_preconfigured_key_skips_prompt(prompt, source, tmp_path, monkeypatch):
    if source != "file":
        monkeypatch.setenv("OPENAI_API_KEY", "environment-value")
    if source != "env":
        (tmp_path / ".env").write_text("OPENAI_API_KEY=file-value\n", encoding="utf-8")
    assert Settings.for_cli().api_key == ("file-value" if source == "file" else "environment-value")
    prompt.assert_not_called()


@pytest.mark.parametrize("stream", [None, io.StringIO("never read this")])
def test_unattended_launch_never_waits_for_input(stream, monkeypatch):
    monkeypatch.setattr(sys, "stdin", stream)
    assert not config.interactive_input()
    assert stream is None or stream.tell() == 0


def test_redirected_null_device_skips_key_prompt(monkeypatch):
    with open(os.devnull, encoding="utf-8") as stream:
        monkeypatch.setattr(sys, "stdin", stream)
        assert not config.interactive_input()


def test_blank_input_keeps_docs_accessible(prompt, tmp_path):
    prompt.return_value = " "
    settings = Settings.for_cli(allow_skip=True)
    assert not settings.api_key
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["status"] == "configuration_required"
        assert "Docs only" in client.get("/openapi.json").json()["info"]["description"]
        assert client.get("/docs").status_code == 200


@pytest.mark.parametrize("invalid", ["OPENAI_API_KEY=not-the-value", "contains whitespace", "bad\x00value"])
def test_incorrect_paste_reprompts_without_echo(prompt, invalid, capsys):
    prompt.side_effect = [invalid, "corrected"]
    assert Settings.for_cli().api_key == "corrected"
    assert prompt.call_count == 2
    log = capsys.readouterr()
    assert invalid not in log.out + log.err


def test_refuse_visible_getpass_fallback(prompt):
    def unsafe_terminal(*_):
        warnings.warn("Cannot hide input", config.getpass.GetPassWarning)
        pytest.fail("Never attempt visible input")
    prompt.side_effect = unsafe_terminal
    with pytest.raises(SystemExit, match="Hidden input is unavailable"):
        Settings.for_cli()


def test_serve_receives_key_once_without_writing_it_to_environment(prompt, monkeypatch, tmp_path):
    import uvicorn
    def start(app, **kwargs):
        assert "OPENAI_API_KEY" not in os.environ
        with TestClient(app) as client:
            assert client.app.state.review_service.settings.api_key == "testing-only-value"
            health = client.get("/health").json()
            assert health["status"] == "ready"
            assert "verification_mode" not in health
            schema = client.get("/openapi.json").json()
            assert "Docs only" not in schema["info"]["description"]
            assert "testing-only-value" not in json.dumps([health, schema])
    monkeypatch.setattr(uvicorn, "run", start)
    monkeypatch.setenv("AP_CACHE_DIR", str(tmp_path))
    assert run.main(["--no-bootstrap"]) == 0
    prompt.assert_called_once()


def test_manual_history_cutoff_survives_bootstrap(prompt, monkeypatch):
    def launch(app, **kwargs):
        with TestClient(app) as client:
            assert client.get("/health").json()["history_before"] == "2026-10-01"
            assert app.state.review_service.history_before.isoformat() == "2026-10-01"

    def bootstrap(command, **kwargs):
        assert command[2:4] == ["serve", "--no-bootstrap"]
        return run.main(command[2:])

    monkeypatch.setattr(run, "environment_python", lambda: sys.executable)
    monkeypatch.setattr(subprocess, "call", bootstrap)
    monkeypatch.setattr("uvicorn.run", launch)
    assert run.main(["--history-before", "2026-10-01"]) == 0
    prompt.assert_called_once()


def test_non_serving_commands_are_dispatched_directly(prompt, monkeypatch):
    call = Mock(return_value=0)
    monkeypatch.setattr(subprocess, "call", call)
    for name, module in run.COMMANDS.items():
        assert run.main([name, "--no-bootstrap"]) == 0
        assert call.call_args.args[0] == [sys.executable, "-m", module]
    prompt.assert_not_called()


def test_smoke_entrypoint_can_be_invoked_from_launcher():
    proc = subprocess.run([sys.executable, "-m", "ap_coder.smoke", "--help"],
                          cwd=run.ROOT, capture_output=True, text=True, check=True)
    assert "--live" in proc.stdout


@pytest.mark.parametrize("args", [["compare"], ["live", "--mode", "two_pass"]])
def test_retired_benchmark_commands_fail_before_inference(prompt, args):
    with pytest.raises(SystemExit) as error:
        benchmark(args)
    assert error.value.code == 2
    prompt.assert_not_called()

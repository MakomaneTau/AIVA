import sqlite3
import subprocess
import sys
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.core import config
from app.database import connection
from app.main import app


SECRET = r"token=secret C:\private\prompt.txt"
SERVICES = {
    "fastapi", "ollama", "sqlite", "whisper", "piper", "microphone", "speakers", "tool_registry",
}
MODEL_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")


@pytest.fixture
def diagnostics(tmp_path, monkeypatch):
    db = tmp_path / "aiva # diagnostics.db"
    monkeypatch.setattr(connection, "DATABASE_PATH", db)
    voice = tmp_path / "voice"
    voice.mkdir()
    (voice / "en_GB-southern_english_female-low.onnx").write_bytes(b"fake onnx")
    (voice / "en_GB-southern_english_female-low.onnx.json").write_text(
        '{"audio": {"sample_rate": 16000}, "espeak": {"voice": "en"}, '
        '"phoneme_id_map": {"a": [1]}, "num_symbols": 2, "num_speakers": 1}', encoding="utf-8",
    )
    monkeypatch.setattr(config, "PIPER_VOICE_DIR", voice, raising=False)
    whisper = tmp_path / "whisper"
    whisper.mkdir()
    for name in MODEL_FILES:
        (whisper / name).write_bytes(b"fixture")
    monkeypatch.setattr(config, "WHISPER_MODEL", str(whisper), raising=False)

    forbidden = Mock(side_effect=AssertionError("The diagnostic started an active operation"))
    audio = SimpleNamespace(
        query_devices=Mock(return_value=[
            {"max_input_channels": 1, "max_output_channels": 0},
            {"max_input_channels": 0, "max_output_channels": 2},
        ]),
        InputStream=forbidden, RawOutputStream=forbidden, rec=forbidden, play=forbidden,
    )
    monkeypatch.setitem(sys.modules, "sounddevice", audio)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    service = routes.conversation_service
    monkeypatch.setattr(service.tool_executor, "execute", forbidden)
    monkeypatch.setattr(service.ai, "generate_response_with_tools", forbidden)
    monkeypatch.setattr(service.ai, "generate_stream_with_tools", forbidden)
    monkeypatch.setattr(service.ai, "base_url", "http://ollama.test:13200")
    monkeypatch.setattr(service.ai, "model", "custom-model:latest")
    inventory = Mock(return_value=httpx.Response(200, json={"models": [{"name": "custom-model"}]}))
    requests = []

    def respond(request):
        requests.append((request.method, str(request.url)))
        assert request.method == "GET" and not request.content
        return inventory(request)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", partial(client, transport=httpx.MockTransport(respond)))
    with TestClient(app) as test_client:
        yield SimpleNamespace(
            client=test_client, db=db, voice=voice, whisper=whisper, audio=audio,
            inventory=inventory, requests=requests, service=service,
        )
    forbidden.assert_not_called()


def report(diagnostics, overall="degraded"):
    response = diagnostics.client.get("/health/details")
    assert response.status_code == 200
    assert SECRET not in response.text
    payload = response.json()
    assert payload["status"] == overall
    assert set(payload["services"]) == SERVICES
    for service in payload["services"].values():
        assert service["status"] in {"ready", "unavailable", "unknown", "unchecked"}
        assert isinstance(service["reason"], str) and service["reason"]
    return payload["services"]


def test_health_is_lightweight_and_details_use_read_only_probes(diagnostics):
    assert diagnostics.client.get("/health").json() == {"status": "healthy", "application": "AIVA"}
    assert diagnostics.requests == []
    diagnostics.audio.query_devices.assert_not_called()
    contents = diagnostics.db.read_bytes()

    services = report(diagnostics, "healthy")
    assert all(service["status"] == "ready" for service in services.values())
    assert services["microphone"]["access"]["status"] == services["speakers"]["access"]["status"] == "unchecked"
    assert services["ollama"]["reachability"]["status"] == services["ollama"]["model"]["status"] == "ready"
    assert diagnostics.requests == [("GET", "http://ollama.test:13200/api/tags")]
    diagnostics.audio.query_devices.assert_called_once_with()
    assert diagnostics.db.read_bytes() == contents


@pytest.mark.parametrize(
    "scenario,reachability,model",
    [
        ("missing", "ready", "unavailable"),
        ("json", "ready", "unknown"),
        ("shape", "ready", "unknown"),
        ("http", "ready", "unknown"),
        ("timeout", "unavailable", "unchecked"),
        ("unreachable", "unavailable", "unchecked"),
    ],
)
def test_ollama_inventory_failures_and_recovery(diagnostics, scenario, reachability, model):
    responses = {
        "missing": httpx.Response(200, json={"models": [{"model": "different:tag"}]}),
        "json": httpx.Response(200, text=SECRET),
        "shape": httpx.Response(200, json={"models": [{}]}),
        "http": httpx.Response(503, text=SECRET),
    }
    if scenario in responses:
        diagnostics.inventory.side_effect = [responses[scenario], diagnostics.inventory.return_value]
    else:
        failure = httpx.ReadTimeout if scenario == "timeout" else httpx.ConnectError
        diagnostics.inventory.side_effect = [failure(SECRET), diagnostics.inventory.return_value]
    services = report(diagnostics)
    assert services["ollama"]["status"] != "ready"
    assert services["ollama"]["reachability"]["status"] == reachability
    assert services["ollama"]["model"]["status"] == model
    assert services["sqlite"]["status"] == "ready"
    assert report(diagnostics, "healthy")["ollama"]["status"] == "ready"


def test_sqlite_missing_with_a_live_app_does_not_create_a_file(diagnostics, tmp_path, monkeypatch):
    missing = tmp_path / "never-created.db"
    monkeypatch.setattr(connection, "DATABASE_PATH", missing)
    services = report(diagnostics, "unavailable")
    assert services["sqlite"]["status"] == "unavailable"
    assert services["fastapi"]["status"] == "ready"
    assert not missing.exists()


def test_sqlite_verifies_required_tables(diagnostics, tmp_path, monkeypatch):
    partial_db = tmp_path / "partial.db"
    with sqlite3.connect(partial_db) as db:
        db.execute("CREATE TABLE conversations(id TEXT)")
    monkeypatch.setattr(connection, "DATABASE_PATH", partial_db)
    assert report(diagnostics, "unavailable")["sqlite"]["status"] == "unavailable"


def test_database_failure_clearly_stops_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "DATABASE_PATH", tmp_path / "private-directory" / "missing.db")
    with pytest.raises(RuntimeError, match="Could not initialize AIVA's SQLite storage"):
        with TestClient(app):
            pytest.fail("Startup succeeded with broken storage")


@pytest.mark.parametrize("device", ["microphone", "speakers"])
def test_device_directions_are_independent(diagnostics, device):
    diagnostics.audio.query_devices.return_value = [
        {"max_input_channels": int(device != "microphone"), "max_output_channels": int(device != "speakers")},
    ]
    services = report(diagnostics)
    other = "speakers" if device == "microphone" else "microphone"
    assert services[device]["status"] == "unavailable"
    assert services[other]["status"] == "ready"


def test_optional_audio_import_failure_still_reports_other_results(diagnostics, monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    diagnostics.inventory.return_value = httpx.Response(200, json={"models": []})
    services = report(diagnostics)
    assert services["microphone"]["status"] == services["speakers"]["status"] == "unavailable"
    assert services["ollama"]["model"]["status"] == "unavailable"
    assert services["fastapi"]["status"] == services["sqlite"]["status"] == "ready"


@pytest.mark.parametrize("scenario", ["onnx", "config", "malformed-config"])
def test_piper_assets_use_the_configured_voice_path(diagnostics, scenario):
    onnx = next(diagnostics.voice.glob("*.onnx"))
    config_file = onnx.with_suffix(".onnx.json")
    if scenario == "malformed-config":
        config_file.write_text(SECRET, encoding="utf-8")
    else:
        (onnx if scenario == "onnx" else config_file).unlink()
    services = report(diagnostics)
    assert services["piper"]["status"] == "unavailable"
    assert services["whisper"]["status"] == "ready"


def test_whisper_unproven_assets_are_unknown(diagnostics):
    (diagnostics.whisper / "model.bin").unlink()
    assert report(diagnostics)["whisper"]["status"] == "unknown"


def test_checks_the_existing_registry_without_executing_tools(diagnostics, monkeypatch):
    registry = diagnostics.service.tool_executor.registry
    registrations = [tool for tool in registry.list_tools() if tool["name"] != "launch_application"]
    list_tools = Mock(return_value=registrations)
    monkeypatch.setattr(registry, "list_tools", list_tools)
    assert report(diagnostics)["tool_registry"]["status"] == "unavailable"
    list_tools.assert_called_once_with()

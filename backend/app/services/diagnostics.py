import re
import sqlite3
from contextlib import closing
from functools import partial
from importlib.util import find_spec
from pathlib import Path
from threading import Lock

import anyio
import httpx

from app.core import config
from app.database import connection
from app.services.ai.ollama import InvalidInventory, OllamaService
from app.services.tools.tool_setup import EXPECTED_TOOL_NAMES
from app.services.voice.audio import AudioUnavailable, get_audio
from app.services.voice.text_to_speech import piper_sample_rate


PROBE_TIMEOUT = 1.5
REQUIRED_TABLES = {"conversations", "messages", "memories", "tool_approvals"}
_AUDIO_QUERY_LOCK = Lock()
_AUDIO_ACTION = "Check your audio settings or run the local CLI with --check-audio."


def _status(status, reason, next_action=None, **checks):
    result = {"status": status, "reason": reason, **checks}
    if next_action:
        result["next_action"] = next_action
    return result


def _sqlite():
    action = "Check DATABASE_PATH and access to its directory, then restart AIVA if needed."
    try:
        uri = Path(connection.DATABASE_PATH).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
    except (OSError, sqlite3.Error, ValueError):
        return _status("unavailable", "The SQLite file could not be opened or read.", action)
    if not REQUIRED_TABLES.issubset(tables):
        return _status("unavailable", "The SQLite database is missing required tables.", action)
    return _status("ready", "The SQLite file is readable and has the required tables.")


def _registry(registry):
    names = {tool["name"] for tool in registry.list_tools()}
    if not EXPECTED_TOOL_NAMES.issubset(names):
        return _status("unavailable", "Some built-in tools are missing.", "Check the tool registrations and restart AIVA.")
    return _status("ready", "The built-in tools are registered.")


def _whisper():
    if any(find_spec(name) is None for name in ("faster_whisper", "ctranslate2", "numpy", "huggingface_hub")):
        return _status("unavailable", "The Whisper runtime is missing.", "Install AIVA's voice dependencies.")
    if config.WHISPER_MODEL == "base":
        from huggingface_hub.constants import HF_HUB_CACHE

        repository = Path(HF_HUB_CACHE) / "models--Systran--faster-whisper-base"
        try:
            with (repository / "refs" / "main").open("r", encoding="ascii") as ref:
                revision = ref.read(128).strip()
        except (OSError, UnicodeError):
            revision = ""
        model_dir = repository / "snapshots" / revision if re.fullmatch(r"[0-9a-f]{40}", revision) else None
    else:
        model_dir = Path(config.WHISPER_MODEL)
    if model_dir is not None and all(
        _nonempty_file(model_dir / name) for name in ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
    ):
        return _status("ready", "Local Whisper model files are present.")
    return _status(
        "unknown", "A complete local Whisper model could not be verified.",
        "Set AIVA_WHISPER_MODEL to a complete local model or check the base model cache.",
    )


def _nonempty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _piper():
    if find_spec("piper") is None or find_spec("onnxruntime") is None:
        return _status("unavailable", "The Piper runtime is missing.", "Install AIVA's voice dependencies.")
    model = config.PIPER_VOICE_DIR / f"{config.PIPER_VOICE}.onnx"
    action = "Restore the configured Piper voice's ONNX file and matching JSON configuration."
    if not _nonempty_file(model):
        return _status("unavailable", "The configured Piper ONNX file is missing or empty.", action)
    try:
        piper_sample_rate(model.with_suffix(".onnx.json"))
    except (OSError, ValueError):
        return _status("unavailable", "The matching Piper voice configuration is missing or invalid.", action)
    return _status("ready", "The Piper runtime, voice model and matching audio configuration are present.")


def _audio_devices():
    if not _AUDIO_QUERY_LOCK.acquire(blocking=False):
        return _audio_results("unknown", "An audio device scan is still running.")
    try:
        devices = list(get_audio().query_devices())
        return {
            name: _device_status(
                "ready" if any(device[field] > 0 for device in devices) else "unavailable",
                capability,
            )
            for name, field, capability in (
                ("microphone", "max_input_channels", "input"),
                ("speakers", "max_output_channels", "output"),
            )
        }
    except AudioUnavailable:
        return _audio_results("unavailable", "The audio runtime could not be loaded.")
    except Exception:
        return _audio_results("unknown", "Audio device enumeration failed.")
    finally:
        _AUDIO_QUERY_LOCK.release()


def _device_status(status, capability):
    reason = f"An {capability} device is listed." if status == "ready" else f"No {capability} device is listed."
    return _audio_status(status, reason)


def _audio_status(status, reason):
    return _status(status, reason, _AUDIO_ACTION, access=_status("unchecked", "Device access has not been tested."))


def _audio_results(status, reason):
    return {name: _audio_status(status, reason) for name in ("microphone", "speakers")}


def _model_tag(name):
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


async def _ollama(service: OllamaService):
    retry = "Start Ollama and verify OLLAMA_URL, then retry."
    reachability = _status("ready", "Ollama responded to the inventory request.")
    try:
        names = await service.model_inventory(PROBE_TIMEOUT)
    except (TimeoutError, httpx.TimeoutException):
        reachability = _status("unavailable", "The Ollama inventory request timed out.", retry)
    except (httpx.RequestError, httpx.InvalidURL):
        reachability = _status("unavailable", "The Ollama inventory request could not connect.", retry)
    except (InvalidInventory, httpx.HTTPStatusError):
        model = _status("unknown", "Ollama did not return a usable model inventory.", "Check the output of ollama list.")
    else:
        if _model_tag(service.model) in {_model_tag(name) for name in names}:
            model = _status("ready", "The configured model is listed.")
        else:
            model = _status(
                "unavailable", "The configured model is missing from the inventory.",
                "Run ollama list and set OLLAMA_MODEL to an installed model or install the configured model.",
            )
    if reachability["status"] != "ready":
        model = _status("unchecked", "The configured model could not be checked.")
        overall = reachability
    else:
        overall = model
    return {**overall, "reachability": reachability, "model": model}


async def health_report(ollama: OllamaService, registry) -> dict:
    services = {"fastapi": _status("ready", "FastAPI served this request.")}

    async def blocking(check, names):
        results = None
        try:
            with anyio.move_on_after(PROBE_TIMEOUT):
                results = await anyio.to_thread.run_sync(check, abandon_on_cancel=True)
        except Exception:
            pass
        if names == ("microphone", "speakers"):
            services.update(results or _audio_results("unknown", "The audio device check could not finish."))
        else:
            services[names[0]] = results or _status(
                "unknown", "The check could not finish.", "Check the local configuration and retry.",
            )

    async def inventory():
        try:
            services["ollama"] = await _ollama(ollama)
        except Exception:
            services["ollama"] = _status(
                "unknown", "The Ollama inventory check could not finish.", "Check Ollama and retry.",
                reachability=_status("unknown", "Reachability could not be determined."),
                model=_status("unchecked", "The configured model could not be checked."),
            )

    async with anyio.create_task_group() as group:
        group.start_soon(inventory)
        for check, names in (
            (_sqlite, ("sqlite",)), (_whisper, ("whisper",)), (_piper, ("piper",)),
            (partial(_registry, registry), ("tool_registry",)), (_audio_devices, ("microphone", "speakers")),
        ):
            group.start_soon(blocking, check, names)

    if services["sqlite"]["status"] != "ready":
        overall = "unavailable"
    elif any(service["status"] != "ready" for service in services.values()):
        overall = "degraded"
    else:
        overall = "healthy"
    return {"status": overall, "services": services}

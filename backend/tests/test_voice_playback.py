import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from app.services.voice import text_to_speech


def test_barge_in_terminates_piper_and_removes_partial_audio(tmp_path, monkeypatch):
    service = text_to_speech.TextToSpeechService()
    service.output_dir = tmp_path
    stop = Event()
    started = Event()
    piper_process = None
    start_process = subprocess.Popen

    def start_synthesis(command, **kwargs):
        nonlocal piper_process
        assert kwargs["stdin"].read().decode("utf-8") == "Write café in the notes."
        speech_path = Path(command[-1])
        speech_path.write_bytes(b"partial wav")
        piper_process = start_process([sys.executable, "-c", "import time; time.sleep(5)"])
        started.set()
        return piper_process

    monkeypatch.setattr(text_to_speech.subprocess, "Popen", start_synthesis)
    monkeypatch.setattr(service, "_play", lambda *args: pytest.fail("Played cancelled speech"))

    with ThreadPoolExecutor(max_workers=1) as executor:
        reply = executor.submit(service.speak, "Write **café** in the notes.", stop_event=stop)
        try:
            assert started.wait(2)
        finally:
            stop.set()
        reply.result(timeout=2)

    assert piper_process.returncode != 0
    assert not list(tmp_path.iterdir())


def test_barge_in_aborts_only_the_active_output(tmp_path, monkeypatch):
    service = text_to_speech.TextToSpeechService()
    service.output_dir = tmp_path
    stop = Event()
    calls = []

    def synthesize(text, path, stop_event):
        with wave.open(str(path), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"\x02\0" * 100)
        return True

    class OutputStream:
        def __init__(self, *, samplerate, channels, dtype, latency, callback, finished_callback):
            assert (samplerate, channels, dtype) == (16000, 1, "int16")
            self.callback = callback

        def start(self):
            calls.append("start")
            buffer = bytearray(4)
            self.callback(buffer, 2, None, None)
            assert buffer == b"\x02\0" * 2
            stop.set()

        def abort(self):
            calls.append("abort")

        def close(self):
            calls.append("close")

    monkeypatch.setattr(service, "_synthesize", synthesize)
    monkeypatch.setattr(text_to_speech.sd, "RawOutputStream", OutputStream)

    service.speak("Read the notes.", stop_event=stop)

    assert calls == ["start", "abort", "close"]
    assert not list(tmp_path.iterdir())

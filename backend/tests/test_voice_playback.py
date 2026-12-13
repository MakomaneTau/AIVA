import subprocess
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import voice_assistant
from app.services.voice import text_to_speech


@pytest.mark.parametrize("approval", [False, True])
def test_ctrl_c_during_speech_exits_without_reading_another_prompt(monkeypatch, approval):
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.tts = text_to_speech.TextToSpeechService()
    stopped = Event()
    prompts = []

    def speak(text, *, stop_event):
        if stop_event.wait(2):
            stopped.set()

    def interrupt():
        raise KeyboardInterrupt

    def enter(prompt):
        prompts.append(prompt)
        assert len(prompts) == 1
        return ""

    monkeypatch.setattr(assistant.tts, "speak", speak)
    monkeypatch.setattr(voice_assistant, "escape_pressed", interrupt)
    monkeypatch.setattr("builtins.input", enter)
    assistant.listen = lambda: "Open Chrome"
    assistant.process_message = lambda message: assistant._ask_approval("Launch Chrome?") if approval else "Hello"
    assistant.run()
    assert stopped.is_set()
    assert len(prompts) == 1


def test_escape_stops_approval_speech_and_allows_typing(monkeypatch):
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    assistant.tts = text_to_speech.TextToSpeechService()
    monkeypatch.setattr(assistant.tts, "speak", lambda text, stop_event: stop_event.wait(2))
    monkeypatch.setattr(voice_assistant, "escape_pressed", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: "reject")
    assert assistant._ask_approval("Launch Chrome?") == "reject"


def test_playback_error_is_safe_and_the_next_reply_can_play(monkeypatch, capsys):
    assistant = voice_assistant.AIVAVoiceAssistant.__new__(voice_assistant.AIVAVoiceAssistant)
    play = Mock(side_effect=[OSError(r"Device error C:\private"), None])
    assistant.tts = SimpleNamespace(speak=play)
    monkeypatch.setattr(voice_assistant, "sleep", lambda _: None)
    monkeypatch.setattr(voice_assistant, "escape_pressed", lambda: False)

    assert assistant.speak("First reply") is False
    assert assistant.speak("Second reply") is True
    assert play.call_count == 2
    output = capsys.readouterr().out
    assert "Could not play speech" in output and r"C:\private" not in output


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
    class CallbackStop(Exception):
        pass

    class PortAudioError(Exception):
        pass

    monkeypatch.setattr(text_to_speech, "get_audio", lambda: SimpleNamespace(
        RawOutputStream=OutputStream, CallbackStop=CallbackStop, PortAudioError=PortAudioError,
    ))

    service.speak("Read the notes.", stop_event=stop)

    assert calls == ["start", "abort", "close"]
    assert not list(tmp_path.iterdir())

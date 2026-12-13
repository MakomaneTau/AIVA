import sys
import wave
from collections import deque
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest

import voice_assistant
from app.services.voice import speech_to_text, text_to_speech
from app.services.voice.audio import AudioUnavailable, BLOCK_SIZE


class DeviceError(Exception):
    pass


@pytest.fixture
def assistant(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", tmp_path / "active_session.json")
    monkeypatch.setattr(voice_assistant, "escape_pressed", lambda: False)
    monkeypatch.setattr(voice_assistant, "sleep", lambda _: None)
    instance = voice_assistant.AIVAVoiceAssistant()
    instance.tts.output_dir = tmp_path / "audio"
    return instance


def enter_then_exit(monkeypatch, *messages):
    monkeypatch.setattr("builtins.input", Mock(side_effect=[*messages, EOFError]))


def test_startup_and_typed_chat_with_no_audio_runtime(tmp_path, monkeypatch, capsys):
    unavailable = Mock(side_effect=AudioUnavailable("No audio runtime"))
    monkeypatch.setattr(speech_to_text, "get_audio", unavailable)
    monkeypatch.setattr(text_to_speech, "get_audio", unavailable)
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", tmp_path / "active_session.json")
    enter_then_exit(monkeypatch, "Type this")
    assistant = voice_assistant.AIVAVoiceAssistant()
    assistant.process_message = Mock(return_value=None)
    assistant.run()

    assert assistant.stt.model is None
    unavailable.assert_not_called()
    assistant.process_message.assert_called_once_with("Type this")
    assert "AIVA is ready!" in capsys.readouterr().out


@pytest.mark.parametrize("failure", [DeviceError("no default input"), PermissionError("private microphone path")])
def test_input_open_failure_keeps_typed_chat_available(assistant, monkeypatch, capsys, failure):
    open_input = Mock(side_effect=failure)
    monkeypatch.setattr(speech_to_text, "get_audio", lambda: SimpleNamespace(InputStream=open_input))
    enter_then_exit(monkeypatch, "previous text", "", "recovery text")
    assistant.process_message = Mock(return_value=None)
    assistant.run()

    assert assistant.process_message.call_args_list == [call("previous text"), call("recovery text")]
    open_input.assert_called_once()
    output = capsys.readouterr().out
    assert "Could not use voice input" in output
    assert str(failure) not in output


def test_input_stream_closes_when_start_is_denied(assistant, monkeypatch):
    stream = Mock()
    stream.start.side_effect = PermissionError("capture denied")
    stream.__enter__ = Mock(side_effect=stream.start)
    stream.__exit__ = Mock(side_effect=stream.close)
    monkeypatch.setattr(speech_to_text, "get_audio", lambda: SimpleNamespace(InputStream=Mock(return_value=stream)))
    with pytest.raises(PermissionError):
        assistant.listen()
    stream.close.assert_called_once_with()


def test_disconnect_during_capture_discards_buffer_and_recovers(assistant, monkeypatch, capsys):
    transcribe = Mock(return_value="stale approval or chat")
    monkeypatch.setattr(assistant.stt, "transcribe", transcribe)
    closed = Mock()
    callbacks = {}
    ticks = deque(range(100))
    monkeypatch.setattr(voice_assistant, "monotonic", lambda: ticks.popleft())

    class InputStream:
        def __init__(self, **options):
            callbacks.update(options)

        def start(self):
            for _ in range(2):
                callbacks["callback"](np.ones((BLOCK_SIZE, 1)), BLOCK_SIZE, None, None)

        def close(self):
            closed()

        def __enter__(self):
            self.start()

        def __exit__(self, *_):
            self.close()

    def disconnect_after_first_block(block):
        if finished := callbacks.get("finished_callback"):
            finished()
        if detector.feed.call_count == 1:
            return True, None
        return False, block

    detector = SimpleNamespace(feed=Mock(side_effect=disconnect_after_first_block))
    monkeypatch.setattr(voice_assistant, "VoiceActivityDetector", lambda: detector)
    monkeypatch.setattr(speech_to_text, "get_audio", lambda: SimpleNamespace(InputStream=InputStream))
    enter_then_exit(monkeypatch, "", "recovery text")
    assistant.process_message = Mock(return_value=None)
    assistant.run()

    transcribe.assert_not_called()
    assistant.process_message.assert_called_once_with("recovery text")
    closed.assert_called_once_with()
    assert "Could not use voice input" in capsys.readouterr().out


def test_stalled_capture_after_speech_onset_has_a_deadline(assistant, monkeypatch):
    mic = Mock()
    ticks = iter(range(20))
    mic.read.side_effect = [object(), *([None] * 10), AssertionError("capture did not time out")]
    context = Mock()
    context.__enter__ = Mock(return_value=mic)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(assistant.stt, "open_microphone", lambda: context)
    monkeypatch.setattr(voice_assistant, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(voice_assistant, "VoiceActivityDetector", lambda: SimpleNamespace(feed=lambda _: (True, None)))
    with pytest.raises(AudioUnavailable, match="stopped delivering"):
        assistant.listen()
    context.__exit__.assert_called_once()


def test_missing_whisper_assets_during_normal_listening_preserves_text_chat(assistant, monkeypatch, capsys):
    loader = Mock(side_effect=FileNotFoundError("private Whisper model path"))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=loader))
    mic = SimpleNamespace(read=lambda: object())
    monkeypatch.setattr(assistant.stt, "open_microphone", lambda: nullcontext(mic))
    monkeypatch.setattr(voice_assistant, "VoiceActivityDetector", lambda: SimpleNamespace(feed=lambda block: (True, block)))
    enter_then_exit(monkeypatch, "", "typed recovery")
    assistant.process_message = Mock(return_value=None)
    assistant.run()

    loader.assert_called_once()
    assert assistant.stt.model is None
    assistant.process_message.assert_called_once_with("typed recovery")
    assert "private Whisper model path" not in capsys.readouterr().out


@pytest.mark.parametrize("reply,typed,expected", [
    (FileNotFoundError("private Whisper model"), "r", "reject"),
    ("approve if it is safe", "skip", None),
])
def test_approval_input_failure_or_ambiguity_falls_back_to_keyboard(
    assistant, monkeypatch, capsys, reply, typed, expected,
):
    # A full utterance is available, and the microphone is closed before Whisper runs.
    mic = SimpleNamespace(read=lambda: object())
    context = Mock()
    context.__enter__ = Mock(return_value=mic)
    context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(assistant.stt, "open_microphone", lambda: context)
    monkeypatch.setattr(voice_assistant, "VoiceActivityDetector", lambda: SimpleNamespace(feed=lambda block: (True, block)))
    model = Mock()
    if isinstance(reply, Exception):
        model.side_effect = reply
    else:
        model.return_value = ([SimpleNamespace(text=reply)], None)
    monkeypatch.setattr(assistant.stt, "model", SimpleNamespace(transcribe=model))
    monkeypatch.setattr(assistant.tts, "speak", Mock())
    keyboard = Mock(return_value=typed)
    monkeypatch.setattr("builtins.input", keyboard)
    assert assistant._ask_approval("Create a folder?") == expected
    keyboard.assert_called_once()
    context.__exit__.assert_called_once()
    assert "private Whisper model" not in capsys.readouterr().out


def write_wav(path, frames=b"\x01\x00" * 8):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(frames)


@pytest.mark.parametrize("failure", ["piper", "malformed", "empty", "no-output", "output-denied", "output-start"])
def test_playback_failures_keep_printed_reply_and_clean_up(assistant, monkeypatch, capsys, failure):
    process = Mock(returncode=int(failure == "piper"))
    process.poll.return_value = process.returncode
    process.__enter__ = Mock(return_value=process)
    process.__exit__ = Mock(return_value=False)
    output = Mock()
    output.start.side_effect = DeviceError("private speaker hardware details")
    output_open = Mock(return_value=output)
    if failure == "no-output":
        output_open.side_effect = DeviceError("no default output")
    elif failure == "output-denied":
        output_open.side_effect = PermissionError("private speaker hardware details")
    monkeypatch.setattr(text_to_speech, "get_audio", lambda: SimpleNamespace(
        PortAudioError=DeviceError, RawOutputStream=output_open,
    ))
    input_open = Mock()
    monkeypatch.setattr(assistant.stt, "open_microphone", input_open)
    frames = [
        {"type": "session", "session_id": "test-session"},
        {"type": "token", "content": "The answer is still available."},
        {"type": "done"},
    ]
    monkeypatch.setattr(voice_assistant, "chat_events", lambda _: iter(frames))
    response = Mock(is_success=True)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    backend = Mock(return_value=response)
    monkeypatch.setattr(voice_assistant.httpx, "stream", backend)
    enter_then_exit(monkeypatch, "Question")

    def popen(command, **kwargs):
        target = Path(command[-1])
        if failure in {"piper", "malformed"}:
            target.write_bytes(b"partial or invalid WAV")
        else:
            write_wav(target, b"" if failure == "empty" else b"\x01\x00" * 8)
        return process

    monkeypatch.setattr(text_to_speech.subprocess, "Popen", popen)
    assistant.run()
    console = capsys.readouterr().out
    assert "The answer is still available." in console
    assert "Could not play speech" in console
    assert "private speaker hardware details" not in console
    assert not list(assistant.tts.output_dir.iterdir())
    backend.assert_called_once()
    input_open.assert_not_called()
    process.__exit__.assert_called_once()
    if failure == "output-start":
        output.close.assert_called_once()
    elif failure in {"no-output", "output-denied"}:
        output_open.assert_called_once()
    else:
        output_open.assert_not_called()


def test_failed_approval_playback_does_not_open_mic(assistant, monkeypatch, capsys):
    microphone = Mock()
    monkeypatch.setattr(assistant.stt, "open_microphone", microphone)
    monkeypatch.setattr(assistant.tts, "_synthesize", Mock(side_effect=OSError("private Piper details")))
    monkeypatch.setattr("builtins.input", Mock(side_effect=EOFError))

    assert assistant._ask_approval("Create a folder?") is None
    microphone.assert_not_called()
    assert not list(assistant.tts.output_dir.iterdir())
    console = capsys.readouterr().out
    assert "Create a folder?" in console and "Could not play speech" in console
    assert "private Piper details" not in console


def test_stalled_piper_is_killed_and_partial_output_removed(assistant, monkeypatch):
    process = Mock()
    process.poll.return_value = None
    process.__enter__ = Mock(return_value=process)
    process.__exit__ = Mock(return_value=False)
    ticks = iter([0, 121])

    def popen(command, **kwargs):
        Path(command[-1]).write_bytes(b"partial WAV")
        return process

    monkeypatch.setattr(text_to_speech.subprocess, "Popen", popen)
    monkeypatch.setattr(text_to_speech, "monotonic", lambda: next(ticks))
    with pytest.raises(AudioUnavailable, match="Piper synthesis timed out"):
        assistant.tts.speak("Reply", stop_event=Event())
    process.kill.assert_called_once_with()
    process.__exit__.assert_called_once()
    assert not list(assistant.tts.output_dir.iterdir())


def test_stalled_output_aborts_closes_and_removes_wav(assistant, monkeypatch):
    stream = Mock()
    monkeypatch.setattr(text_to_speech, "get_audio", lambda: SimpleNamespace(
        PortAudioError=DeviceError, RawOutputStream=Mock(return_value=stream),
    ))
    now = 0
    monkeypatch.setattr(text_to_speech, "monotonic", lambda: now, raising=False)

    class StopEvent(Event):
        def wait(self, timeout):
            nonlocal now
            now += 1
            if now >= 15:
                pytest.fail("The output wait did not time out")
            return False

    def synthesize(text, path, stop_event):
        write_wav(path)
        return True

    monkeypatch.setattr(assistant.tts, "_synthesize", synthesize)
    with pytest.raises(AudioUnavailable, match="stopped delivering"):
        assistant.tts.speak("Reply", stop_event=StopEvent())
    assert stream.method_calls == [call.start(), call.abort(), call.close()]
    assert not list(assistant.tts.output_dir.iterdir())

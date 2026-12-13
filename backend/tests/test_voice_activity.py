import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from app.services.voice import speech_to_text, voice_activity


BLOCK_SIZE = voice_activity.BLOCK_SIZE


def test_silero_rejects_noise_and_detects_recorded_speech():
    detector = voice_activity.VoiceActivityDetector()
    noise = np.random.default_rng(42).normal(0, 0.03, (32, BLOCK_SIZE)).astype("float32")
    for block in noise:
        assert detector.feed(block) == (False, None)

    sample_path = Path(__file__).resolve().parents[1] / "aiva_test.wav"
    with wave.open(str(sample_path)) as sample:
        audio = np.frombuffer(sample.readframes(sample.getnframes()), dtype="<i2")
    audio = audio.astype("float32") / 32768

    padded_audio = np.pad(audio, (0, BLOCK_SIZE * 32 + (-len(audio) % BLOCK_SIZE)))
    onsets = []
    utterances = []
    for block in padded_audio.reshape(-1, BLOCK_SIZE):
        started, utterance = detector.feed(block)
        onsets.append(started)
        if utterance is not None:
            utterances.append(utterance)

    assert sum(onsets) == len(utterances) == 1
    assert len(utterances[0]) >= len(audio)


def test_short_noise_bursts_are_ignored_and_normal_pauses_keep_the_turn(monkeypatch):
    detector = voice_activity.VoiceActivityDetector()
    speak = np.ones(BLOCK_SIZE, dtype=np.float32)
    pause = np.zeros_like(speak)
    monkeypatch.setattr(
        detector, "_latest_block_has_speech", lambda: bool(detector._recent_blocks[-1][0])
    )

    for block in [speak] * 2 + [pause] * 4:
        assert detector.feed(block) == (False, None)

    for block in [speak] * 3:
        assert detector.feed(block) == (False, None)
    assert detector.feed(speak) == (True, None)

    for block in [pause] * 10 + [speak] * 4 + [pause] * 24:
        assert detector.feed(block) == (False, None)

    started, utterance = detector.feed(pause)
    assert started is False
    np.testing.assert_array_equal(
        utterance,
        np.concatenate([pause] * 4 + [speak] * 4 + [pause] * 10 + [speak] * 4 + [pause] * 25),
    )


def test_continuous_speech_cannot_grow_without_limit(monkeypatch):
    detector = voice_activity.VoiceActivityDetector()
    monkeypatch.setattr(detector, "_latest_block_has_speech", lambda: True)
    monkeypatch.setattr(voice_activity, "_MAX_UTTERANCE_BLOCKS", 10)
    speak = np.ones(BLOCK_SIZE, dtype=np.float32)

    for _ in range(9):
        _, utterance = detector.feed(speak)
        assert utterance is None

    started, utterance = detector.feed(speak)
    assert started is False
    assert len(utterance) == 10 * BLOCK_SIZE
    assert detector.feed(speak) == (False, None)


def test_microphone_stream_collects_copied_mono_blocks(monkeypatch):
    class InputStream:
        def __init__(self, **options):
            self.options = options

        def __enter__(self):
            assert self.options["samplerate"] == 16_000
            assert self.options["blocksize"] == BLOCK_SIZE
            assert self.options["channels"] == 1
            buffer = np.ones((BLOCK_SIZE, 1), dtype=np.float32)
            self.options["callback"](buffer, BLOCK_SIZE, None, None)
            buffer.fill(0)

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(speech_to_text, "get_audio", lambda: SimpleNamespace(InputStream=InputStream))
    service = speech_to_text.SpeechToTextService.__new__(speech_to_text.SpeechToTextService)
    with service.open_microphone() as microphone:
        np.testing.assert_array_equal(microphone.read(timeout=0), np.ones(BLOCK_SIZE))
        assert microphone.read(timeout=0) is None

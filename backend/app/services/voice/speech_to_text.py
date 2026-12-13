from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from queue import Empty, Full, Queue
from typing import TYPE_CHECKING

from app.core import config
from app.core.timings import measure
from app.services.voice.audio import BLOCK_SIZE, SAMPLE_RATE, get_audio

if TYPE_CHECKING:
    import numpy as np


class Microphone:
    """Buffer a bounded amount of mono audio from the input stream."""

    def __init__(self):
        # Keep several seconds of follow-up speech while Whisper finishes a turn.
        self._blocks: Queue[np.ndarray] = Queue(maxsize=8 * SAMPLE_RATE // BLOCK_SIZE)

    def receive(self, indata, _frames, _time_info, _status) -> None:
        # PortAudio reuses its input buffer after the callback returns.
        block = indata[:, 0].copy()
        try:
            self._blocks.put_nowait(block)
        except Full:
            # Keep the freshest audio if the consumer temporarily falls behind.
            try:
                self._blocks.get_nowait()
            except Empty:
                pass
            self._blocks.put_nowait(block)

    def read(self, timeout: float = 0.05) -> np.ndarray | None:
        try:
            return self._blocks.get(timeout=timeout)
        except Empty:
            return None


class SpeechToTextService:
    def __init__(self, model_size=None):
        self.model_size = model_size or config.WHISPER_MODEL
        self.model = None

    @contextmanager
    def open_microphone(self) -> Iterator[Microphone]:
        sd = get_audio()
        microphone = Microphone()
        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            blocksize=BLOCK_SIZE,
            channels=1,
            dtype="float32",
            callback=microphone.receive,
        ):
            yield microphone

    def record_audio(self, duration=5, sample_rate=SAMPLE_RATE):
        sd = get_audio()
        print("Listening... Speak now!")

        audio = sd.rec(
            int(duration * sample_rate),
            samplerate=sample_rate,
            channels=1,
            dtype="float32"
        )

        sd.wait()

        print("Recording complete.")
        return audio.flatten()

    def transcribe(self, audio):
        with measure("transcription"):
            if self.model is None:
                from faster_whisper import WhisperModel

                print("Loading Whisper model...")
                self.model = WhisperModel(self.model_size, device="cpu", compute_type="int8")
            segments, _ = self.model.transcribe(audio, language="en", vad_filter=True)
            return " ".join(segment.text.strip() for segment in segments)

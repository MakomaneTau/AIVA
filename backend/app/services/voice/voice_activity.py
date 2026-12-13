from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

from app.services.voice.audio import BLOCK_SIZE, SAMPLE_RATE

if TYPE_CHECKING:
    import numpy as np

BLOCK_DURATION_MS = 1000 * BLOCK_SIZE // SAMPLE_RATE

_PRE_ROLL_BLOCKS = 8
_SPEECH_START_BLOCKS = 4
_SILENCE_END_BLOCKS = 800 // BLOCK_DURATION_MS
_MAX_UTTERANCE_BLOCKS = 30_000 // BLOCK_DURATION_MS


class VoiceActivityDetector:
    """Detect speech onset and collect complete microphone utterances."""

    def __init__(self):
        self._recent_blocks: deque[np.ndarray] = deque(maxlen=_PRE_ROLL_BLOCKS)
        self._utterance: list[np.ndarray] = []
        self._speech_blocks = 0
        self._quiet_blocks = 0

    def reset(self) -> None:
        self._recent_blocks.clear()
        self._utterance.clear()
        self._speech_blocks = 0
        self._quiet_blocks = 0

    def feed(self, block: np.ndarray) -> tuple[bool, np.ndarray | None]:
        """Return speech onset once, then the collected audio at the endpoint."""
        self._recent_blocks.append(block)
        speech = self._latest_block_has_speech()

        if not self._utterance:
            self._speech_blocks = self._speech_blocks + 1 if speech else 0
            if self._speech_blocks < _SPEECH_START_BLOCKS:
                return False, None
            self._utterance.extend(self._recent_blocks)
            return True, None

        self._utterance.append(block)
        self._quiet_blocks = 0 if speech else self._quiet_blocks + 1
        if (
            self._quiet_blocks < _SILENCE_END_BLOCKS
            and len(self._utterance) < _MAX_UTTERANCE_BLOCKS
        ):
            return False, None

        import numpy as np

        utterance = np.concatenate(self._utterance)
        self.reset()
        return False, utterance

    def _latest_block_has_speech(self) -> bool:
        import numpy as np
        from faster_whisper.vad import get_speech_timestamps

        # Silero uses recent audio as context for classifying the current block.
        recent_audio = np.concatenate(self._recent_blocks)
        segments = get_speech_timestamps(
            recent_audio,
            sampling_rate=SAMPLE_RATE,
            min_silence_duration_ms=BLOCK_DURATION_MS,
            speech_pad_ms=0,
        )
        return bool(segments and segments[-1]["end"] > len(recent_audio) - BLOCK_SIZE)

import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event
from time import monotonic

from app.core import config
from app.core.timings import get_timings, measure
from app.services.voice.audio import AudioUnavailable, get_audio


PIPER_TIMEOUT = 120
OUTPUT_STALL_TIMEOUT = 5


def piper_sample_rate(config_file: Path) -> int:
    with config_file.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError("The Piper voice configuration is too large.")
    try:
        voice = json.loads(data)
        sample_rate = voice["audio"]["sample_rate"]
        dimensions = (sample_rate, voice["num_symbols"], voice["num_speakers"])
        phonemes = voice["phoneme_id_map"]
        espeak_voice = voice["espeak"]["voice"]
    except (KeyError, TypeError):
        raise ValueError("The Piper voice configuration is incomplete.") from None
    if (any(type(value) is not int or value <= 0 for value in dimensions)
            or not isinstance(phonemes, dict) or not isinstance(espeak_voice, str)):
        raise ValueError("The Piper voice configuration is invalid.")
    return sample_rate


class TextToSpeechService:
    def __init__(self, voice=None):
        self.voice = voice or config.PIPER_VOICE
        self.output_dir = Path("audio")

    def generate_speech(self, text: str) -> Path:
        self.output_dir.mkdir(exist_ok=True)
        output_file = self.output_dir / "aiva_response.wav"
        with TemporaryDirectory(dir=self.output_dir) as directory:
            temporary_output = Path(directory) / output_file.name
            self._synthesize(text, temporary_output, Event())
            temporary_output.replace(output_file)
        return output_file

    def _synthesize(self, text: str, output_file: Path, stop_event: Event) -> bool:
        if stop_event.is_set():
            return False

        command = [
            sys.executable, "-m", "piper",
            "--model", self.voice,
            "--data-dir", str(config.PIPER_VOICE_DIR),
            "--output_file", str(output_file),
        ]

        # A file lets Piper read UTF-8 without blocking this thread on a pipe write.
        with TemporaryFile() as piper_input:
            piper_input.write(text.encode("utf-8"))
            piper_input.seek(0)
            with measure("synthesis") as span:
                with subprocess.Popen(
                    command,
                    stdin=piper_input,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                ) as process:
                    try:
                        deadline = monotonic() + PIPER_TIMEOUT
                        while process.poll() is None:
                            if stop_event.wait(0.025):
                                break
                            if monotonic() >= deadline:
                                raise AudioUnavailable("Piper synthesis timed out.")
                        if stop_event.is_set():
                            if span:
                                span.status = "cancelled"
                            return False
                        if process.returncode:
                            raise subprocess.CalledProcessError(process.returncode, command)
                        return True
                    finally:
                        if process.poll() is None:
                            process.kill()

    def speak(self, text: str, *, stop_event: Event | None = None):
        # Strip Markdown bullets and headings at the start of each line.
        spoken_text = re.sub(r"(?m)^[ \t]*(?:\*|#{1,6})[ \t]+", "", text)

        # Strip emphasis markers at the edges of words, including an unpaired **.
        spoken_text = re.sub(
            r"(?<![\w*])\*{1,2}(?=[^\s*])|(?<=[^\s*])\*{1,2}(?![\w*])",
            "",
            spoken_text,
        )

        if not spoken_text.strip():
            return

        if stop_event is None:
            stop_event = Event()
        if not stop_event.is_set():
            self.output_dir.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=self.output_dir) as directory:
                audio_file = Path(directory) / "response.wav"
                if self._synthesize(spoken_text, audio_file, stop_event):
                    self._play(audio_file, stop_event)

    def _play(self, audio_file: Path, stop_event: Event):
        if stop_event.is_set():
            return

        try:
            with wave.open(str(audio_file), "rb") as wav_file:
                frames = wav_file.getnframes()
                sample_rate = wav_file.getframerate()
                channels = wav_file.getnchannels()
                if not frames or wav_file.getsampwidth() != 2:
                    raise wave.Error("Expected non-empty 16-bit PCM audio.")
                audio = wav_file.readframes(frames)
                if len(audio) != frames * channels * 2:
                    raise wave.Error("The WAV ended before all frames were read.")
        except (wave.Error, EOFError) as error:
            raise RuntimeError("Piper returned an invalid WAV file.") from error

        if stop_event.is_set():
            return

        sd = get_audio()
        timings = get_timings()
        finished = Event()
        offset = 0
        last_buffer = monotonic()

        def fill_buffer(outdata, frame_count, time_info, status):
            nonlocal offset, last_buffer
            end = offset + len(outdata)
            outdata[:] = audio[offset:end].ljust(len(outdata), b"\0")
            if timings and offset == 0 and end:
                timings.mark_first_audio()
            offset = end
            last_buffer = monotonic()
            if offset >= len(audio):
                raise sd.CallbackStop

        # Abort only this output stream on cancellation or stalled playback.
        try:
            stream = sd.RawOutputStream(
                samplerate=sample_rate,
                channels=channels,
                dtype="int16",
                latency="low",
                callback=fill_buffer,
                finished_callback=finished.set,
            )
            try:
                if stop_event.is_set():
                    return
                last_buffer = monotonic()
                stream.start()
                while not finished.is_set():
                    if stop_event.wait(0.025):
                        stream.abort()
                        return
                    if not finished.is_set() and monotonic() - last_buffer >= OUTPUT_STALL_TIMEOUT:
                        stream.abort()
                        raise AudioUnavailable("The output stream stopped delivering audio.")
                if not stop_event.is_set() and offset < len(audio):
                    raise AudioUnavailable("The output stream closed before playback completed.")
            finally:
                stream.close()
        except sd.PortAudioError as error:
            raise RuntimeError("The audio output stream is unavailable.") from error

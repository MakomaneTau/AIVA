import os
import re
import subprocess
import sys
from pathlib import Path
import winsound


class TextToSpeechService:
    def __init__(self, voice="en_GB-southern_english_female-low"):
        self.voice = voice
        self.output_dir = Path("audio")
        self.output_dir.mkdir(exist_ok=True)

    def generate_speech(self, text: str) -> Path:
        output_file = self.output_dir / "aiva_response.wav"

        subprocess.run(
            [
                sys.executable, "-m", "piper",
                "--model", self.voice,
                "--data-dir", str(Path(__file__).resolve().parents[3]),
                "--output_file", str(output_file)
            ],
            input=text,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=True
        )

        return output_file

    def speak(self, text: str):
        # Strip Markdown bullets and headings at the start of each line.
        spoken_text = re.sub(r"(?m)^[ \t]*(?:\*|#{1,6})[ \t]+", "", text)

        # Strip emphasis markers at the edges of words, including an unpaired **.
        spoken_text = re.sub(
            r"(?<![\w*])\*{1,2}(?=[^\s*])|(?<=[^\s*])\*{1,2}(?![\w*])",
            "",
            spoken_text,
        )

        audio_file = self.generate_speech(spoken_text)

        winsound.PlaySound(
            str(audio_file.resolve()),
            winsound.SND_FILENAME
        )

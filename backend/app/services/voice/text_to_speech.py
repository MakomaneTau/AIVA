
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
            text=True,
            check=True
        )

        return output_file

    def speak(self, text: str):
        audio_file = self.generate_speech(text)

        winsound.PlaySound(
            str(audio_file.resolve()),
            winsound.SND_FILENAME
        )

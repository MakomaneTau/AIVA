import sounddevice as sd
from faster_whisper import WhisperModel


class SpeechToTextService:
    def __init__(self, model_size="base"):
        print(f"Loading Whisper model: {model_size}")

        self.model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8"
        )

    def record_audio(self, duration=5, sample_rate=16000):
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
        segments, info = self.model.transcribe(
            audio,
            language="en",
            vad_filter=True
        )

        text = " ".join(segment.text.strip() for segment in segments)

        return text

from app.services.voice.speech_to_text import SpeechToTextService


def main():
    assistant = SpeechToTextService(model_size="base")

    audio = assistant.record_audio(duration=5)

    text = assistant.transcribe(audio)

    print("\nYou said:")
    print(text)


if __name__ == "__main__":
    main()

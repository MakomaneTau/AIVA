from app.services.voice.text_to_speech import TextToSpeechService


def main():
    tts = TextToSpeechService()
    tts.speak(
        "Hello! I am AIVA. "
        "My voice system is now operational."
    )


if __name__ == "__main__":
    main()

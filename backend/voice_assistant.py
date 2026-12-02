
import httpx

from app.services.voice.speech_to_text import SpeechToTextService
from app.services.voice.text_to_speech import TextToSpeechService


API_URL = "http://127.0.0.1:8000/api/chat"


class AIVAVoiceAssistant:
    def __init__(self):
        print("Initializing AIVA voice assistant...")

        self.stt = SpeechToTextService(model_size="base")
        self.tts = TextToSpeechService()

        self.session_id = None

        print("AIVA is ready!")

    def listen(self):
        audio = self.stt.record_audio(duration=5)

        text = self.stt.transcribe(audio)

        return text.strip()

    def process_message(self, message):
        try:
            response = httpx.post(
                API_URL,
                json={
                    "message": message,
                    "session_id": self.session_id
                },
                timeout=180.0
            )

            response.raise_for_status()

            data = response.json()

            self.session_id = data["session_id"]

            return data["response"]

        except httpx.RequestError as error:
            print(f"Connection error: {error}")
            return None

        except httpx.HTTPStatusError as error:
            print(f"Backend error: {error.response.text}")
            return None

    def run(self):
        print("\n================================")
        print("       AIVA VOICE ASSISTANT")
        print("================================")
        print("Press ENTER to speak.")
        print("Say 'exit' or 'quit' to stop.\n")

        try:
            while True:
                input("Press ENTER when you're ready...")

                print("\nAIVA is listening...")

                user_message = self.listen()

                if not user_message:
                    print("I couldn't understand that. Try again.")
                    continue

                print(f"\nYou: {user_message}")

                if user_message.lower() in ["exit", "quit", "stop"]:
                    self.tts.speak("Goodbye! Talk to you later.")
                    break

                print("\nAIVA is thinking...")

                answer = self.process_message(user_message)

                if answer:
                    print(f"\nAIVA: {answer}\n")
                    self.tts.speak(answer)

        except KeyboardInterrupt:
            print("\nShutting down AIVA...")


if __name__ == "__main__":
    assistant = AIVAVoiceAssistant()
    assistant.run()

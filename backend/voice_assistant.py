
import json
import subprocess
from pathlib import Path

import httpx

from app.services.voice.speech_to_text import SpeechToTextService
from app.services.voice.text_to_speech import TextToSpeechService


API_URL = "http://127.0.0.1:8000"
CHAT_URL = f"{API_URL}/api/chat"
SESSION_URL = f"{API_URL}/api/conversations"

SESSION_FILE = Path(__file__).parent / "active_session.json"


class AIVAVoiceAssistant:

    def __init__(self):
        print("Initializing AIVA...")

        self.stt = SpeechToTextService(model_size="base")
        self.tts = TextToSpeechService()

        self.session_id = None

        self.load_active_session()

        print("AIVA is ready!")

    def load_active_session(self):
        """Restore the previously active conversation."""

        if not SESSION_FILE.exists():
            print("No previous conversation found.")
            return

        try:
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            saved_id = data.get("session_id")

            if not saved_id:
                return

            response = httpx.get(
                f"{SESSION_URL}/{saved_id}",
                timeout=10.0
            )

            if response.status_code == 404:
                print("Previous conversation no longer exists.")
                return

            response.raise_for_status()

            self.session_id = saved_id
            print("Resumed your saved conversation.")

        except (httpx.RequestError, httpx.HTTPStatusError) as error:
            print(f"Could not restore conversation: {error}")

        except (json.JSONDecodeError, OSError) as error:
            print(f"Could not read saved session: {error}")

    def save_active_session(self):
        """Persist the active conversation ID."""

        data = {
            "session_id": self.session_id
        }

        SESSION_FILE.write_text(
            json.dumps(data, indent=4),
            encoding="utf-8"
        )

    def clear_active_session(self):
        """Start a fresh conversation."""

        self.session_id = None

        if SESSION_FILE.exists():
            SESSION_FILE.unlink()

        print("A new conversation has been started.")

    def listen(self):
        audio = self.stt.record_audio(duration=5)
        return self.stt.transcribe(audio).strip()

    def process_message(self, message):
        try:
            response = httpx.post(
                CHAT_URL,
                json={
                    "message": message,
                    "session_id": self.session_id
                },
                timeout=180.0
            )

            response.raise_for_status()

            data = response.json()

            self.session_id = data["session_id"]
            self.save_active_session()

            return data["response"]

        except httpx.RequestError as error:
            print(f"Connection error: {error}")
            return None

        except httpx.HTTPStatusError as error:
            print(f"Backend error: {error.response.text}")
            return None

    def speak(self, text: str):
        try:
            self.tts.speak(text)
        except (OSError, RuntimeError, UnicodeError, subprocess.CalledProcessError) as error:
            print(f"Could not play speech. {error}")

    def run(self):
        print("\n================================")
        print("       AIVA VOICE ASSISTANT")
        print("================================")
        print("Press ENTER to speak.")
        print("Say 'new conversation' to start fresh.")
        print("Say 'previous conversation' to hear your prompts from the most recent other chat.")
        print("Say 'previous conversations' to list your saved chats by title and date.")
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

                command = user_message.lower().strip()

                if command in ["exit", "quit", "stop"]:
                    self.speak("Goodbye! Talk to you later.")
                    break

                if command in [
                    "new conversation",
                    "start a new conversation"
                ]:
                    self.clear_active_session()
                    self.speak("Of course. Let's start a new conversation.")
                    continue

                print("\nAIVA is thinking...")

                answer = self.process_message(user_message)

                if answer:
                    print(f"\nAIVA: {answer}\n")
                    self.speak(answer)

        except KeyboardInterrupt:
            print("\nShutting down AIVA...")

        finally:
            print("AIVA has been shut down.")


if __name__ == "__main__":
    assistant = AIVAVoiceAssistant()
    assistant.run()

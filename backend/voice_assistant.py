
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path

import httpx

from app.services.voice.speech_to_text import SpeechToTextService
from app.services.voice.text_to_speech import TextToSpeechService


API_URL = "http://127.0.0.1:8000"
CHAT_URL = f"{API_URL}/api/chat/stream"
SESSION_URL = f"{API_URL}/api/conversations"

SESSION_FILE = Path(__file__).parent / "active_session.json"


def chat_events(response: httpx.Response) -> Iterator[dict]:
    data_lines = []

    for line in response.iter_lines():
        if line.startswith("data:"):
            data_lines.append(line[5:].removeprefix(" "))
        elif not line and data_lines:
            event = json.loads("\n".join(data_lines))
            if not isinstance(event, dict):
                raise ValueError("The chat event must be a JSON object.")
            data_lines.clear()
            yield event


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
        answer_parts = []
        displaying_text = False

        try:
            with httpx.stream(
                "POST",
                CHAT_URL,
                json={
                    "message": message,
                    "session_id": self.session_id,
                },
                timeout=180.0,
            ) as response:
                if not response.is_success:
                    response.read()
                    response.raise_for_status()

                for event in chat_events(response):
                    session_id = event.get("session_id")
                    if session_id and session_id != self.session_id:
                        self.session_id = session_id
                        try:
                            self.save_active_session()
                        except OSError as error:
                            print(f"Could not save the active conversation. {error}")

                    event_type = event.get("type")
                    if event_type == "token":
                        content = event["content"]
                        if not isinstance(content, str):
                            raise ValueError("A chat token must contain text.")
                        if not displaying_text:
                            print("\nAIVA: ", end="", flush=True)
                            displaying_text = True
                        print(content, end="", flush=True)
                        answer_parts.append(content)
                        continue

                    if event_type not in ("tool_request", "tool_status", "tool_result", "error", "done"):
                        continue

                    if displaying_text:
                        print()
                        displaying_text = False

                    match event_type:
                        case "tool_request":
                            print(f"Requested {event['tool_name']}.", flush=True)
                        case "tool_status" | "tool_result":
                            status = event["status"].replace("_", " ")
                            result = event.get("result", {})
                            detail = result.get("error") or result.get("message")
                            print(f"{event['tool_name']} [{status}]", flush=True)
                            if detail:
                                print(detail, flush=True)
                        case "error":
                            print(f"Backend error: {event['message']}")
                            return None
                        case "done":
                            return "".join(answer_parts)

            print("\nThe chat stream ended before the response finished.")

        except httpx.RequestError as error:
            print(f"\nConnection error: {error}")

        except httpx.HTTPStatusError as error:
            print(f"Backend error: {error.response.text}")

        except (ValueError, KeyError, AttributeError) as error:
            print(f"\nCould not read the chat stream. {error}")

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
                    self.speak(answer)

        except KeyboardInterrupt:
            print("\nShutting down AIVA...")

        finally:
            print("AIVA has been shut down.")


if __name__ == "__main__":
    assistant = AIVAVoiceAssistant()
    assistant.run()


import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from app.schemas.approval import ToolApproval
from app.services.voice.speech_to_text import SpeechToTextService
from app.services.voice.text_to_speech import TextToSpeechService
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Event
from time import monotonic, sleep

from app.services.voice.voice_activity import VoiceActivityDetector

API_URL = "http://127.0.0.1:8000"
CHAT_URL = f"{API_URL}/api/chat/stream"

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

        self.session_id: str | None = None

        self.load_active_session()

        print("AIVA is ready!")

    def load_active_session(self):
        """Restore the previously active conversation."""

        try:
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("The active conversation file must contain a JSON object.")
            saved_id = data.get("session_id")
            if saved_id is None:
                return
            if not isinstance(saved_id, str) or not saved_id.strip():
                raise ValueError("The saved conversation ID must be text.")

            # The chat endpoint checks this ID before accepting the next prompt.
            self.session_id = saved_id
            print("Loaded your saved conversation for the next message.")

        except FileNotFoundError:
            print("No previous conversation found.")
        except (ValueError, OSError) as error:
            print(f"Could not read saved session: {error}")

    def save_active_session(self):
        """Persist the active conversation ID."""

        temporary_path = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=SESSION_FILE.parent, delete=False
            ) as temporary_file:
                temporary_path = Path(temporary_file.name)
                json.dump({"session_id": self.session_id}, temporary_file)
            temporary_path.replace(SESSION_FILE)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    def clear_active_session(self):
        """Start a fresh conversation."""

        self.session_id = None
        try:
            SESSION_FILE.unlink(missing_ok=True)
        except OSError as error:
            print(f"Could not remove the saved conversation ID. {error}")

        print("A new conversation has been started.")

    def listen(self):
        detector = VoiceActivityDetector()

        with self.stt.open_microphone() as mic:
            deadline = monotonic() + 10
            started = False

            # Allow 10 seconds to start talking. Once speech starts,
            # let the detector decide when the utterance is complete.
            while started or monotonic() < deadline:
                block = mic.read()
                if block is None:
                    continue

                onset, audio = detector.feed(block)
                started = started or onset

                if audio is not None:
                    break
            else:
                return ""

        # The microphone is closed before transcription or playback.
        return self.stt.transcribe(audio).strip()

    def process_message(self, message):
        try:
            try:
                return self._stream_message(message)
            except httpx.HTTPStatusError as error:
                response = error.response
                if self.session_id is None or response.status_code != 404:
                    raise
                try:
                    session_is_missing = response.json() == {"detail": "Conversation not found"}
                except ValueError:
                    session_is_missing = False
                if not session_is_missing:
                    raise

                # This 404 is returned before the backend accepts the prompt.
                print("The saved conversation is no longer available.")
                self.clear_active_session()
                return self._stream_message(message)
        except httpx.RequestError as error:
            print(f"\nConnection error: {error}")
        except httpx.HTTPStatusError as error:
            print(f"Backend error: {error.response.text}")
        except (ValueError, KeyError, AttributeError) as error:
            print(f"\nCould not read the chat stream. {error}")
        return None

    def _stream_message(self, message):
        answer_parts = []
        displaying_text = False
        approval = None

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
                event_type = event.get("type")
                if event_type == "session":
                    session_id = event.get("session_id")
                    if session_id is None:
                        continue
                    if not isinstance(session_id, str) or not session_id.strip():
                        raise ValueError("A chat session ID must be text.")
                    self.session_id = session_id
                    try:
                        self.save_active_session()
                    except OSError as error:
                        print(f"Could not save the active conversation. {error}")
                    continue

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

                if event_type not in (
                    "tool_request", "tool_status", "tool_result", "tool.approval_required", "error", "done",
                ):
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
                    case "tool.approval_required":
                        pending = ToolApproval.model_validate(event)
                        if approval is not None or pending.status != "pending" or pending.session_id != self.session_id:
                            raise ValueError("Unexpected approval request in the chat stream.")
                        approval = pending
                    case "error":
                        print(f"Backend error: {event['message']}")
                        return None
                    case "done":
                        break
            else:
                print("\nThe chat stream ended before the response finished.")
                return None

        if approval is not None:
            self._decide_approval(approval)
            return None
        return "".join(answer_parts)

    def _decide_approval(self, approval: ToolApproval):
        choices = {"a": "approve", "approve": "approve", "r": "reject", "reject": "reject"}
        while True:
            try:
                choice = input(f"{approval.action_details['prompt']} [a]pprove / [r]eject: ").strip().casefold()
            except EOFError:
                print("Approval is still pending.")
                return
            if choice in choices:
                break
            print("Enter a to approve or r to reject.")

        url = f"{API_URL}/api/conversations/{approval.session_id}/approvals/{approval.approval_id}/decision"
        try:
            response = httpx.post(url, json={"decision": choices[choice]}, timeout=30.0)
            response.raise_for_status()
            recorded = ToolApproval.model_validate(response.json())
        except httpx.HTTPStatusError as error:
            print(f"Approval decision failed ({error.response.status_code}). {error.response.text}")
            return
        except (httpx.RequestError, ValueError) as error:
            print(f"Could not verify the approval outcome. {error}")
            return

        print(f"{recorded.tool_name} [{recorded.status}]")
        if recorded.status == "executing":
            print("Execution was claimed and the outcome is still unconfirmed.")
        elif recorded.result is not None:
            detail = recorded.result.get("error") or json.dumps(recorded.result.get("result"), ensure_ascii=False)
            print(detail)

    def speak(self, text: str):
        stop = Event()
        print("AIVA is replying. Press Ctrl+C to stop this reply.")

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                reply = pool.submit(self.tts.speak, text, stop_event=stop)

                try:
                    # Keep the CLI responsive to Ctrl+C while Piper runs.
                    while not reply.done():
                        wait([reply], timeout=0.05)
                    reply.result()
                except KeyboardInterrupt:
                    print("\nStopping reply.")
                finally:
                    # Signal Piper before the executor waits for its worker.
                    stop.set()

        except (OSError, RuntimeError, UnicodeError,
                subprocess.CalledProcessError) as error:
            print(f"Could not play speech. {error}")

        # Give the speaker output a moment to decay before the next prompt.
        sleep(0.3)

    def run(self):
        print("\n================================")
        print("       AIVA VOICE ASSISTANT")
        print("================================")
        print("Press ENTER to speak.")
        print("Say 'new conversation' to start fresh.")
        print("Say 'previous conversation' to hear your prompts from the most recent other chat.")
        print("Say 'previous conversations' to list your saved chats by title and date.")
        print("Say 'resume the previous conversation' or 'resume the chat called [title]'.")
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

                command = " ".join(user_message.casefold().strip().rstrip(".!?").split())

                if command in ("exit", "quit", "stop"):
                    self.speak("Goodbye! Talk to you later.")
                    break

                if command in ("new conversation", "start a new conversation"):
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

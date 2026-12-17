
import argparse
import json
import re
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event
from time import monotonic, sleep

if sys.platform == "win32":
    import msvcrt

import httpx

from app.core import config
from app.core.chat_errors import AI_TIMEOUT, CHAT_FAILED, PUBLIC_CHAT_ERRORS
from app.core.timings import TURN_HEADER, get_timings, voice_turn
from app.schemas.approval import ToolApproval
from app.services.voice.audio import AudioUnavailable, SAMPLE_RATE, check_audio_access
from app.services.voice.speech_to_text import SpeechToTextService
from app.services.voice.text_to_speech import TextToSpeechService, piper_sample_rate
from app.services.voice.voice_activity import VoiceActivityDetector

API_URL = "http://127.0.0.1:8000"
CHAT_URL = f"{API_URL}/api/chat/stream"

SESSION_FILE = Path(__file__).parent / "active_session.json"
SPEECH_START_TIMEOUT = 10
CAPTURE_TIMEOUT = 35
INPUT_STALL_TIMEOUT = 2
SAFE_APPROVAL_FAILURES = frozenset({
    "The action details changed after the request was created.",
    "The destination already exists.",
    "The folder or path already exists.",
    "Destination already exists.",
    "Source file is missing. Request a fresh approval for a different path.",
    "Source must be an existing file.",
    "Destination directory does not exist.",
    "The file changed while preparing the edit.",
})


def spoken_reply(text: str) -> str:
    """Keep code, commands and structured payloads on screen."""
    plain = re.sub(r"`{3}.*?(?:`{3}|$)", " See the terminal for the example. ", text, flags=re.S)
    plain = re.sub(r"(?m)^\s*(?:[{\[]|def |class |python |import |from \w+ import ).*$", "", plain)
    plain = re.sub(r"\b[a-z]+(?:_[a-z]+)+\b", lambda m: m[0].replace("_", " "), plain)
    return plain.strip() or "See the terminal for details."


def escape_pressed() -> bool:
    if sys.platform != "win32" or not sys.stdin.isatty():
        return False
    return msvcrt.kbhit() and msvcrt.getwch() == "\x1b"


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


def approval_failure(result: dict) -> str | None:
    notice = result.get("error")
    return notice if isinstance(notice, str) and notice in SAFE_APPROVAL_FAILURES else None


def timing_request_options() -> dict:
    timings = get_timings()
    return {"headers": {TURN_HEADER: timings.turn_id}} if timings else {}


class AIVAVoiceAssistant:

    def __init__(self):
        print("Initializing AIVA...")

        self.stt = SpeechToTextService(model_size=config.WHISPER_MODEL)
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
        except (ValueError, OSError):
            print("Could not read the saved conversation. AIVA will start a fresh chat.")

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
        except OSError:
            print("Could not remove the saved conversation ID. Check the session file permissions.")

        print("A new conversation has been started.")

    def listen(self):
        detector = VoiceActivityDetector()
        timings = get_timings()

        with self.stt.open_microphone() as mic:
            last_block = monotonic()
            deadline = last_block + SPEECH_START_TIMEOUT

            # Bound wall time even when missing blocks prevent the VAD from finishing.
            while monotonic() < deadline:
                block = mic.read()
                now = monotonic()
                if block is None:
                    if now - last_block >= INPUT_STALL_TIMEOUT:
                        raise AudioUnavailable("The microphone stopped delivering audio.")
                    continue

                last_block = now
                onset, audio = detector.feed(block)
                if onset:
                    deadline = now + CAPTURE_TIMEOUT

                if audio is not None:
                    if timings:
                        timings.mark_capture_end()
                    break
            else:
                return ""

        # The microphone is closed before transcription or playback.
        return self.stt.transcribe(audio).strip()

    def process_message(self, message):
        if message.strip().casefold().rstrip(".!?") in ("pending approvals", "review pending approvals"):
            answer = self._review_pending()
            if answer:
                print(f"AIVA: {answer}")
                if timings := get_timings():
                    timings.mark_first_text()
            return answer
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
        except httpx.TimeoutException:
            print("\nThe local AIVA API did not respond in time. Try again.")
        except httpx.RequestError:
            print("\nCould not reach the local AIVA API. Check that it is running and try again.")
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 504:
                print(AI_TIMEOUT)
            elif error.response.status_code == 422:
                print("The API could not accept that message. Try a shorter text message.")
            else:
                print(f"The API could not accept the message (HTTP {error.response.status_code}). Try again.")
        except (ValueError, KeyError, AttributeError, TypeError):
            print("\nCould not read the chat stream. Try again.")
        if timings := get_timings():
            timings.finish_voice_stage("error")
        return None

    def _stream_message(self, message):
        answer_parts = []
        displaying_text = False
        approval = None
        timings = get_timings()

        with httpx.stream(
            "POST",
            CHAT_URL,
            json={
                "message": message,
                "session_id": self.session_id,
            },
            timeout=180.0,
            **timing_request_options(),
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
                    except OSError:
                        print("Could not save the active conversation. Check the session file permissions.")
                    continue

                if event_type == "token":
                    content = event["content"]
                    if not isinstance(content, str):
                        raise ValueError("A chat token must contain text.")
                    if not displaying_text:
                        print("\nAIVA: ", end="", flush=True)
                        displaying_text = True
                    print(content, end="", flush=True)
                    if timings and content.strip():
                        timings.mark_first_text()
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
                        print(f"{event['tool_name']} [{status}]", flush=True)
                    case "tool.approval_required":
                        pending = ToolApproval.model_validate(event)
                        if approval is not None or pending.status != "pending" or pending.session_id != self.session_id:
                            raise ValueError("Unexpected approval request in the chat stream.")
                        approval = pending
                    case "error":
                        notice = event.get("message")
                        print(notice if isinstance(notice, str) and notice in PUBLIC_CHAT_ERRORS else CHAT_FAILED)
                        if timings:
                            timings.finish_voice_stage("error")
                        return None
                    case "done":
                        break
            else:
                print("\nThe chat stream ended before the response finished.")
                if timings:
                    timings.finish_voice_stage("error")
                return None

        if approval is not None:
            self._decide_approval(approval)
            return None
        return "".join(answer_parts)

    def _review_pending(self):
        if not self.session_id:
            return "There is no active conversation."
        url = f"{API_URL}/api/conversations/{self.session_id}/approvals"
        try:
            unconfirmed = self._list_approvals(f"{url}/unconfirmed", "executing")
        except (httpx.HTTPError, ValueError, TypeError):
            print("I couldn't retrieve unconfirmed approval outcomes.")
        else:
            for approval in unconfirmed:
                print(f"Outcome unconfirmed. {approval.action_details['prompt']}")
                print("The action may still be running. Verify the target before requesting it again.")
        try:
            pending = self._list_approvals(f"{url}/pending", "pending")
        except (httpx.HTTPError, ValueError, TypeError):
            return "I couldn't retrieve pending approvals."
        if not pending:
            return "There are no pending approvals in this conversation."
        for number, approval in enumerate(pending, 1):
            print(f"Request {number} of {len(pending)}. Expires at {approval.expires_at.astimezone():%H:%M:%S}.")
            self._decide_approval(approval)

    def _list_approvals(self, url: str, status: str) -> list[ToolApproval]:
        response = httpx.get(url, timeout=10)
        response.raise_for_status()
        approvals = [ToolApproval.model_validate(item) for item in response.json()]
        if any(item.session_id != self.session_id or item.status != status for item in approvals):
            raise ValueError("Unexpected approval in review response.")
        return approvals

    def _ask_approval(self, prompt: str) -> str | None:
        print(prompt, flush=True)
        if timings := get_timings():
            timings.mark_first_text()
        if self.speak(f"{prompt} Say I approve, or no thank you."):
            print("Listening for your decision...", flush=True)
            try:
                reply = self.listen()
            except Exception:
                print("Could not hear your decision. Please use the keyboard.")
            else:
                print(f"You: {reply or '[silence]'}")
                # Match the entire reply so a qualification cannot authorize an action.
                words = " ".join((reply or "").casefold().strip().rstrip(".!").replace(",", " ").split())
                if words in ("yes", "yes please", "approve", "i approve"):
                    return "approve"
                if words in ("no", "no thank you", "no thanks", "reject", "i reject", "cancel"):
                    return "reject"
                if words in ("skip", "later"):
                    return None
                print("I couldn't confirm your decision. Please use the keyboard.")

        choices = {"a": "approve", "approve": "approve", "yes": "approve",
                   "r": "reject", "reject": "reject", "no": "reject"}
        while True:
            try:
                choice = input(f"{prompt} [a]pprove / [r]eject / [s]kip: ").strip().casefold()
            except EOFError:
                return None
            if choice in ("s", "skip", "later"):
                return None
            if choice in choices:
                return choices[choice]
            print("Enter a to approve, r to reject, or s to skip.")

    def _decide_approval(self, approval: ToolApproval):
        if timings := get_timings():
            timings.link_approval(approval.approval_id)
        for action in approval.actions():
            if action.tool_name in ("create_file", "edit_file"):
                print(f"Proposed contents for {action.arguments['path']}:")
                for line in action.arguments["content"].split("\n"):
                    print("|", "".join(c if c.isprintable() or c == "\t" else ascii(c)[1:-1] for c in line))
        decision = self._ask_approval(approval.prompt())
        if decision is None:
            print("Approval is still pending.")
            return

        url = f"{API_URL}/api/conversations/{approval.session_id}/approvals/{approval.approval_id}/decision"
        try:
            response = httpx.post(url, json={"decision": decision}, timeout=30.0, **timing_request_options())
            response.raise_for_status()
            recorded = ToolApproval.model_validate(response.json())
            if (recorded.approval_id != approval.approval_id or recorded.session_id != approval.session_id
                    or recorded.tool_name != approval.tool_name or recorded.arguments != approval.arguments):
                raise ValueError("The backend returned a different approval.")
        except httpx.HTTPStatusError as error:
            print(f"Approval decision failed (HTTP {error.response.status_code}).")
            self.speak("I couldn't verify the outcome of that request.")
            return
        except (httpx.RequestError, ValueError):
            print("Could not verify the approval outcome. Review pending approvals before retrying.")
            self.speak("I couldn't verify the outcome of that request.")
            return

        if recorded.status == "succeeded" and (recorded.result or {}).get("success") is not True:
            self.speak("I couldn't verify the outcome of that request.")
            return
        print(f"{recorded.tool_name} [{recorded.status}]")
        if recorded.tool_name == "batch" and recorded.result:
            lines = []
            actions = recorded.actions()
            for number, result in enumerate(recorded.result["result"], 1):
                action = actions[number - 1]
                args = action.arguments
                target = args.get("path") or args.get("app_name") or ""
                if action.tool_name == "move_file":
                    target = f"{args['source']} to {args['destination']}"
                if result.get("skipped"):
                    status = "skipped"
                elif result["success"]:
                    status = "succeeded"
                elif notice := approval_failure(result):
                    status = f"failed. {notice}"
                else:
                    status = "failed. I couldn't verify the target or complete the action"
                label = action.tool_name.replace("_", " ")
                lines.append(f"Action {number}, {label} {target}, {status.rstrip('.')}.")
            outcome = " ".join(lines)
            print(outcome)
            self.speak(outcome)
            return
        match recorded.status:
            case "succeeded":
                if recorded.result is not None:
                    print(json.dumps(recorded.result.get("result"), ensure_ascii=False))
                outcome = {
                    "create_file": "I created the file.",
                    "edit_file": "I updated the file.",
                    "delete_file": "I deleted the file.",
                    "create_folder": "I created the folder.",
                    "move_file": "I moved the file.",
                    "launch_application": "I launched the application.",
                }.get(recorded.tool_name, "The action succeeded.")
            case "failed":
                outcome = approval_failure(recorded.result or {}) or "The action failed. Check the target before trying again."
                if recorded.tool_name == "move_file":
                    outcome = f"Move {approval.arguments['source']} to {approval.arguments['destination']} failed. {outcome}"
            case "rejected":
                outcome = "Request rejected. I didn't run the action."
            case "expired":
                outcome = "The request expired. I didn't run the action."
            case "executing":
                outcome = "Execution started. The outcome is still unconfirmed."
            case "pending":
                outcome = "The request is still pending."
        print(outcome)
        self.speak(outcome)

    def speak(self, text: str) -> bool:
        stop = Event()
        timings = get_timings()
        status = "success"
        print("AIVA is replying. Press Esc to stop this reply or Ctrl+C to quit.")

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    reply = pool.submit(copy_context().run, self.tts.speak, text, stop_event=stop)
                    # Ctrl+C also interrupts npm. Let it unwind the entire CLI.
                    while not reply.done():
                        if escape_pressed():
                            print("\nStopping reply.")
                            status = "cancelled"
                            return False
                        wait([reply], timeout=0.05)
                    reply.result()
                finally:
                    # Signal Piper before the executor waits for its worker.
                    stop.set()

        except KeyboardInterrupt:
            status = "cancelled"
            raise
        except Exception:
            status = "error"
            print("Could not play speech. Check the Piper voice and audio output, or continue with text.")
            return False
        finally:
            if timings:
                timings.finish_voice_stage(status)

        # Give the speaker output a moment to decay before the next prompt.
        sleep(0.3)
        return True

    def run(self):
        print("\n================================")
        print("       AIVA VOICE ASSISTANT")
        print("================================")
        print("Press ENTER to speak, or type a message.")
        print("For approvals, say 'I approve' or 'no thank you' after the prompt.")
        print("Say 'skip' to decide later. Say or type 'pending approvals' to review this chat's requests.")
        print("Press Esc during the approval prompt to switch to typing.")
        print("Press Ctrl+C to quit AIVA.")
        print("Say 'new conversation' to start fresh.")
        print("Say 'previous conversation' to hear your prompts from the most recent other chat.")
        print("Say 'previous conversations' to list your saved chats by title and date.")
        print("Say 'resume the previous conversation' or 'resume the chat called [title]'.")
        print("Say 'exit' or 'quit' to stop.\n")

        try:
            while True:

                user_message = input("Message (or press ENTER to speak): ").strip()
                with voice_turn(typed=bool(user_message)):
                    if not user_message:
                        print("\nAIVA is listening...")
                        try:
                            user_message = self.listen()
                        except Exception:
                            if timings := get_timings():
                                timings.finish_voice_stage("error")
                            print("Could not use voice input. Type a message or press Enter to try again.")
                            continue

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
                        self.speak(spoken_reply(answer))

        except (KeyboardInterrupt, EOFError):
            print("\nShutting down AIVA...")

        finally:
            print("AIVA has been shut down.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the local AIVA voice assistant.")
    parser.add_argument("--check-audio", action="store_true", help="Check access to the default audio devices.")
    if parser.parse_args(argv).check_audio:
        voice_config = config.PIPER_VOICE_DIR / f"{config.PIPER_VOICE}.onnx.json"
        try:
            output_rate = piper_sample_rate(voice_config)
        except (OSError, ValueError):
            output_rate = SAMPLE_RATE
        try:
            results = check_audio_access(output_rate)
        except KeyboardInterrupt:
            print("\nAudio check cancelled.")
            return 130
        for device, (_, notice) in results.items():
            print(f"{device}: {notice}")
        return int(not all(success for success, _ in results.values()))
    AIVAVoiceAssistant().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

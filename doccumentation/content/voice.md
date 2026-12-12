## A normal voice turn

1. Press Enter at the CLI prompt. The client opens the microphone and allows up to ten seconds for speech to begin.
2. The microphone buffers mono 16 kHz samples, and the detector evaluates 512-sample blocks, or 32 ms each. It uses a rolling eight-block pre-roll, declares onset after four consecutive speech-positive blocks, and ends the utterance after about 800 ms of silence or at its roughly 30-second cap.
3. After the microphone closes, Faster Whisper `base` transcribes in English on CPU using `int8`, with its VAD filter enabled. The CLI prints the transcript.
4. The CLI sends the transcript to `/api/chat/stream` and prints text and tool status events as they arrive. The `session` event saves the current chat ID. After `done`, Piper synthesizes the assembled answer and sounddevice plays the WAV. An approval event takes the CLI into the approval interaction.

Speech detection avoids the earlier fixed five-second capture in the normal turn. The standalone `test_voice.py` script still uses fixed-duration recording. [Microphone and transcription]({{src:backend/app/services/voice/speech_to_text.py}}) · [Voice activity detection]({{src:backend/app/services/voice/voice_activity.py}}) · [CLI]({{src:backend/voice_assistant.py}}).

## Stop playback or leave the CLI

| Control | Behavior |
| --- | --- |
| `Esc` during playback | Stops the current reply in an interactive Windows terminal. During a spoken approval prompt, this moves to keyboard entry. |
| `Ctrl+C` | Shuts down the CLI, including during synthesis or playback. |
| “Exit”, “quit”, or “stop” | Ends the CLI after the phrase is captured as a user turn. |

The microphone stays closed through normal speech playback. Speaking while AIVA replies does not interrupt this build. The CLI hands off synthesis to a worker and signals cancellation through a shared event. Piper runs as a subprocess using UTF-8 input. A cancelled reply can stop synthesis or abort the dedicated output stream. Normal CLI playback uses a temporary WAV. Basic Markdown heading, bullet, and emphasis markers are stripped before speech, and the CLI waits 300 ms after successful playback before the next prompt. [Playback and cancellation]({{src:backend/app/services/voice/text_to_speech.py}}).

## Conversation and memory phrases

| Say after pressing Enter | What AIVA does |
| --- | --- |
| “New conversation” | Clears the current chat pointer. Your next normal turn creates a new chat. Existing chats stay in SQLite. |
| “Previous conversation” | Reads your prompts from the most recent other saved chat. |
| “Previous conversations” | Lists other saved chats by date and title. |
| “Read the chat called [title]” | Reads user prompts from the matching other chat without switching. |
| “Find a conversation about [topic]” | Looks for related saved prompts. |
| “Resume the previous conversation” or “Resume the chat called [title]” | Switches the active session and keeps the selected history for the next turn. |
| “Remember that I prefer concise answers” | Saves an explicit memory. |
| “Show me my memories” or “Forget that I prefer concise answers” | Lists saved memories or removes a uniquely matched record. |
| “Pending approvals” | Reviews pending requests for the current chat. This is also accepted at the waiting prompt as typed input. |

At the main prompt, Enter starts a voice turn. The pending-review phrases are the supported typed shortcuts there. Use the [HTTP API](api.html) for general text chat. The CLI atomically replaces its active-session JSON file and recovers from a stale ID when FastAPI returns “Conversation not found” to the streaming request. [History phrases]({{src:backend/app/services/conversation_history.py}}) · [Memory phrases]({{src:backend/app/services/memory/memory_commands.py}}).

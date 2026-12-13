# AIVA

AIVA is a local-first AI assistant that uses Ollama for replies and SQLite for conversations, memories, and tool approvals.

| Branch | What's available |
| --- | --- |
| [`main`](https://github.com/MakomaneTau/AIVA/tree/main) | Milestone 1 backend with text chat, streaming, the Windows voice CLI, saved conversations and memories, and tool approvals. |
| [`development`](https://github.com/MakomaneTau/AIVA/tree/development) | The same Milestone 1 backend at the refs checked for this update. |
| `feat/failure-handling` | Proposed Milestone 1.1 changes in this checkout. Deterministic recall, detailed health checks, audio recovery, opt-in timing, restart recovery, and the live Ollama test are branch-specific until merged. |

The instructions below describe this checkout. The [current validation report](documentation/content/testing.md#current-validation) records the tested environment and outstanding Windows checks.

## Quick start

The commands below use Windows PowerShell and Python 3.13. The current branch was tested with Python 3.13.6. Install [Git](https://git-scm.com/downloads) and [Python](https://www.python.org/downloads/).

### 1. Install Ollama and download the model

1. Open the [Ollama Windows download page](https://ollama.com/download/windows), select **Download manually**, and run `OllamaSetup.exe`.
2. Open a new PowerShell window and run:

   ```powershell
   ollama --version
   ollama pull gemma4:e2b
   ollama list
   ```

3. Check that `gemma4:e2b` appears in the list. Ollama runs in the background and serves its local API at `http://localhost:11434`. If the model download cannot connect, open **Ollama** from the Start menu and try again.

### 2. Clone and install

```powershell
git clone https://github.com/MakomaneTau/AIVA.git
Set-Location AIVA
```

Use the checkout for the branch you intend to run. From the repository root, install the backend dependencies.

```powershell
Set-Location backend
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. Configure and start the API

The defaults below work when Ollama runs locally on its standard port. To override them, set environment variables or create `backend/.env`.

```dotenv
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=gemma4:e2b
DATABASE_PATH=aiva.db
```

From `backend/`, start FastAPI. It creates the SQLite database on startup.

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

### 4. Send a message

Open the [interactive API docs](http://127.0.0.1:8000/docs), or run these commands in a second PowerShell window.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health

$chatUrl = 'http://127.0.0.1:8000/api/chat'
$first = Invoke-RestMethod -Method Post -Uri $chatUrl -ContentType 'application/json' `
  -Body (@{message = 'My favourite colour is blue.'} | ConvertTo-Json)

$followUp = Invoke-RestMethod -Method Post -Uri $chatUrl -ContentType 'application/json' `
  -Body (@{message = 'What is my favourite colour?'; session_id = $first.session_id} | ConvertTo-Json)
$followUp.response
```

The first request starts a conversation. The second sends its `session_id` so AIVA can load the earlier messages. Send the same JSON body to `POST /api/chat/stream` for server-sent events. If the health check works but chat fails, check that Ollama is running and `ollama list` shows the configured model.

## Diagnostics

`GET /health` is a lightweight liveness check. For a readiness report, run this command while the API is running.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/details | ConvertTo-Json -Depth 6
```

The report returns HTTP 200 with separate checks for FastAPI, SQLite, Ollama, Whisper, Piper, the microphone, speakers, and tool registrations.

| Overall status | Meaning |
| --- | --- |
| `healthy` | All service checks passed. Device checks confirm presence only. |
| `degraded` | SQLite is readable, but an AI, voice, or tool check failed or could not be verified. Saved conversation commands can still work without Ollama. |
| `unavailable` | The running API could not verify readable SQLite storage with the required tables. If SQLite initialization fails at startup, the API does not start. Check `DATABASE_PATH` and directory permissions. |

Each check includes a status and reason, with a next action when applicable. `ready` means the check passed, `unavailable` means a required resource or capability could not be reached or found, `unknown` means the check could not establish availability, and `unchecked` means the check was skipped or intentionally left to a separate test. Ollama reports reachability and configured model presence separately using its installed model inventory. Whisper checks for the cached base model or a local model directory set with `AIVA_WHISPER_MODEL`. Piper checks its existing voice assets. These checks do not download or load models, run tools, or open audio streams.

## Voice assistant

Leave the API running and open a second PowerShell window in `backend/`. With a microphone and speakers or headphones connected, run the voice CLI.

```powershell
.\.venv\Scripts\python.exe voice_assistant.py
```

With the virtual environment active and npm installed, you can also run `npm run dev` to start the API and `npm run voice` to start the CLI.

Press **Enter**, speak, and pause. Faster Whisper transcribes your speech, the backend sends the prompt to Ollama, and Piper reads the reply aloud. Whisper defaults to `base`, which the first transcription may download. Set `AIVA_WHISPER_MODEL` to a local model directory to use those assets. Piper uses `en_GB-southern_english_female-low` and its matching config in `backend/`. You can also type a message at the prompt. If voice input fails, type a message or press **Enter** to retry. If playback fails, the reply is still printed.

To check device access locally, run the command below from `backend`. It opens and closes the default input and output streams separately, without starting either stream, storing audio, or sending audio to the API. Exit code `0` means both streams opened and closed, `1` means at least one check failed, and `130` means you cancelled the check.

```powershell
.\.venv\Scripts\python.exe voice_assistant.py --check-audio
```

| Say or press | What it does |
| --- | --- |
| “New conversation” | Starts a fresh chat. |
| “Previous conversations” | Lists saved chats. |
| “Resume the previous conversation” | Returns to a saved chat. |
| “Remember that my preferred editor is VS Code” | Saves a fact AIVA can use in later replies. |
| “Pending approvals” | Reviews deferred tool requests for the current chat. |
| **Esc** during playback | Stops the spoken reply on Windows. |
| **Ctrl+C** | Exits the voice CLI. |

AIVA can read system information and inspect files inside the repository's `workspace/` folder. Actions such as modifying workspace files or launching an allow-listed app require approval.

“Pending approvals” also shows actions whose execution started without a saved result. If an outcome is unconfirmed, verify the target before requesting the action again. The action may still be running, or it may have stopped before saving its result. AIVA keeps the execution claim after a restart and prevents a second execution of that approval.

For a manual restart check, use a scratch checkout and a disposable `DATABASE_PATH`. Leave a harmless folder request pending, close the CLI and backend normally, and restart them with the same database and `backend/active_session.json`. Type `pending approvals`, confirm the request is still in the original chat, and reject it. Verify the folder was never created. Automated restart tests use isolated databases, session pointers, and fake actions to cover interruption before and after a side effect.

During a voice turn, AIVA gives up after two seconds without microphone blocks or five seconds without playback progress. Piper synthesis has a two-minute limit. If speaking or listening fails during an approval, use the keyboard to approve, reject, or leave it pending.

The battery tests mock the platform battery API, and the audio recovery tests simulate device and subprocess failures. Physical device removal, operating system permission prompts, and driver behavior during native stream open, start, and close still require platform checks.

## Timing diagnostics

To emit one JSON timing record per line on stderr, set `$env:AIVA_TIMINGS = '1'` before starting the backend and in the PowerShell window that runs the voice CLI. The default is quiet. Each record includes an event, a `turn_id`, and a status of `success`, `error`, or `cancelled`. The CLI sends a UUID in the optional `X-AIVA-Turn-ID` request header. The server generates one when the header is absent or invalid. Use `approval_id` to join a later approval decision and its tool execution to the original request.

| Field | Measurement |
| --- | --- |
| `backend_total_ms` | ASGI request receipt to the final HTTP or SSE response body, a terminal error, or an observed disconnect. |
| `model_ms` | One model round from dispatch until completion or interruption. Streamed rounds include wall time while the response iterator is consumed. `round` starts at 1. |
| `provider_inference_ms` | Ollama's prompt evaluation plus token evaluation durations, converted from nanoseconds when both are supplied. |
| `ttft_ms` | Time from the first model dispatch to the first visible, non-whitespace model text in a streamed turn. Earlier tool-only rounds can contribute elapsed time. The field is absent on HTTP chat, local recall, and streams with no visible model text. |
| `tool_ms` | One invocation of an actual tool. Argument validation, approval prompts, and time waiting for the user's decision are outside this span. A tool that finishes during a disconnect can succeed while the backend request is cancelled. |
| `model_total_ms` and `tool_total_ms` | Sums of the corresponding per-call spans for that request. The inclusive backend total already covers time spent in those spans. |
| `transcription_ms` | Start of Whisper transcription through consumption of the final text segment. The first transcription includes lazy model loading. Microphone wait and speech happen before the timer starts. |
| `synthesis_ms` | Piper process dispatch through completion, failure, or cancellation. Playback occurs after this span. |
| `first_text_ms` | End of capture or typed submission to the first visible CLI reply text. |
| `first_audio_ms` | End of capture or typed submission to the first output buffer submission. `first_audio_source` is `software_buffer_submission`, a software estimate of audible onset. Device buffering and physical playback latency are outside the measurement. |
| `voice_total_ms` | End of capture or typed submission to playback completion, cancellation, or failure. For a text-only turn, it ends when the CLI handles the reply. The post-playback pause is outside the measurement. |

The records contain timing metadata and correlation IDs. HTTP response bodies and SSE event shapes stay the same. A turn with a spoken approval and later outcome playback can include the time spent waiting for a decision. When a turn plays multiple messages, the last playback stage sets the reported voice status.

## Repository layout

| Path | Purpose |
| --- | --- |
| `backend/app/` | FastAPI routes, Ollama integration, SQLite persistence, and assistant services. |
| `backend/voice_assistant.py` | Windows voice CLI. |
| `backend/tests/` | Automated backend and voice tests. |
| `documentation/content/` | Documentation sources, including the historical Milestone 1 report. |
| `documentation/site/` | Generated static documentation. |

## Tests

From `backend/`, run the offline suite. Setting a disposable `DATABASE_PATH` also isolates the default database path. Tests that write state use temporary SQLite databases, workspaces, and session files. The suite substitutes the Ollama service and physical audio devices in ordinary tests.

```powershell
$env:DATABASE_PATH = Join-Path ([IO.Path]::GetTempPath()) ('aiva-tests-' + [guid]::NewGuid() + '.db')
.\.venv\Scripts\python.exe -m pytest -q -ra tests
```

The live smoke test is skipped by default. With an installed local model and a loopback `OLLAMA_URL`, opt in explicitly.

```powershell
$env:AIVA_LIVE_OLLAMA = '1'
.\.venv\Scripts\python.exe -m pytest -q -ra tests/test_live_ollama.py
Remove-Item Env:AIVA_LIVE_OLLAMA
```

The enabled test fails with a diagnostic if the runtime or configured model is unavailable. It calls Ollama through both chat endpoints, checks session continuity and persisted messages, and blocks local tool execution. It uses FastAPI's TestClient and covers text and SSE. Physical audio and OS key handling are separate checks.

Run the standalone input and output scripts when you want to test physical audio.

```powershell
.\.venv\Scripts\python.exe test_voice.py
.\.venv\Scripts\python.exe test_tts.py
```

## Documentation

The [Milestone 1 documentation](documentation/content/index.md) covers setup, architecture, API routes, voice commands, and tool approvals at its historical snapshot. Edit the Markdown in `documentation/content/` and regenerate the site from the repository root.

```powershell
.\backend\.venv\Scripts\python.exe -m pip install -r documentation/requirements-docs.txt
.\backend\.venv\Scripts\python.exe documentation/tools/build_site.py
```

Review the source and generated changes together. The generated site entry point is `documentation/site/index.html`.

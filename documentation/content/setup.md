## 1. Prepare the machine

Install [Git](https://git-scm.com/downloads), [Python 3.13](https://www.python.org/downloads/), [Node.js](https://nodejs.org/), and [Ollama](https://ollama.com/download/windows). Use PowerShell on Windows. For voice chat, connect a microphone and speakers or headphones.

Milestone 1 uses Ollama’s `gemma4:e2b` by default. The initial design used `qwen2.5:3b` as a starter model. Start with the current default, since tool calling depends on model support and behavior. Install Ollama and make sure its local service is running. [Ollama downloads](https://ollama.com/download) · [Gemma 4 model tags](https://ollama.com/library/gemma4/tags).

## 2. Set up the Python environment

```powershell
git clone https://github.com/MakomaneTau/AIVA.git
cd AIVA/backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Run the commands from `AIVA/backend` with the virtual environment active in each terminal. These instructions follow `backend/package.json` in your checkout. See the historical Milestone 1 snapshot at {{commit}}.

## 3. Prepare Ollama and optional settings

```powershell
ollama pull gemma4:e2b
Invoke-RestMethod http://localhost:11434/api/tags
```

Create `backend/.env` if you want to set these values explicitly. By default the database path is relative to the backend’s working directory. Set `DATABASE_PATH` to an absolute file path when you need different launches to share the same database.

```dotenv
OLLAMA_URL=http://localhost:11434
OLLAMA_MODEL=gemma4:e2b
DATABASE_PATH=aiva.db
AIVA_CONTEXT_TOKENS=8192
```

`AIVA_CONTEXT_TOKENS` has a lower bound of 4,096. The response budget is the smaller of 2,048 and one quarter of the configured context. Restart the backend after changing the file. [Configuration]({{src:backend/app/core/config.py}}).

## 4. Start the API and send a message

```powershell
npm.cmd run dev
```

In a second PowerShell window, check health and create a chat. Health reports that FastAPI responded. The chat request exercises the Ollama connection.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
$chat = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/chat -ContentType 'application/json' `
  -Body (@{message='Hello AIVA. Introduce yourself.'} | ConvertTo-Json)
$chat.response
$chat.session_id
```

Open `http://127.0.0.1:8000/docs` for interactive API docs. Reuse `$chat.session_id` in the next request to continue the same chat. The backend initialises SQLite at startup. [API entry point]({{src:backend/app/main.py}}) · [HTTP routes]({{src:backend/app/api/routes.py}}).

## 5. Start the voice CLI

Keep the API running. In a second PowerShell window, go to `AIVA/backend` and activate the virtual environment. Type a message, or press Enter, speak, and pause.

```powershell
.\.venv\Scripts\Activate.ps1
npm.cmd run voice
```

On first use, Faster Whisper may download the English transcription model files for `base` if they are uncached. The selected Piper voice’s `.onnx` file and companion `.onnx.json` are tracked under `backend/`. The CLI sends requests to `127.0.0.1:8000` and saves the active chat ID in `backend/active_session.json`. File tools use `AIVA/workspace/`. For the first read-only file test, create that folder in the checkout and put a harmless text file inside it. [Voice entry point]({{src:backend/voice_assistant.py}}) · [File path handling]({{src:backend/app/services/tools/file_system_tools.py}}).

To check access to the default microphone and speakers, run `npm.cmd run voice -- --check-audio`. See the [testing guide](testing.html#run-the-automated-suite) for full-suite and individual-test commands.

## macOS

Install Python 3.13 and Node.js, start [Ollama for macOS](https://ollama.com/download/mac), and run these commands in Terminal from the repository root.

```bash
ollama pull gemma4:e2b
cd backend
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm run dev
```

For voice, activate the environment in a second terminal in `backend/` and run `npm run voice`. Voice still needs macOS validation. The `Esc` playback shortcut and application launcher are Windows-specific.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Python import fails or npm launches the wrong interpreter | Activate `.venv` and run `python -m pip install -r requirements.txt`. If PowerShell blocks activation, use `cmd.exe` in `backend/` and run `.venv\Scripts\activate.bat`. |
| Health works but chat fails | Verify Ollama is running and the configured tag appears in `/api/tags`. Check model availability and capacity on the machine. |
| Voice cannot connect | The CLI expects FastAPI on `127.0.0.1:8000`. Start the backend in a separate terminal. |
| Microphone produces silence or a PortAudio error | Check Windows microphone access, selected input, and support for mono 16 kHz capture. The first mic wait is about ten seconds. |
| Piper fails or output is silent | Check that Piper imports in the same Python environment, the two tracked voice files are present, and the OS has a working default output. See [how to isolate audio](testing.html#manual-windows-check). |
| Chat ID was deleted or the database changed | Try a new turn. On the specific missing-conversation response, the CLI clears the pointer and retries once. |
| Workspace listing fails | Create `AIVA/workspace/` and send a workspace-relative path such as `.`. |

## 1. Prepare the machine

Use Windows PowerShell, Git, Python 3.11 or newer, Ollama, and a working microphone and speaker. The test run recorded in this guide used Python 3.12 on Linux. Windows is the target for the full CLI workflow and app launcher. Node.js and npm are optional script runners. The assistant and API execute in Python.

Milestone 1 uses Ollama’s `gemma4:e2b` by default. The initial design used `qwen2.5:3b` as a starter model. Start with the current default, since tool calling depends on model support and behavior. Install Ollama and make sure its local service is running. [Ollama downloads](https://ollama.com/download) · [Gemma 4 model tags](https://ollama.com/library/gemma4/tags).

## 2. Check out the documented commit

```powershell
git clone https://github.com/MakomaneTau/AIVA.git
Set-Location AIVA
git switch --detach {{sha}}
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Use your installed supported Python version in the `py` command. Running the venv’s Python directly also works when PowerShell blocks activation scripts. Run the backend and CLI commands from `AIVA/backend` so their relative paths are predictable. The requirements file repeats three package entries and leaves versions unpinned. [Dependencies]({{src:backend/requirements.txt}}) · [npm scripts]({{src:backend/package.json}}).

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
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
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

From `AIVA/backend` in another PowerShell window, run the following command. If you activated the venv and have npm installed, `npm run voice` is the equivalent wrapper. Press Enter, speak, and pause so the detector can finish the utterance.

```powershell
.\.venv\Scripts\python.exe voice_assistant.py
```

On first use, Faster Whisper may download the English transcription model files for `base` if they are uncached. The selected Piper voice’s `.onnx` file and companion `.onnx.json` are tracked under `backend/`. The CLI sends requests to `127.0.0.1:8000` and saves the active chat ID in `backend/active_session.json`. File tools use `AIVA/workspace/`. For the first read-only file test, create that folder in the checkout and put a harmless text file inside it. [Voice entry point]({{src:backend/voice_assistant.py}}) · [File path handling]({{src:backend/app/services/tools/file_system_tools.py}}).

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Python import fails or npm launches the wrong interpreter | Call the venv’s `python.exe` directly and reinstall the requirements with it. |
| Health works but chat fails | Verify Ollama is running and the configured tag appears in `/api/tags`. Check model availability and capacity on the machine. |
| Voice cannot connect | The CLI expects FastAPI on `127.0.0.1:8000`. Start the backend in a separate terminal. |
| Microphone produces silence or a PortAudio error | Check Windows microphone access, selected input, and support for mono 16 kHz capture. The first mic wait is about ten seconds. |
| Piper fails or output is silent | Check that Piper imports in the same Python environment, the two tracked voice files are present, and the OS has a working default output. See [how to isolate audio](testing.html#manual-windows-check). |
| Chat ID was deleted or the database changed | Try a new turn. On the specific missing-conversation response, the CLI clears the pointer and retries once. |
| Workspace listing fails | Create `AIVA/workspace/` and send a workspace-relative path such as `.`. |

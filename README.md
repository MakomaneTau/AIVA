# AIVA

AIVA is a local AI assistant with typed and voice chat, saved conversations, memories, and tool approvals. It uses Ollama for replies and SQLite for storage.

## Quick start on Windows

Install [Git](https://git-scm.com/downloads), [Python 3.13](https://www.python.org/downloads/), [Node.js](https://nodejs.org/), and [Ollama](https://ollama.com/download/windows). Start Ollama, then run these commands in PowerShell.

```powershell
ollama pull gemma4:e2b
git clone https://github.com/MakomaneTau/AIVA.git
cd AIVA/backend
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
npm.cmd run dev
```

Open the [API docs](http://127.0.0.1:8000/docs) to try the chat endpoint or check [service health](http://127.0.0.1:8000/health/details). To override the defaults, set `OLLAMA_URL`, `OLLAMA_MODEL`, or `DATABASE_PATH` in `backend/.env`.

## Voice

Keep the API running. In a second PowerShell window, go to `backend/` and activate the virtual environment again.

```powershell
npm.cmd run voice
```

Type a message or press **Enter**, speak, and pause. Use `npm.cmd run voice -- --check-audio` to check microphone and speaker access. Actions such as modifying workspace files or opening apps require approval.

## Tests

From `backend/`, set a disposable database path, then choose the full suite, a file, or a single test.

```powershell
$env:DATABASE_PATH = Join-Path ([IO.Path]::GetTempPath()) ("aiva-tests-" + [guid]::NewGuid() + ".db")

npm.cmd test
npm.cmd run test:file -- tests/test_memory_commands.py
npm.cmd run test:file -- tests/test_file_system_tools.py::test_list_directory
```

Both test scripts create a fresh pytest temporary directory. For the optional live Ollama test and manual audio checks, see the [testing guide](documentation/content/testing.md).

## macOS

Use [Ollama for macOS](https://ollama.com/download/mac) and create the environment with `python3.13 -m venv .venv` from `backend/`. Activate it with `source .venv/bin/activate`, install `requirements.txt` as shown above, and use `npm run dev`, `npm run voice`, and `npm run test:file -- tests`. The `npm test` wrapper, `Esc` playback shortcut, and app launcher are Windows-specific. Voice still needs macOS validation.

## Documentation

See the [project documentation](https://makomanetau.github.io/AIVA/setup.html) for architecture and tool approvals, and the [validation report](documentation/content/testing.md#current-validation) for test results.

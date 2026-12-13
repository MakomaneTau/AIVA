## Run the automated suite

From `AIVA/backend` in Windows PowerShell, set a disposable SQLite path, then choose the full suite, one file, or one test.

```powershell
$env:DATABASE_PATH = Join-Path ([IO.Path]::GetTempPath()) ("aiva-tests-" + [guid]::NewGuid() + ".db")

npm.cmd test
npm.cmd run test:file -- tests/test_memory_commands.py
npm.cmd run test:file -- tests/test_file_system_tools.py::test_list_directory
```

Both npm scripts create a fresh pytest temporary directory. The full-suite wrapper `npm test` uses Windows PowerShell. On macOS, pass `tests` to the cross-platform `test:file` script from `backend/`.

```bash
DATABASE_PATH="$(mktemp -d)/aiva-tests.db" npm run test:file -- tests
```

The default suite uses simulated Ollama and audio devices. To run the optional live check on Windows, start local Ollama with the configured model, then run the following in the same PowerShell session.

```powershell
$env:AIVA_LIVE_OLLAMA = '1'
npm.cmd run test:file -- tests/test_live_ollama.py
Remove-Item Env:AIVA_LIVE_OLLAMA
```

See the [test inventory](reference.html#automated-tests) for suite coverage.

## Results for this snapshot

| Check | Result |
| --- | --- |
| Pytest on Debian, Python 3.12.16 | **139 passed, 1 failed, 4 skipped.** The battery test used the host’s real psutil battery lookup and encountered a missing `/sys/class/power_supply` in the container. One Windows path-alias case and three `winsound`-dependent cases were skipped. |
| Real Piper synthesis | The tracked voice model produced a valid 16 kHz WAV locally. Speaker output was outside the scope of this check. |
| Windows microphone, speaker and apps | Use the manual checks below on a target desktop. The Linux run used simulated model behavior and did not exercise live Ollama inference. |

## Manual Windows check

| Step | Expected result |
| --- | --- |
| Start local services and run the setup chat request | Health responds, the model generates a reply, and a session ID is returned. Reuse it and confirm the conversation detail shows both turns. |
| Isolate audio with the two script commands below | The input script prints your words. The output script speaks its built-in test sentence. |
| Start the voice CLI, speak a short and a longer prompt | Capture ends after a natural pause and the transcript appears. The response text streams and Piper speaks the complete reply. |
| Interrupt a long reply with `Esc` | Playback stops and returns to the input prompt on Windows. `Ctrl+C` exits the CLI. |
| Save, list and forget a disposable memory | A saved memory appears in the list. A unique matching `forget` command removes it. |
| Restart the CLI, then start and resume chats | The active pointer survives a restart. You can start fresh and later resume the previous conversation. |
| Check read-only tools | Ask for local time and list a workspace containing a disposable fixture. No approval should be required. |
| Check approval, rejection, deferral and expiry | Use disposable workspace files. Reject one action, skip another, review it from the same chat, approve it once, and let a separate request expire. Verify actual file state and history. |
| Request multiple protected changes | Create a disposable folder and a text file within it in one request. Check that the approval shows the action order and that the outcomes appear in the chat. |
| Check launcher behavior | Request a permitted app such as Notepad. Confirm that it opens only after approval. |

```powershell
.\.venv\Scripts\python.exe test_voice.py
.\.venv\Scripts\python.exe test_tts.py
```

## Current validation

On 13 December 2026, validation ran on `feat/failure-handling` at `4a9456fc81b73f7ad7fcde78a655396eb5eaef8e` with uncommitted Task 6 changes. The environment was Windows 11 build 26300 on AMD64, Python 3.13.6, pytest 9.2.0, FastAPI 0.165.0, and HTTPX 0.29.0. The live check used Ollama 0.40.22 at `http://localhost:11434` and the installed `gemma4:e2b` model.

The commands below record how that validation was run from `backend` in Windows PowerShell. The elapsed times are the pytest-reported durations.

```powershell
Remove-Item Env:AIVA_LIVE_OLLAMA -ErrorAction SilentlyContinue
$env:DATABASE_PATH = Join-Path ([IO.Path]::GetTempPath()) ('aiva-task6-offline-' + [guid]::NewGuid() + '.db')
.\.venv\Scripts\python.exe -m pytest -q -ra -p no:cacheprovider tests

$env:AIVA_LIVE_OLLAMA = '1'
.\.venv\Scripts\python.exe -m pytest -q -ra -p no:cacheprovider tests/test_live_ollama.py
$env:DATABASE_PATH = Join-Path ([IO.Path]::GetTempPath()) ('aiva-task6-online-' + [guid]::NewGuid() + '.db')
.\.venv\Scripts\python.exe -m pytest -q -ra -p no:cacheprovider tests
Remove-Item Env:AIVA_LIVE_OLLAMA
```

| Check | Result | Elapsed |
| --- | --- | --- |
| Default offline suite | 252 passed and 1 skipped. The skipped test requires `AIVA_LIVE_OLLAMA=1`. | 32.11 s |
| Live Ollama check | 1 passed. Both chat endpoints made real generation requests. The streamed reply followed `session → token(s) → done` and both turns were persisted under the same session ID. | 19.98 s |
| Full suite with live Ollama enabled | 253 passed and 0 skipped. | 41.47 s |

With the flag enabled, the same single-test command rejected a non-loopback URL (`http://192.0.2.1:11434`, 1.33 s), reported an unreachable local endpoint (`http://127.0.0.1:1`, 3.38 s), and reported an absent configured model (`aiva-deliberately-missing-integration-test:latest`, 1.72 s). Each run intentionally exited with a test failure and the corresponding diagnostic.

The live test uses FastAPI TestClient and real loopback HTTP to Ollama. It creates a disposable SQLite database and workspace, blocks tool execution, and checks the model request payloads without requiring specific response wording. The automated restart checks launch fresh processes with temporary state and simulated action interruptions.

Physical microphone and speaker behavior, device loss and permissions, Esc and Ctrl+C on the native console, and end-to-end voice approval after a normal desktop restart remain pending for this candidate. The reported first-audio time estimates buffer submission. A voice turn can include approval decision time, and later playback can overwrite an earlier playback status in the same turn. Verify the manual Windows workflows and review those timing limits before marking Milestone 1.1 complete.

## Run the automated suite

From `AIVA/backend` on Windows, run the tests in `tests/`. This keeps the standalone microphone and speaker checks separate from pytest. The npm `test` script wraps pytest in Windows PowerShell and creates a unique temporary path for its fixtures.

```powershell
.\.venv\Scripts\python.exe -m pytest -v -p no:cacheprovider tests
```

The suite exercises HTTP contracts, SQLite history and memory, context trimming, model streaming, workspace tools, approval decisions and voice behavior. Many tests substitute Ollama, audio devices, and application launches. They verify backend and CLI logic without needing a live model or an actual microphone. [Test inventory](reference.html#automated-tests) · [API integration tests]({{tree:backend/tests/conversation_tools_e2e}}).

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

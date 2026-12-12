## Available tools

The backend registers 12 tools at startup. JSON Schema validates the model’s arguments. Read-only tools run automatically when chosen by the model. Action tools require a recorded approval.

| Tool | Main input | Behavior and approval |
| --- | --- | --- |
| `get_current_datetime` | Empty object | Reads local date, time, day and timezone. |
| `get_system_info` | Empty object | Reads OS, CPU, memory and disk information. |
| `get_battery_status` | Empty object | Reads charge and power state where available. |
| `list_directory` | Optional `path` | Lists a workspace directory. Defaults to `.`. |
| `search_files` | `query` | Searches filenames in the workspace and returns up to 100 matches plus the total. |
| `read_text_file` | `path` | Reads supported UTF-8 text up to 1,000,000 bytes. |
| `launch_application` | `app_name` | Requires approval. Resolves and starts an allow-listed Windows application. |
| `create_folder` | `path` | Requires approval. Creates a workspace directory, including missing parent directories. |
| `create_file` | `path`, `content` | Requires approval. Writes a new supported text file and refuses overwrite. |
| `edit_file` | `path`, `content` | Requires approval. Replaces the entire contents of one supported text file. |
| `move_file` | `source`, `destination` | Requires approval. Moves an existing file within the workspace without replacing an existing destination. |
| `delete_file` | `path` | Requires approval. Permanently removes one supported text file. |

The launcher supports `vscode`, `notepad`, `explorer`, `terminal`, `chrome`, and `edge` when installed and resolvable. Files are scoped to `AIVA/workspace/`. Workspace tools resolve relative paths, reject traversal and reject symbolic links or Windows junctions along the requested path. Creation and content edits use staged files. Edit and delete previews capture the target’s identity and content hash so changes can be detected before approval executes. [Registry setup]({{src:backend/app/services/tools/tool_setup.py}}) · [Files]({{src:backend/app/services/tools/file_system_tools.py}}) · [Launcher]({{src:backend/app/services/tools/application_tools.py}}).

## How an approval works

1. A model response proposes registered protected calls. The backend prepares the exact action details, saves the pending approval with the conversation turn, and returns it to the client. If several protected actions arrive together, the client gets a single ordered batch. A mixed protected and read-only model response asks for separate requests and runs none of those calls.
2. The CLI prints the exact prompt and any full proposed contents for creates or edits. It speaks the prompt, then opens the microphone for a short decision. “I approve” and “no thank you” are supported complete phrases. Ambiguous speech or interrupted playback falls back to keyboard entry.
3. Choose `a` to approve, `r` to reject, or `s` to skip. Saying “skip” or “later” also leaves the request pending. Review from the same active chat with “pending approvals.” Skip sends no decision to the backend. The five-minute approval window runs from creation.
4. The decision endpoint claims a pending approved request in SQLite before running it. It rechecks the action details and records the result against the original turn. A repeated decision returns the recorded state and avoids replaying the action.

Expiry is evaluated when an applicable request reaches the backend or a decision is submitted. Batch execution first checks every target, then rechecks each action before running it. A failure stops subsequent actions and earlier successful changes remain in place. A process interruption after claiming the record can leave `executing` with an unconfirmed outcome. [Approval service]({{src:backend/app/services/tools/approvals.py}}) · [Decision input and output]({{src:backend/voice_assistant.py}}).

## Scope of computer interaction

Milestone 1 can inspect basic system state, operate on supported workspace files, and launch allow-listed apps with permission. The model reaches those capabilities through registered backend functions. General desktop interaction such as clicking, typing in other applications, or browsing through a GUI remains future work. The design calls for narrow, typed capabilities with explicit permission at the backend boundary.

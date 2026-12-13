## Why AIVA exists

AIVA lets one person talk to a local AI model, return to saved conversations, and ask the assistant to carry out a small set of computer tasks. It keeps model inference, speech processing, conversation storage, and tool execution on the user’s machine in the default setup. The hybrid design leaves room for optional online services and clients on other devices.

Milestone 1 is the first documented snapshot of the `development` branch. It covers the progression from a text API to a Windows-oriented voice CLI with conversation recall, explicit memory, and persisted approvals. The API identifies itself as version `1.0.0`. **Milestone 1** labels this documentation snapshot at {{commit}}, captured on **12 December 2026**.

## What works in this version

| Capability | How to use it |
| --- | --- |
| Text chat | Use FastAPI’s `/docs`, send a JSON request, or consume the streaming API. |
| Voice chat | Press Enter to begin a turn. Faster Whisper transcribes it, and Piper speaks the final answer. |
| Conversation history | List, read, resume, and delete saved conversations through the available CLI commands or API routes. |
| Explicit memory | Say “Remember that…” or manage individual memories through the API. Relevant saved information can inform later responses. |
| Computer tools | Read system information and workspace files. Approve allow-listed app launches and specific workspace changes. |
| Pending approvals | Approve, reject, or skip a prompt. Review still-pending requests in the same chat before they expire. |

## Where to start

- [Setup and first run](setup.html) gets the local backend, model and voice CLI running.
- [Architecture](architecture.html) follows a request from microphone to model to speaker.
- [Voice and conversation](voice.html) covers the daily commands and playback controls.
- [Tools and approvals](tools.html) explains which actions AIVA can take and how decisions are recorded.
- [Development history](history.html) traces all 51 commits in the snapshot. [Repository guide](reference.html) explains every tracked path.
- [Roadmap](roadmap.html) carries forward the desktop, mobile, and optional integration plans.

The static documentation runs on GitHub Pages. AIVA itself runs separately on the user’s computer.

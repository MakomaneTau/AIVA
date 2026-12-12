## 1–2 December · From setup to a spoken turn

The project began with a small FastAPI application and a local Ollama model. SQLite made conversations durable. The first voice loop added microphone recording, transcription, and separate playback on top of that API.

| Commit | Change |
| --- | --- |
| {{rev:cd70292}} | Established the repository and its initial project description. |
| {{rev:9b2d3d1}} | Set up FastAPI, Ollama chat, SQLite, configuration and basic local testing. This commit is the recorded `main` tip. |
| {{rev:9894a7b}} | Added conversation list, detail and deletion routes. |
| {{rev:633801b}} | Exposed streamed Ollama text through SSE. |
| {{rev:66c27b5}} | Gave Ollama timeouts and connection failures separate handling. |
| {{rev:bca385a}} | Added pytest cases for the API root, health and chat routes. |
| {{rev:4aa9690}} | Added microphone capture and Faster Whisper transcription. |
| {{rev:dd35c32}} | Added Piper synthesis and initial Windows playback. |
| {{rev:b66ecda}} | Connected speech input and output to the interactive CLI. This commit is the recorded `voice-features` tip. |
| {{rev:3aac7ef}} | Introduced AIVA’s identity and behavior in the system prompt. |
| {{rev:349bf27}} | Made the CLI restore its active conversation between runs. |
| {{rev:c57e570}} | Removed basic Markdown markers before speaking replies. |
| {{rev:3de9052}} | Added spoken-friendly recall of saved conversations and user prompts. |
| {{rev:ef2fa9e}} | Added persistent explicit memory and recall as part of chat. |
| {{rev:a15b1b2}} | Hardened Unicode handling and playback error handling. |

## 3 December · Memory controls and the first tools

| Commit | Change |
| --- | --- |
| {{rev:bc10cc0}} | Matched stored memories and guarded deletion against ambiguous matches. |
| {{rev:70d45b9}} | Routed explicit remember, forget and list requests through backend commands. |
| {{rev:eb6d11f}} | Added a registry, typed tool contract and central executor. |
| {{rev:b3d5432}} | Implemented time, system info and battery status tools. |
| {{rev:b23d8b7}} | Made the system tools available through the registry. |
| {{rev:332882b}} | Added the confirmation-gated Windows application launcher. |

## 4 December · Tool calling, bounded context and voice detection

| Commit | Change |
| --- | --- |
| {{rev:e6f88b8}} | Excluded local workspaces and generated state from version control. |
| {{rev:0cb61cf}} | Introduced constrained workspace file operations. |
| {{rev:ea70d3e}} | Added npm scripts as a convenience for starting and testing the Python backend. |
| {{rev:16ee738}} | Returned copies of registered schemas so consumers could not mutate them. |
| {{rev:0b31e0b}} | Converted tool definitions into Ollama function schemas. |
| {{rev:6a3b1e9}} | Introduced the JSON Schema argument validator. |
| {{rev:64e1d86}} | Wired argument validation into the executor before side effects. |
| {{rev:98ce33b}} | Preserved structured Ollama tool-call messages in the model adapter. |
| {{rev:1f2e902}} | Added the tool-execution loop to the JSON chat flow. |
| {{rev:1b1b98b}} | Added conversation tool-loop unit coverage. |
| {{rev:151970d}} | Added end-to-end tool-calling scenarios through the API. |
| {{rev:bf1b84e}} | Made the Ollama streaming adapter process native function calls. |
| {{rev:b859523}} | Stored tool metadata with messages for later reconstruction. |
| {{rev:03fdbcd}} | Connected streamed tool requests, execution, and results to backend chat. |
| {{rev:f4b9002}} | Made the voice CLI consume chat and tool events over SSE. |
| {{rev:b13fe00}} | Ranked saved memories to find relevant context for the current topic. |
| {{rev:58ee5c7}} | Added conversation resumption and explicit context bounds. |
| {{rev:814c429}} | Hardened active-session persistence and recovery from a stale chat ID. |
| {{rev:f858e5c}} | Added speech-onset and speech-end detection to microphone capture. |
| {{rev:f04d24f}} | Made Piper synthesis and playback cancellable. |

## 8–12 December · Keyboard stop and durable approvals

| Commit | Change |
| --- | --- |
| {{rev:6992c56}} | Wired keyboard playback interruption into the interaction loop. This commit is the recorded `tts-update` tip. |
| {{rev:9e20ea2}} | Added SQLite approval decisions and execution outcomes. |
| {{rev:6b2ee01}} | Connected protected chat actions to approval requests and decision routes. |
| {{rev:497fdc1}} | Added CLI prompts for requesting user decisions. |
| {{rev:726001b}} | Accepted phrases for spoken approval or rejection with a keyboard fallback. |
| {{rev:d89d3b5}} | Made Ctrl+C quit cleanly during playback. |
| {{rev:5ba8b71}} | Added approval-gated text-file creation. |
| {{rev:88ba8a1}} | Added protected edit and permanent deletion for supported workspace text files. |
| {{rev:d825f2a}} | Grouped multiple protected actions and attached outcomes to their original chat turns. |
| {{rev:6357385}} | Added review and deferral of pending approvals. This commit is the pinned `development` tip. |

The entries cover the full ancestry of the snapshot. Links open each commit’s changes on GitHub. [Commit history]({{history}}).

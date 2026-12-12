## Where Milestone 1 ends

The original design used eight phases and described the first prototype as FastAPI, Ollama, and SQLite. This snapshot includes the main implementation work from phases one through four: backend chat, push-to-talk, persistent memory, and a first set of approval-gated tools. It still runs as a single-user CLI and local backend.

| Original design area | Status at this snapshot |
| --- | --- |
| 1. Core backend | REST, SSE, Ollama adapter, SQLite and conversation history are implemented. |
| 2. Voice foundation | English push-to-talk, automatic utterance end, Piper playback and Windows keyboard stop are implemented. Hardware validation remains a manual step. |
| 3. Memory | Explicit memory management and ranked retrieval are implemented. A dedicated memory UI and broader controls remain future work. |
| 4. Controlled tools | Twelve tools and persisted approvals are implemented. App actions extend to allow-listed launches and workspace operations. |

## Next work from this snapshot

The following near-term checks extend the design’s existing sequencing. They are proposed acceptance checks, with no committed delivery dates.

| Priority | Next step | How to tell it works |
| --- | --- | --- |
| First | Stabilise and reproduce the local Windows setup. Document tested dependency versions and run the manual review on the target machine. | From a clean checkout, a user can run chat, voice, resume, and single or grouped approval flows. |
| Then | Measure voice latency and decide how to support hands-free interruption. Evaluate echo handling before opening the microphone during playback. | Users can reliably stop speech without AIVA reacting to its own output. Keep keyboard stop available throughout. |
| Before network use | Add authenticated client identity, revocable device access and encrypted transport for LAN/remote connections. Improve diagnostics and approval recovery behavior. | An unpaired client cannot reach conversation data or approve actions. Genuine failures remain understandable and actionable. |
| As specific needs arise | Extend computer interaction with task-specific capabilities and deterministic restrictions. | Each new action has a named scope, test coverage, and a clear approval boundary. |

## Planned product phases

| Phase | Planned scope | Exit criteria |
| --- | --- | --- |
| 5. Windows desktop | React and TypeScript in Tauri. Chat, history, memory, settings, permissions and diagnostics. | A Windows user can complete the main workflows from a desktop interface. |
| 6. Mobile | React Native and Expo for Android and iOS. Pair with a desktop-hosted backend on a trusted LAN, with text and voice controls and approval prompts. | An authenticated paired device can chat and review approvals, and access can be revoked. |
| 7. Optional online services | Web search, selected service integrations, and optional online model support. | External data sharing is visible and integrations can be disabled. |
| 8. Advanced assistant | Scheduling, reminders, richer memory, proactive workflows and additional tools. Optional wake word and private remote access are longer-term design directions. | Each workflow comes with explicit controls, defined permissions, and tests. |

The roadmap derives from **AIVA Software Design Document**, version 1.0, dated 1 December 2026, especially sections 10–17. The [development history](history.html) and [repository guide](reference.html) establish the implementation baseline.

import json
import time
import wave
from asyncio import CancelledError
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from threading import Event, Thread, get_ident
from types import SimpleNamespace
from uuid import UUID, uuid4

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient

import voice_assistant
from app.api import routes
from app.database import connection
from app.main import app
from app.services.tools import file_system_tools
from app.services.voice import text_to_speech


HEADER = "X-AIVA-Turn-ID"
SECRET = "private-user-text"
FILENAME = "private-filename.txt"
HTTP_CLIENT = httpx.AsyncClient


class Clock:
    ns = 0

    def __call__(self):
        return self.ns

    def advance(self, milliseconds):
        self.ns += milliseconds * 1_000_000


@pytest.fixture
def clock(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(time, "perf_counter_ns", clock)
    monkeypatch.setenv("AIVA_TIMINGS", "1")
    monkeypatch.setattr(connection, "DATABASE_PATH", tmp_path / "timings.db")
    monkeypatch.setattr(file_system_tools, "WORKSPACE", tmp_path)
    monkeypatch.setattr(voice_assistant, "SESSION_FILE", tmp_path / "session.json")
    connection.initialize_database()
    return clock


def records(capfd):
    stderr = capfd.readouterr().err
    assert SECRET not in stderr and FILENAME not in stderr and "Traceback" not in stderr
    return [json.loads(line) for line in stderr.splitlines() if line.startswith("{")]


def sse(response):
    return [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]


class OllamaStream(httpx.AsyncByteStream):
    def __init__(self, clock, frames):
        self.clock = clock
        self.frames = frames

    async def __aiter__(self):
        for elapsed, frame in self.frames:
            self.clock.advance(elapsed)
            yield (json.dumps(frame) + "\n").encode()


def test_stream_times_model_rounds_separately_from_actual_tools(clock, monkeypatch, capfd):
    turn_id = str(uuid4())
    requests = []
    tool_threads = []
    original_tool = routes.conversation_service.tool_executor.registry.get("read_text_file")

    def read_file(arguments):
        tool_threads.append(get_ident())
        assert arguments == {"path": FILENAME}
        clock.advance(7)
        return {"content": SECRET}

    monkeypatch.setattr(original_tool, "execute", read_file)

    def respond(request):
        requests.append(get_ident())
        if len(requests) == 1:
            frames = [
                (2, {"message": {"thinking": SECRET}}),
                (1, {"message": {"tool_calls": [
                    {"function": {"name": "read_text_file", "arguments": {"path": FILENAME}}},
                ]}}),
                (1, {"done": True, "prompt_eval_duration": 1_000_000, "eval_duration": 500_000}),
            ]
        else:
            frames = [
                (1, {"message": {"thinking": SECRET}}),
                (1, {"message": {"content": " "}}),
                (2, {"message": {"content": SECRET}}),
                (1, {"done": True, "prompt_eval_duration": 500_000, "eval_duration": 2_000_000}),
            ]
        return httpx.Response(200, stream=OllamaStream(clock, frames))

    monkeypatch.setattr(httpx, "AsyncClient", partial(HTTP_CLIENT, transport=httpx.MockTransport(respond)))
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", json={"message": SECRET}, headers={HEADER: turn_id})
    assert response.status_code == 200
    assert [event["type"] for event in sse(response)] == [
        "session", "tool_request", "tool_status", "tool_result", "token", "token", "done",
    ]
    assert tool_threads and tool_threads[0] != requests[0]
    rows = records(capfd)
    assert [row["event"] for row in rows] == ["model", "tool", "model", "backend"]
    assert {row["turn_id"] for row in rows} == {turn_id}
    assert {row["status"] for row in rows} == {"success"}
    assert [(row["round"], row["model_ms"], row["provider_inference_ms"]) for row in rows[::2]] == [
        (1, 4, 1.5), (2, 5, 2.5),
    ]
    assert rows[1]["tool_ms"] == 7
    assert {key: rows[-1][key] for key in ("backend_total_ms", "ttft_ms", "model_total_ms", "tool_total_ms")} == {
        "backend_total_ms": 16, "ttft_ms": 15, "model_total_ms": 9, "tool_total_ms": 7,
    }


def test_simultaneous_sessions_keep_separate_first_token_and_totals(clock, monkeypatch, capfd):
    turn_ids = [str(uuid4()), str(uuid4())]

    async def exercise():
        first_waiting = anyio.Event()
        second_done = anyio.Event()
        sessions = {}

        async def generate(messages, tools):
            if messages[-1]["content"] == "First":
                first_waiting.set()
                await second_done.wait()
                clock.advance(5)
            else:
                clock.advance(11)
            yield {"content": "An answer"}

        monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", generate)

        async with HTTP_CLIENT(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
            async def chat(index, prompt):
                response = await client.post("/api/chat/stream", json={"message": prompt}, headers={HEADER: turn_ids[index]})
                sessions[index] = sse(response)[0]["session_id"]
                if index == 1:
                    second_done.set()

            async with anyio.create_task_group() as group:
                group.start_soon(chat, 0, "First")
                await first_waiting.wait()
                group.start_soon(chat, 1, "Second")
        assert sessions[0] != sessions[1]

    anyio.run(exercise)
    rows = records(capfd)
    assert len(rows) == 4
    for turn_id, duration in zip(turn_ids, (16, 11)):
        model, backend = [row for row in rows if row["turn_id"] == turn_id]
        assert model["round"] == 1
        assert model["model_ms"] == backend["model_total_ms"] == backend["ttft_ms"] == duration


@pytest.mark.parametrize("stream", [False, True])
def test_failed_model_records_error_without_ttft(clock, monkeypatch, capfd, stream):
    async def fail(**kwargs):
        clock.advance(6)
        raise RuntimeError(SECRET)

    async def fail_stream(*args):
        yield {"thinking": SECRET}
        clock.advance(6)
        raise RuntimeError(SECRET)

    monkeypatch.setattr(routes.conversation_service.ai, "generate_response_with_tools", fail)
    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", fail_stream)
    with TestClient(app) as client:
        reply = client.post("/api/chat/stream" if stream else "/api/chat", json={"message": SECRET})
    if stream:
        assert [event["type"] for event in sse(reply)] == ["session", "error"]
    else:
        assert reply.status_code == 503
    model, backend = records(capfd)
    assert model["status"] == backend["status"] == "error"
    assert model["model_ms"] == backend["backend_total_ms"] == 6
    assert backend.get("ttft_ms") is None


def test_completed_http_chat_reports_provider_time_but_has_no_ttft(clock, monkeypatch, capfd):
    def respond(request):
        clock.advance(12)
        return httpx.Response(200, json={
            "message": {"content": SECRET}, "total_duration": 10_000_000,
            "prompt_eval_duration": 1_000_000, "eval_duration": 2_000_000,
        })

    monkeypatch.setattr(httpx, "AsyncClient", partial(HTTP_CLIENT, transport=httpx.MockTransport(respond)))
    with TestClient(app) as client:
        reply = client.post("/api/chat", json={"message": SECRET})
    assert reply.status_code == 200
    assert set(reply.json()) == {"session_id", "response", "provider", "model"}
    model, backend = records(capfd)
    assert model["model_ms"] == backend["backend_total_ms"] == 12
    assert model["provider_inference_ms"] == 3
    assert backend.get("ttft_ms") is None


def test_local_recall_and_invalid_header_choose_a_safe_id_and_no_model_timings(clock, capfd):
    with TestClient(app) as client:
        reply = client.post(
            "/api/chat/stream", json={"message": "What are my previous two prompts?"},
            headers={HEADER: SECRET},
        )
    assert [event["type"] for event in sse(reply)] == ["session", "token", "done"]
    backend, = records(capfd)
    assert backend["event"] == "backend" and backend["status"] == "success"
    assert UUID(backend["turn_id"]).version == 4
    assert backend.get("ttft_ms") is None and backend.get("model_total_ms") is None


def test_cancelled_stream_records_cleanup_and_terminal_time(clock, monkeypatch, capfd):
    closed = []

    async def generate(*args):
        try:
            clock.advance(3)
            yield {"content": SECRET}
            await anyio.sleep_forever()
        finally:
            closed.append(True)

    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", generate)

    async def disconnect():
        token_sent = anyio.Event()
        received_body = False
        events = []

        async def receive():
            nonlocal received_body
            if not received_body:
                received_body = True
                clock.advance(2)
                return {"type": "http.request", "body": b'{"message":"Hello"}', "more_body": False}
            await token_sent.wait()
            clock.advance(7)
            return {"type": "http.disconnect"}

        async def send(message):
            if message.get("body"):
                events.append(json.loads(message["body"][6:]))
                if events[-1]["type"] == "token":
                    token_sent.set()
                    await anyio.sleep_forever()

        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1",
            "method": "POST", "scheme": "http", "path": "/api/chat/stream", "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        }
        with anyio.fail_after(3):
            await app(scope, receive, send)
        assert [event["type"] for event in events] == ["session", "token"]
        with connection.get_db_connection() as db:
            messages = connection.get_messages(db, events[0]["session_id"], include_details=True)
        assert messages[-1]["interrupted"] is True

    anyio.run(disconnect)
    assert closed == [True]
    model, backend = records(capfd)
    assert model["status"] == backend["status"] == "cancelled"
    assert model["model_ms"] == 10
    assert backend["backend_total_ms"] == 12 and backend["ttft_ms"] == 3


def test_approved_action_joins_by_approval_id_without_counting_user_wait(clock, monkeypatch, capfd):
    async def generate(*args):
        clock.advance(4)
        yield {"tool_calls": [{"function": {"name": "create_folder", "arguments": {"path": "reports"}}}]}

    def create_folder(arguments):
        clock.advance(8)
        return {"path": SECRET}

    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", generate)
    monkeypatch.setattr(routes.conversation_service.tool_executor.registry.get("create_folder"), "execute", create_folder)
    with TestClient(app) as client:
        events = sse(client.post("/api/chat/stream", json={"message": "Create a folder"}))
        approval = next(event for event in events if event["type"] == "tool.approval_required")
        approval_id = approval["approval_id"]
        url = f"/api/conversations/{approval['session_id']}/approvals/{approval_id}/decision"
        clock.advance(1000)
        approval_turn = str(uuid4())
        assert client.post(url, headers={HEADER: approval_turn}, json={"decision": "approve"}).json()["status"] == "succeeded"
        assert client.post(url, json={"decision": "approve"}).json()["status"] == "succeeded"
    model, request, tool, decision, repeat = records(capfd)
    assert [row["event"] for row in (model, request, tool, decision, repeat)] == [
        "model", "backend", "tool", "backend", "backend",
    ]
    assert request.get("ttft_ms") is None
    assert all(row["approval_id"] == approval_id for row in (request, tool, decision, repeat))
    assert tool["turn_id"] == decision["turn_id"] == approval_turn
    assert tool["tool_ms"] == decision["tool_total_ms"] == decision["backend_total_ms"] == 8
    assert repeat.get("tool_total_ms") is None


@pytest.mark.parametrize("failure,status", [(ValueError, "error"), (CancelledError, "cancelled")])
def test_tool_timing_measures_execution_failures_but_excludes_invalid_requests(
    clock, monkeypatch, capfd, failure, status,
):
    from app.core.timings import timing_turn

    executor = routes.conversation_service.tool_executor
    calls = []

    def execute(arguments):
        calls.append(arguments)
        clock.advance(9)
        raise failure(SECRET)

    monkeypatch.setattr(executor.registry.get("read_text_file"), "execute", execute)
    with timing_turn():
        assert not executor.execute("read_text_file", {})["success"]
        if status == "cancelled":
            with pytest.raises(CancelledError):
                executor.execute("read_text_file", {"path": FILENAME})
        else:
            assert not executor.execute("read_text_file", {"path": FILENAME})["success"]
    assert calls == [{"path": FILENAME}]
    tool, = records(capfd)
    assert tool["event"] == "tool" and tool["status"] == status and tool["tool_ms"] == 9


def test_timings_default_off(clock, monkeypatch, capfd):
    monkeypatch.delenv("AIVA_TIMINGS")
    with TestClient(app) as client:
        assert client.post("/api/chat", json={"message": "What was your previous response?"}).status_code == 200
    assert records(capfd) == []


def test_voice_turn_times_transcription_and_first_audio_across_threads(clock, tmp_path, monkeypatch, capfd):
    assistant = voice_assistant.AIVAVoiceAssistant()
    assistant.tts.output_dir = tmp_path / "audio"
    main_thread = get_ident()
    worker_threads = []
    sent_headers = []

    def read():
        clock.advance(30)
        return object()

    @contextmanager
    def open_microphone():
        yield SimpleNamespace(read=read)
        clock.advance(2)

    def transcribe(*args, **kwargs):
        clock.advance(3)

        def segments():
            clock.advance(4)
            yield SimpleNamespace(text=SECRET)
            clock.advance(5)
            yield SimpleNamespace(text=FILENAME)

        return segments(), None

    assistant.stt.model = SimpleNamespace(transcribe=transcribe)
    monkeypatch.setattr(assistant.stt, "open_microphone", open_microphone)
    monkeypatch.setattr(voice_assistant, "VoiceActivityDetector", lambda: SimpleNamespace(feed=lambda block: (True, block)))
    inputs = iter(["", KeyboardInterrupt()])

    def input_line(prompt):
        value = next(inputs)
        if isinstance(value, KeyboardInterrupt):
            raise value
        return value

    monkeypatch.setattr("builtins.input", input_line)
    monkeypatch.setattr(voice_assistant, "sleep", lambda _: clock.advance(300))
    monkeypatch.setattr(voice_assistant, "escape_pressed", lambda: False)

    async def model(*args):
        clock.advance(7)
        yield {"content": SECRET}
        clock.advance(1)

    monkeypatch.setattr(routes.conversation_service.ai, "generate_stream_with_tools", model)

    @contextmanager
    def piper(command, **kwargs):
        worker_threads.append(get_ident())
        clock.advance(10)
        with wave.open(str(Path(command[-1])), "wb") as output:
            output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            output.writeframes(b"\x01\0" * 4)
        yield SimpleNamespace(poll=lambda: 0, returncode=0)

    class OutputStream:
        def __init__(self, *, callback, finished_callback, **kwargs):
            self.callback = callback
            self.finished_callback = finished_callback

        def start(self):
            def buffer():
                clock.advance(4)
                try:
                    self.callback(bytearray(8), 4, None, None)
                except CallbackStop:
                    pass
                clock.advance(6)
                self.finished_callback()

            thread = Thread(target=buffer)
            thread.start()
            thread.join()

        def close(self):
            pass

    class CallbackStop(Exception):
        pass

    monkeypatch.setattr(text_to_speech.subprocess, "Popen", piper)
    monkeypatch.setattr(text_to_speech, "get_audio", lambda: SimpleNamespace(
        RawOutputStream=OutputStream, CallbackStop=CallbackStop, PortAudioError=RuntimeError,
    ))
    with TestClient(app) as api:
        def respond(request):
            sent_headers.append(request.headers.get(HEADER))
            result = api.post(request.url.path, content=request.content, headers=request.headers)
            return httpx.Response(result.status_code, content=result.content)

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            monkeypatch.setattr(voice_assistant.httpx, "stream", client.stream)
            assistant.run()

    rows = records(capfd)
    assert [row["event"] for row in rows] == ["transcription", "model", "backend", "synthesis", "voice"]
    assert set(sent_headers) == {row["turn_id"] for row in rows}
    assert UUID(sent_headers[0]).version == 4
    assert worker_threads and worker_threads[0] != main_thread
    assert rows[0]["transcription_ms"] == 12
    assert rows[3]["synthesis_ms"] == 10
    assert rows[4]["voice_total_ms"] == 42 and rows[4]["first_audio_ms"] == 36
    assert rows[4]["first_text_ms"] == 22 and rows[4]["first_audio_source"] == "software_buffer_submission"


@pytest.mark.parametrize("key", ["Esc", "Ctrl+C"])
def test_voice_timing_marks_playback_cancellation_after_worker_cleanup(clock, monkeypatch, capfd, key):
    from app.core.timings import voice_turn

    started = Event()
    stopped = Event()
    assistant = voice_assistant.AIVAVoiceAssistant()

    def play(text, *, stop_event):
        clock.advance(9)
        started.set()
        assert stop_event.wait(3)
        stopped.set()

    def stop_playback():
        assert started.wait(3)
        clock.advance(4)
        if key == "Ctrl+C":
            raise KeyboardInterrupt
        return True

    monkeypatch.setattr(assistant.tts, "speak", play)
    monkeypatch.setattr(voice_assistant, "escape_pressed", stop_playback)
    if key == "Ctrl+C":
        with pytest.raises(KeyboardInterrupt), voice_turn(typed=True):
            assistant.speak(SECRET)
    else:
        with voice_turn(typed=True):
            assert assistant.speak(SECRET) is False
    assert stopped.is_set()
    voice, = records(capfd)
    assert voice["event"] == "voice" and voice["status"] == "cancelled" and voice["voice_total_ms"] == 13
    assert voice.get("first_audio_ms") is None

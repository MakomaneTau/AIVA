import json
import logging
import os
import sys
import time
from asyncio import CancelledError
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID, uuid4


TURN_HEADER = "X-AIVA-Turn-ID"


class _StderrHandler(logging.Handler):
    def emit(self, record):
        try:
            sys.stderr.write(self.format(record) + "\n")
            sys.stderr.flush()
        except (AttributeError, OSError, ValueError):
            # An unavailable stderr must not affect the request or playback.
            pass


_logger = logging.getLogger("aiva.timings")
_logger.setLevel(logging.INFO)
_logger.propagate = False
_logger.addHandler(_StderrHandler())


def timings_enabled() -> bool:
    return os.getenv("AIVA_TIMINGS") == "1"


def now_ns() -> int:
    return time.perf_counter_ns()


def _ms(nanoseconds):
    return nanoseconds / 1_000_000


def failure_status(error: BaseException) -> str:
    return "cancelled" if isinstance(error, (CancelledError, GeneratorExit, KeyboardInterrupt)) else "error"


def _validated_uuid(value: str | None) -> str | None:
    if value is not None and len(value) == 36:
        try:
            parsed = UUID(value)
        except ValueError:
            return None
        if parsed.version == 4 and str(parsed) == value.lower():
            return str(parsed)
    return None


@dataclass
class TurnTimings:
    turn_id: str
    approval_id: str | None = None
    model_rounds: int = 0
    model_total_ns: int = 0
    tool_total_ns: int | None = None
    first_model_ns: int | None = None
    first_model_text_ns: int | None = None
    stream_error: bool = False
    capture_end_ns: int | None = None
    first_text_ns: int | None = None
    first_audio_ns: int | None = None
    voice_end_ns: int | None = None
    voice_status: str = "success"

    def _record(self, event: str, status: str, **fields):
        record = {"event": event, "turn_id": self.turn_id, "status": status, **fields}
        if self.approval_id is not None:
            record["approval_id"] = self.approval_id
        _logger.info("%s", json.dumps(record, separators=(",", ":")))

    def link_approval(self, approval_id: str):
        self.approval_id = _validated_uuid(approval_id)

    def mark_model_text(self):
        if self.first_model_text_ns is None:
            self.first_model_text_ns = now_ns()

    def finish_backend(self, operation: str, status: str, elapsed_ns: int):
        fields = {"operation": operation, "backend_total_ms": _ms(elapsed_ns)}
        if self.model_rounds:
            fields["model_total_ms"] = _ms(self.model_total_ns)
        if self.tool_total_ns is not None:
            fields["tool_total_ms"] = _ms(self.tool_total_ns)
        if self.first_model_text_ns is not None and self.first_model_ns is not None:
            fields["ttft_ms"] = _ms(self.first_model_text_ns - self.first_model_ns)
        self._record("backend", status, **fields)

    def mark_capture_end(self):
        if self.capture_end_ns is None:
            self.capture_end_ns = now_ns()

    def mark_first_text(self):
        if self.first_text_ns is None:
            self.first_text_ns = now_ns()

    def mark_first_audio(self):
        if self.first_audio_ns is None:
            self.first_audio_ns = now_ns()

    def finish_voice_stage(self, status: str):
        self.voice_end_ns = now_ns()
        self.voice_status = status

    def record_voice(self):
        if self.capture_end_ns is None:
            return
        end = self.voice_end_ns if self.voice_end_ns is not None else now_ns()
        fields = {"voice_total_ms": _ms(end - self.capture_end_ns)}
        if self.first_text_ns is not None:
            fields["first_text_ms"] = _ms(self.first_text_ns - self.capture_end_ns)
        if self.first_audio_ns is not None:
            fields["first_audio_ms"] = _ms(self.first_audio_ns - self.capture_end_ns)
            fields["first_audio_source"] = "software_buffer_submission"
        self._record("voice", self.voice_status, **fields)


@dataclass
class _Span:
    started_ns: int
    status: str = "success"
    provider_ns: int | None = None


_turn = ContextVar[TurnTimings | None]("aiva_turn_timings", default=None)
_model_span = ContextVar[_Span | None]("aiva_model_timing", default=None)


def get_timings() -> TurnTimings | None:
    return _turn.get()


@contextmanager
def timing_turn(header: str | None = None):
    state = TurnTimings(_validated_uuid(header) or str(uuid4()))
    token = _turn.set(state)
    try:
        yield state
    finally:
        _turn.reset(token)


@contextmanager
def voice_turn(*, typed: bool):
    if not timings_enabled():
        yield
        return
    with timing_turn() as state:
        if typed:
            state.mark_capture_end()
        try:
            yield
        except BaseException as error:
            state.finish_voice_stage(failure_status(error))
            raise
        finally:
            state.record_voice()


@contextmanager
def measure(event: str):
    state = get_timings()
    if state is None:
        yield None
        return
    span = _Span(now_ns())
    token = None
    if event == "model":
        token = _model_span.set(span)
        state.model_rounds += 1
        if state.first_model_ns is None:
            state.first_model_ns = span.started_ns
    try:
        yield span
    except BaseException as error:
        span.status = failure_status(error)
        raise
    finally:
        elapsed_ns = now_ns() - span.started_ns
        fields = {f"{event}_ms": _ms(elapsed_ns)}
        if event == "model":
            _model_span.reset(token)
            state.model_total_ns += elapsed_ns
            fields["round"] = state.model_rounds
            if span.provider_ns is not None:
                fields["provider_inference_ms"] = _ms(span.provider_ns)
        elif event == "tool":
            state.tool_total_ns = (state.tool_total_ns or 0) + elapsed_ns
        state._record(event, span.status, **fields)


def record_provider_inference(data: dict):
    if span := _model_span.get():
        durations = (data.get("prompt_eval_duration"), data.get("eval_duration"))
        if all(type(value) is int and 0 <= value < 2**63 for value in durations):
            span.provider_ns = sum(durations)

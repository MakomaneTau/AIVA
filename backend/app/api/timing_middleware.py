import re

from app.core.timings import TURN_HEADER, failure_status, now_ns, timing_turn, timings_enabled


_OPERATIONS = {"/api/chat": "chat", "/api/chat/stream": "stream"}
_APPROVAL_DECISION = re.compile(r"/api/conversations/[^/]+/approvals/[^/]+/decision")


class TimingMiddleware:
    """Measure the ASGI request through its final body or disconnect."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or not timings_enabled():
            return await self.app(scope, receive, send)
        path = scope["path"]
        operation = _OPERATIONS.get(path)
        if not operation:
            if not _APPROVAL_DECISION.fullmatch(path):
                return await self.app(scope, receive, send)
            operation = "approval"

        start = now_ns()
        header_name = TURN_HEADER.lower().encode("ascii")
        header = next((value.decode("latin-1") for name, value in scope["headers"] if name == header_name), None)
        terminal = None
        response_status = 200
        with timing_turn(header) as state:
            def finish(status):
                nonlocal terminal
                if terminal is None:
                    terminal = status, now_ns()

            async def timed_receive():
                message = await receive()
                if message["type"] == "http.disconnect":
                    finish("cancelled")
                return message

            async def timed_send(message):
                nonlocal response_status
                try:
                    await send(message)
                except OSError:
                    finish("cancelled")
                    raise
                if message["type"] == "http.response.start":
                    response_status = message["status"]
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    finish("error" if response_status >= 400 or state.stream_error else "success")

            try:
                await self.app(scope, timed_receive, timed_send)
            except BaseException as error:
                finish(failure_status(error))
                raise
            finally:
                if terminal is None:
                    finish("cancelled")
                status, end = terminal
                state.finish_backend(operation, status, end - start)

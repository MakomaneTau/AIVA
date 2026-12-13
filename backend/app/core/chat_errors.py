import httpx


AI_TIMEOUT = "AIVA's AI service timed out."
AI_UNAVAILABLE = "AIVA cannot connect to the local AI service."
AI_INCOMPLETE = "The local AI service ended the chat stream before it completed."
CHAT_FAILED = "AIVA could not process the request."
PUBLIC_CHAT_ERRORS = frozenset({AI_TIMEOUT, AI_UNAVAILABLE, AI_INCOMPLETE, CHAT_FAILED})


class IncompleteAIResponse(RuntimeError):
    pass


def public_chat_error(error: Exception) -> tuple[int, str]:
    if isinstance(error, httpx.TimeoutException):
        return 504, AI_TIMEOUT
    if isinstance(error, httpx.RequestError):
        return 503, AI_UNAVAILABLE
    if isinstance(error, IncompleteAIResponse):
        return 503, AI_INCOMPLETE
    return 503, CHAT_FAILED

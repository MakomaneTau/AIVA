from turtle import st

from pydantic import BaseModel, Field

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    session_id: str | None = None

class ChatResponse(BaseModel):
    session_id: str
    response: str
    provider: str
    model: str
    
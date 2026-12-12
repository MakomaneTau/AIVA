from pydantic import BaseModel, Field

from app.schemas.approval import ToolApproval


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    session_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str | None
    response: str
    provider: str
    model: str
    approval: ToolApproval | None = None

import json

import anyio
from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.schemas.approval import ApprovalDecisionRequest, ToolApproval
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.conversation import ConversationService
from app.schemas.memory import MemoryCreate, MemoryUpdate
from app.services.memory.memory_service import MemoryService

router = APIRouter()

conversation_service = ConversationService()


class ChatStreamResponse(StreamingResponse):
    async def __call__(self, scope, receive, send):
        async def send_events():
            try:
                await self.stream_response(send)
            except OSError:
                # ASGI servers can also report a closed connection on send.
                pass
            finally:
                group.cancel_scope.cancel()
                with anyio.CancelScope(shield=True):
                    await self.body_iterator.aclose()

        async with anyio.create_task_group() as group:
            group.start_soon(send_events)
            await self.listen_for_disconnect(receive)
            group.cancel_scope.cancel()


@router.get("/health")
async def health_check():

    return {
        "status": "healthy",
        "application": "AIVA"
    }


@router.post("/api/chat", response_model=ChatResponse, response_model_exclude_unset=True)
async def chat(request: ChatRequest):

    result = await conversation_service.chat(
        message=request.message,
        session_id=request.session_id
    )

    return result


@router.get("/api/conversations")
async def list_conversations():

    return conversation_service.list_conversations()


@router.get("/api/conversations/{session_id}")
async def get_conversation(session_id: str):

    return conversation_service.get_conversation(session_id)


@router.delete("/api/conversations/{session_id}")
async def delete_conversation(session_id: str):

    return conversation_service.delete_conversation(session_id)


@router.get("/api/conversations/{session_id}/approvals/pending", response_model=list[ToolApproval])
def pending_tool_approvals(session_id: str):
    return conversation_service.approvals.pending(session_id)


@router.post(
    "/api/conversations/{session_id}/approvals/{approval_id}/decision",
    response_model=ToolApproval,
)
def decide_tool_approval(session_id: str, approval_id: str, request: ApprovalDecisionRequest):
    return conversation_service.approvals.decide(session_id, approval_id, request.decision)


@router.post("/api/chat/stream")
async def stream_chat(request: ChatRequest):
    events = conversation_service.stream_chat(
        message=request.message,
        session_id=request.session_id,
    )
    # Start the turn before sending HTTP headers so invalid sessions can return 404.
    first_event = await anext(events)

    async def event_generator():
        try:
            yield f"data: {json.dumps(first_event)}\n\n"
            async for event in events:
                yield f"data: {json.dumps(event)}\n\n"
        finally:
            with anyio.CancelScope(shield=True):
                await events.aclose()

    return ChatStreamResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )


memory_service = MemoryService()


@router.post("/api/memories")
async def create_memory(request: MemoryCreate):
    return memory_service.save_memory(
        content=request.content,
        category=request.category
    )


@router.get("/api/memories")
async def list_memories():
    return memory_service.get_memories()


@router.put("/api/memories/{memory_id}")
async def update_memory(
    memory_id: int,
    request: MemoryUpdate
):
    return memory_service.update_memory(
        memory_id=memory_id,
        content=request.content,
        category=request.category
    )


@router.delete("/api/memories/{memory_id}")
async def delete_memory(memory_id: int):
    return memory_service.delete_memory(memory_id)

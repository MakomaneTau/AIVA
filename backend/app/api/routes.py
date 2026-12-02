import json
from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app.schemas.chat import ChatRequest, ChatResponse
from app.services.conversation import ConversationService

router = APIRouter()

conversation_service = ConversationService()


@router.get("/health")
async def health_check():

    return {
        "status": "healthy",
        "application": "AIVA"
    }


@router.post("/api/chat", response_model=ChatResponse)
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


@router.post("/api/chat/stream")
async def stream_chat(request: ChatRequest):

    async def event_generator():

        async for event in conversation_service.stream_chat(
            message=request.message,
            session_id=request.session_id
        ):

            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no"
        }
    )



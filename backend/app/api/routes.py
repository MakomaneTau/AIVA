
from fastapi import APIRouter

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

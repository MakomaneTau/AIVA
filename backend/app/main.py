from contextlib import asynccontextmanager
from sqlite3 import Error as SQLiteError

import anyio
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.api.timing_middleware import TimingMiddleware
from app.database.connection import initialize_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        await anyio.to_thread.run_sync(initialize_database)
    except (SQLiteError, OSError, ValueError):
        raise RuntimeError(
            "Could not initialize AIVA's SQLite storage. Check DATABASE_PATH and directory permissions."
        ) from None
    yield

app = FastAPI(
    title="AIVA API",
    description="Hybrid Local-First Personal AI Assistant",
    version="1.0.0",
    lifespan=lifespan
)

app.add_middleware(TimingMiddleware)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def safe_chat_validation(request: Request, error: RequestValidationError):
    if request.url.path.rstrip("/") not in ("/api/chat", "/api/chat/stream"):
        return await request_validation_exception_handler(request, error)
    details = [
        {key: issue[key] for key in ("type", "loc", "msg")}
        for issue in error.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": details})


@app.get("/")
async def root():

    return {
        "message": "Welcome to AIVA",
        "status": "online"
    }

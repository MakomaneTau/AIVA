from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.database.connection import initialize_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    yield

app = FastAPI(
    title="AIVA API",
    description="Hybrid Local-First Personal AI Assistant",
    version="1.0.0",
    lifespan=lifespan
)

app.include_router(router)

@app.get("/")
async def root():

    return {
        "message": "Welcome to AIVA",
        "status": "online"
    }
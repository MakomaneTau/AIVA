import os
from dotenv import load_dotenv

load_dotenv()

OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://localhost:11434"
)

OLLAMA_MODEL = os.getenv(
    "OLLAMA_MODEL",
    "gemma4:e2b"
)

CHAT_CONTEXT_TOKENS = max(4096, int(os.getenv("AIVA_CONTEXT_TOKENS", "8192")))
CHAT_REPLY_TOKENS = min(2048, CHAT_CONTEXT_TOKENS // 4)

DATABASE_PATH = os.getenv(
    "DATABASE_PATH",
    "aiva.db"
)

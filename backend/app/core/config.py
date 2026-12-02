import os
from dotenv import load_dotenv

load_dotenv()

OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://localhost::11434"
)

OLLAMA_MODEL = os.getenv(
    "OLLAMA_MODEL",
    "gemma4:e2b"
)

DATABASE_PATH = os.getenv(
    "DATABASE_PATH",
    "aiva.db"
)
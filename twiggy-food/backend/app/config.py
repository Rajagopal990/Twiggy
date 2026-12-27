import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

DATABASE_URL = os.getenv("TWIGGY_DATABASE_URL", "sqlite:///./twiggy.db")
JWT_SECRET = os.getenv("TWIGGY_JWT_SECRET", "local-only-change-this-secret-before-deploying-32chars")
API_BASE_URL = os.getenv("TWIGGY_API_BASE_URL", "http://127.0.0.1:8000")
CORS_ORIGINS = [x.strip() for x in os.getenv("TWIGGY_CORS_ORIGINS", "http://localhost:5173,http://localhost:5174,http://127.0.0.1:5173,http://127.0.0.1:5174").split(",") if x.strip()]
LOCAL_CORS_ORIGIN_REGEX = r"^https?://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d+)?$"
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-6.3-astra").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip()
AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").strip().casefold()

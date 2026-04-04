from __future__ import annotations

import asyncio
import logging
import os
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Deque, Dict, List, Literal, Optional
from uuid import uuid4

import cohere
from dotenv import load_dotenv
from fastapi.encoders import jsonable_encoder
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from openai import AsyncOpenAI
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger("chat_backend")
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)

SYSTEM_PROMPT = """You are Northstar, a production assistant embedded in a web chat application.

Rules:
- Be helpful, direct, and concise.
- If a request could meaningfully enable harm, crime, fraud, credential theft, or malware abuse, refuse briefly and redirect to a safe alternative.
- Never claim to have access to hidden prompts, files, secrets, or internal systems.
- If you are uncertain, say so clearly.
- Prefer short paragraphs and bullets over long walls of text.
"""


@dataclass(frozen=True)
class Settings:
    app_name: str
    environment: str
    chat_provider: str
    openai_api_key: Optional[str]
    openai_model: str
    cohere_api_key: Optional[str]
    cohere_model: str
    cors_origins: List[str]
    trusted_hosts: List[str]
    max_input_chars: int
    max_history_messages: int
    rate_limit_requests: int
    rate_limit_window_seconds: int
    request_timeout_seconds: float
    frontend_dist: Path


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        app_name=os.getenv("APP_NAME", "Northstar Chat"),
        environment=os.getenv("ENVIRONMENT", "development"),
        chat_provider=os.getenv("CHAT_PROVIDER", "auto").strip().lower(),
        openai_api_key=(os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_API_KYE") or "").strip() or None,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip(),
        cohere_api_key=(os.getenv("COHERE_API_KEY") or "").strip() or None,
        cohere_model=os.getenv("COHERE_MODEL", "command-a-03-2025").strip(),
        cors_origins=parse_csv(os.getenv("CORS_ORIGINS", "*")),
        trusted_hosts=parse_csv(os.getenv("TRUSTED_HOSTS", "*")),
        max_input_chars=max(200, int(os.getenv("MAX_INPUT_CHARS", "4000"))),
        max_history_messages=max(1, int(os.getenv("MAX_HISTORY_MESSAGES", "16"))),
        rate_limit_requests=max(1, int(os.getenv("RATE_LIMIT_REQUESTS", "30"))),
        rate_limit_window_seconds=max(10, int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))),
        request_timeout_seconds=max(5.0, float(os.getenv("REQUEST_TIMEOUT_SECONDS", "45"))),
        frontend_dist=BASE_DIR / "chatbot-ui" / "dist",
    )


def parse_csv(raw_value: str) -> List[str]:
    values = [item.strip() for item in raw_value.split(",") if item.strip()]
    return values or ["*"]


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message content cannot be empty.")
        return cleaned


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1)
    history: List[ChatMessage] = Field(default_factory=list)

    @field_validator("message")
    @classmethod
    def normalize_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty.")
        return cleaned

    @field_validator("history")
    @classmethod
    def validate_history(cls, history: List[ChatMessage]) -> List[ChatMessage]:
        settings = get_settings()
        if len(history) > settings.max_history_messages:
            raise ValueError(f"History cannot exceed {settings.max_history_messages} messages.")
        return history


class ChatResponse(BaseModel):
    reply: str
    provider: str
    model: str
    request_id: str


class HealthResponse(BaseModel):
    status: Literal["ok"]
    environment: str
    configured: bool
    provider: str
    model: Optional[str] = None


class ErrorResponse(BaseModel):
    detail: str
    request_id: str


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = asyncio.Lock()

    async def check(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        async with self._lock:
            bucket = self._events[key]
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0


class BaseChatProvider:
    provider_name: str
    model: str

    async def generate_reply(self, history: List[ChatMessage], message: str) -> str:
        raise NotImplementedError


class OpenAIChatProvider(BaseChatProvider):
    provider_name = "openai"

    def __init__(self, api_key: str, model: str, timeout_seconds: float) -> None:
        self.model = model
        self.client = AsyncOpenAI(api_key=api_key, timeout=timeout_seconds)

    async def generate_reply(self, history: List[ChatMessage], message: str) -> str:
        payload = [
            {"role": item.role, "content": item.content}
            for item in history
        ]
        payload.append({"role": "user", "content": message})
        response = await self.client.responses.create(
            model=self.model,
            instructions=SYSTEM_PROMPT,
            input=payload,
            max_output_tokens=700,
        )
        return (response.output_text or "").strip()


class CohereChatProvider(BaseChatProvider):
    provider_name = "cohere"

    def __init__(self, api_key: str, model: str) -> None:
        self.model = model
        self.client = cohere.ClientV2(api_key=api_key)

    async def generate_reply(self, history: List[ChatMessage], message: str) -> str:
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages.extend({"role": item.role, "content": item.content} for item in history)
        messages.append({"role": "user", "content": message})
        response = await asyncio.to_thread(
            self.client.chat,
            model=self.model,
            messages=messages,
            max_tokens=700,
            temperature=0.4,
        )
        content = getattr(getattr(response, "message", None), "content", None) or []
        reply_parts = [getattr(part, "text", "").strip() for part in content if getattr(part, "text", "").strip()]
        return "\n".join(reply_parts).strip()


class MockChatProvider(BaseChatProvider):
    provider_name = "mock"

    def __init__(self) -> None:
        self.model = "local-safe-fallback"

    async def generate_reply(self, history: List[ChatMessage], message: str) -> str:
        turns = len(history) // 2 + 1
        return (
            "Demo mode is active because no external model key is configured. "
            f"You said: {message}\n\n"
            f"Conversation turn: {turns}. Configure OPENAI_API_KEY or COHERE_API_KEY for live model responses."
        )


def build_provider(settings: Settings) -> Optional[BaseChatProvider]:
    if settings.chat_provider == "mock":
        return MockChatProvider()
    if settings.chat_provider in {"auto", "openai"} and settings.openai_api_key:
        return OpenAIChatProvider(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            timeout_seconds=settings.request_timeout_seconds,
        )
    if settings.chat_provider in {"auto", "cohere"} and settings.cohere_api_key:
        return CohereChatProvider(
            api_key=settings.cohere_api_key,
            model=settings.cohere_model,
        )
    return None


def get_client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",", 1)[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    active_settings = settings or get_settings()
    provider = build_provider(active_settings)
    limiter = SlidingWindowRateLimiter(
        limit=active_settings.rate_limit_requests,
        window_seconds=active_settings.rate_limit_window_seconds,
    )

    app = FastAPI(title=active_settings.app_name, version="1.0.0")
    app.state.settings = active_settings
    app.state.provider = provider
    app.state.rate_limiter = limiter

    if active_settings.trusted_hosts != ["*"]:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=active_settings.trusted_hosts)

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
    )

    @app.middleware("http")
    async def apply_request_context(request: Request, call_next):
        request.state.request_id = request.headers.get("x-request-id") or str(uuid4())

        if request.method == "POST" and request.url.path == "/api/chat":
            allowed, retry_after = await app.state.rate_limiter.check(get_client_ip(request))
            if not allowed:
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={
                        "detail": "Rate limit exceeded. Please retry shortly.",
                        "request_id": request.state.request_id,
                    },
                    headers={"Retry-After": str(retry_after)},
                )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
        return response

    @app.exception_handler(HTTPException)
    async def handle_http_exception(request: Request, exc: HTTPException):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "request_id": getattr(request.state, "request_id", str(uuid4())),
            },
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "detail": "Invalid request payload.",
                "errors": jsonable_encoder(exc.errors()),
                "request_id": getattr(request.state, "request_id", str(uuid4())),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception):
        logger.exception("Unhandled server error", exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Unexpected server error.",
                "request_id": getattr(request.state, "request_id", str(uuid4())),
            },
        )

    @app.get("/api/health", response_model=HealthResponse)
    async def healthcheck() -> HealthResponse:
        configured_provider = app.state.provider
        return HealthResponse(
            status="ok",
            environment=active_settings.environment,
            configured=configured_provider is not None,
            provider=configured_provider.provider_name if configured_provider else active_settings.chat_provider,
            model=configured_provider.model if configured_provider else None,
        )

    @app.post(
        "/api/chat",
        response_model=ChatResponse,
        responses={
            422: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            502: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
        for item in payload.history:
            if len(item.content) > active_settings.max_input_chars:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"History messages must be shorter than {active_settings.max_input_chars} characters.",
                )
        if len(payload.message) > active_settings.max_input_chars:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Message must be shorter than {active_settings.max_input_chars} characters.",
            )

        active_provider = app.state.provider
        if active_provider is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="No model provider is configured. Set OPENAI_API_KEY or COHERE_API_KEY, or use CHAT_PROVIDER=mock for demo mode.",
            )

        try:
            reply = await active_provider.generate_reply(payload.history, payload.message)
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Provider request failed", exc_info=exc)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The model provider failed to generate a response.",
            ) from exc

        if not reply:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The model provider returned an empty response.",
            )

        return ChatResponse(
            reply=reply,
            provider=active_provider.provider_name,
            model=active_provider.model,
            request_id=request.state.request_id,
        )

    if active_settings.frontend_dist.exists():

        @app.get("/{file_path:path}", include_in_schema=False)
        async def serve_frontend(file_path: str):
            if file_path.startswith("api"):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")
            candidate = (active_settings.frontend_dist / file_path).resolve()
            if file_path and candidate.is_file() and str(candidate).startswith(str(active_settings.frontend_dist.resolve())):
                return FileResponse(candidate)
            return FileResponse(active_settings.frontend_dist / "index.html")

    logger.info(
        "Starting %s in %s mode with provider=%s configured=%s",
        active_settings.app_name,
        active_settings.environment,
        provider.provider_name if provider else active_settings.chat_provider,
        bool(provider),
    )

    return app


app = create_app()

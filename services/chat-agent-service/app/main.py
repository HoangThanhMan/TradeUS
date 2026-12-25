"""
TradeUS Chat Agent Service

RAG + tool-calling agent for the market chatbot. Owns retrieval over the news
index and orchestrates the three tools that read the platform's live data.
"""

import asyncio
import logging
import sys
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.mongodb import MongoDBSaver
from pymongo import MongoClient

from app.agent import Agent
from app.auth import require_secret
from app.config import settings
from app.health import router as health_router
from app.ingest import NewsIndexer, ingest_once
from app.limits import Limits
from app.llm import GeminiClient
from app.routes.chat_routes import router as chat_router
from app.tools import TOOL_DECLARATIONS, reset_clients, warmup
from app.trace_store import COLLECTION as TRACES
from app.trace_store import TraceStore


def setup_logging() -> None:
    """Configure logging based on settings."""
    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Check and log the configuration on startup, tear down clients on exit."""
    require_secret()
    logger = logging.getLogger(__name__)
    logger.info(f"Starting {settings.service_name} v{settings.version}")
    logger.info(f"Agent backend: {settings.agent_backend}")
    logger.info(f"Embedding backend: {settings.embedding_backend}")
    logger.info(
        f"Qdrant: {settings.qdrant_path or settings.qdrant_url} "
        f"({settings.qdrant_collection})"
    )
    logger.info(f"prediction-service: {settings.prediction_service_url}")
    logger.info(f"sentiment-service: {settings.sentiment_service_url}")

    # Indexed news and conversations are on servers of their own; a request must
    # not be the first to find out how long connecting takes. Never fatal: the
    # agent answers without either.
    try:
        await asyncio.to_thread(warmup)
    except Exception as e:
        logger.warning(f"News search is not available yet: {e}")

    mongo = MongoClient(settings.mongodb_url, serverSelectionTimeoutMS=2000)
    app.state.traces = TraceStore(mongo[settings.memory_database][TRACES])
    app.state.agent = Agent(
        build_llm(),
        lambda: MongoDBSaver(
            mongo,
            db_name=settings.memory_database,
            ttl=settings.memory_ttl_days * 24 * 3600,
        ),
        app.state.traces,
    )

    interval = settings.ingest_interval_seconds
    app.state.indexer = NewsIndexer(ingest_once, interval) if interval else None
    indexing = asyncio.create_task(app.state.indexer.run()) if interval else None

    yield

    logger.info(f"Shutting down {settings.service_name}")
    if indexing:
        indexing.cancel()
    mongo.close()
    reset_clients()


def build_llm() -> GeminiClient | None:
    """The configured model; None means every answer comes from the rules."""
    if settings.agent_backend == "rules":
        return None
    if not settings.gemini_api_key:
        logging.getLogger(__name__).warning(
            "No GEMINI_API_KEY is set: every question is answered by rules."
        )
        return None
    return GeminiClient(
        settings.gemini_api_key,
        settings.gemini_model,
        TOOL_DECLARATIONS,
        timeout_seconds=settings.gemini_timeout_seconds,
    )


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    setup_logging()

    app = FastAPI(
        title="TradeUS Chat Agent Service",
        description=(
            "Retrieval-augmented market assistant with tool calling over "
            "prediction-service, sentiment-service and a Qdrant news index."
        ),
        version=settings.version,
        docs_url="/docs" if settings.environment != "production" else None,
        redoc_url="/redoc" if settings.environment != "production" else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.limits = Limits(settings.chat_rate_per_minute, settings.chat_global_per_minute)
    app.state.traces = None  # connected at startup
    app.include_router(health_router)
    app.include_router(chat_router)

    @app.get("/", tags=["Root"])
    async def root() -> dict[str, Any]:
        """Service identity."""
        return {
            "service": settings.service_name,
            "version": settings.version,
            "environment": settings.environment,
            "docs": "/docs",
        }

    @app.get("/info", tags=["Root"])
    async def info() -> dict[str, Any]:
        """Capabilities and configuration, for debugging a deployed instance."""
        return {
            "features": ["tool-calling", "news-retrieval", "sse-streaming"],
            "tools": [
                {"name": tool["name"], "description": tool["description"]}
                for tool in TOOL_DECLARATIONS
            ],
            "endpoints": {
                "chat": "POST /chat (SSE)",
                "chat_debug": "POST /chat/debug (JSON + tool trace)",
                "health": "GET /health",
            },
            "config": {
                "agent_backend": settings.agent_backend,
                "embedding_backend": settings.embedding_backend,
                "max_tool_rounds": settings.max_tool_rounds,
                "qdrant_collection": settings.qdrant_collection,
            },
        }

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.debug,
    )

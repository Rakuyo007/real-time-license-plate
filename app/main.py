from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from loguru import logger

from app.config import get_settings
from app.recognizer import LicensePlateRecognizer
from app.realtime import RealtimePlateService, register_realtime_routes
from app.schemas import HealthResponse

settings = get_settings()

logger.info("Loading HyperLPR3 recognizer | detect_level={}", settings.detect_level)
recognizer = LicensePlateRecognizer(detect_level=settings.detect_level)
realtime_service: RealtimePlateService | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        yield
    finally:
        if realtime_service is not None:
            realtime_service.shutdown()


app = FastAPI(
    title="Real-time License Plate Service",
    description="Read Chinese license plates (blue / green / yellow) from a video stream over WebSocket.",
    version="0.1.0",
    lifespan=lifespan,
)
realtime_service = register_realtime_routes(app, recognizer, settings)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")

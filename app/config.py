from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="LPR_SERVICE_")

    # HyperLPR3 detection level: "low" (faster) or "high" (more accurate).
    detect_level: str = Field(default="low")
    # Number of consecutive frames whose top plate must match before a result
    # is emitted to the client.
    match_frames: int = Field(default=3, ge=1)
    # A frame's top plate only enters the streak when its confidence is strictly
    # greater than this threshold; lower-confidence frames are ignored.
    min_confidence: float = Field(default=0.9, ge=0, le=1)
    # When true, the server pushes a per-frame "frame" message with the
    # recognition result of every processed frame (useful for live preview).
    emit_frame_feedback: bool = Field(default=True)
    # Worker threads used for the (CPU-bound) recognition calls. Keep at 1
    # unless the underlying recognizer is verified thread-safe.
    realtime_workers: int = Field(default=1, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()

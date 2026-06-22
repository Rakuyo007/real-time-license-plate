from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="LPR_SERVICE_")

    # HyperLPR3 detection level: "low" (faster) or "high" (more accurate).
    detect_level: str = Field(default="low")
    # Number of consecutive frames whose top plate must match before the
    # session is closed and the result returned.
    match_frames: int = Field(default=3, ge=1)
    # A frame's top plate only enters the streak when its confidence is strictly
    # greater than this threshold; lower-confidence frames are ignored.
    min_confidence: float = Field(default=0.9, ge=0, le=1)
    # Worker threads used for the (CPU-bound) recognition calls. Keep at 1
    # unless the underlying recognizer is verified thread-safe.
    realtime_workers: int = Field(default=1, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()

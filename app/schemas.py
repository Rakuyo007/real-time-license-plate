from pydantic import BaseModel


class PlateBox(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int


class PlateDetection(BaseModel):
    code: str
    confidence: float
    plate_type: int
    plate_type_name: str
    area: float
    box: PlateBox


class RecognizeResult(BaseModel):
    code: str
    confidence: float
    plate_type: int
    plate_type_name: str
    matched_frames: int
    box: PlateBox


class HealthResponse(BaseModel):
    status: str

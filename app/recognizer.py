from __future__ import annotations

from dataclasses import dataclass

import hyperlpr3 as lpr3
import numpy as np

# HyperLPR3 plate-type index -> human readable name. The order is fixed by the
# HyperLPR3 type table; index is the 3rd element of each recognition record.
PLATE_TYPES = [
    "蓝牌",
    "黄牌单层",
    "白牌单层",
    "绿牌新能源",
    "黑牌港澳",
    "香港单层",
    "香港双层",
    "澳门单层",
    "澳门双层",
    "黄牌双层",
]


def plate_type_name(plate_type: int) -> str:
    if 0 <= plate_type < len(PLATE_TYPES):
        return PLATE_TYPES[plate_type]
    return "未知"


@dataclass
class PlateResult:
    code: str
    confidence: float
    plate_type: int
    plate_type_name: str
    box: tuple[int, int, int, int]
    area: float


class LicensePlateRecognizer:
    """Thin wrapper around HyperLPR3's ``LicensePlateCatcher``.

    Not guaranteed thread-safe; run ``recognize`` from a single worker thread.
    """

    def __init__(self, detect_level: str = "low") -> None:
        level = (
            getattr(lpr3, "DETECT_LEVEL_HIGH", 1)
            if detect_level.lower() == "high"
            else getattr(lpr3, "DETECT_LEVEL_LOW", 0)
        )
        self._catcher = lpr3.LicensePlateCatcher(detect_level=level)

    def recognize(self, frame: np.ndarray) -> list[PlateResult]:
        """Recognize all plates in ``frame``, sorted by box area descending."""
        plates: list[PlateResult] = []
        for record in self._catcher(frame):
            code = str(record[0])
            confidence = float(record[1])
            plate_type = int(record[2])
            x1, y1, x2, y2 = (int(value) for value in record[3])
            area = float(max(0, x2 - x1) * max(0, y2 - y1))
            plates.append(
                PlateResult(
                    code=code,
                    confidence=confidence,
                    plate_type=plate_type,
                    plate_type_name=plate_type_name(plate_type),
                    box=(x1, y1, x2, y2),
                    area=area,
                )
            )

        plates.sort(key=lambda plate: plate.area, reverse=True)
        return plates

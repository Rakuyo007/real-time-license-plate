from __future__ import annotations

import asyncio
import contextlib
import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from loguru import logger

from app.config import Settings
from app.recognizer import LicensePlateRecognizer, PlateResult

# Binary frame protocol shared with yolo-general-service so existing
# Android / camera clients work without changes.
FRAME_MESSAGE_MAGIC = b"YGS1"
FRAME_HEADER_PREFIX_SIZE = 8


class RealtimePlateService:
    def __init__(self, recognizer: LicensePlateRecognizer, settings: Settings) -> None:
        self.recognizer = recognizer
        self.settings = settings
        self.executor = ThreadPoolExecutor(
            max_workers=settings.realtime_workers,
            thread_name_prefix="realtime-lpr",
        )

    async def websocket_endpoint(self, websocket: WebSocket) -> None:
        await websocket.accept()

        client = websocket.client
        client_label = (
            f"{client.host}:{client.port}" if client is not None else "unknown"
        )
        logger.info(
            "Realtime client connected | client={} match_frames={}",
            client_label,
            self.settings.match_frames,
        )

        frame_state: dict[str, Any] = {"frame": None, "frame_id": None}
        frame_lock = asyncio.Lock()
        send_lock = asyncio.Lock()

        # Greet the client so it can confirm the session is ready.
        await self._send_json(
            websocket,
            send_lock,
            {
                "type": "connected",
                "match_frames": self.settings.match_frames,
                "min_confidence": self.settings.min_confidence,
            },
        )

        processor_task = asyncio.create_task(
            self._process_frames(
                websocket=websocket,
                frame_state=frame_state,
                frame_lock=frame_lock,
                send_lock=send_lock,
                client_label=client_label,
            )
        )

        try:
            # The server never closes on its own; it keeps receiving frames
            # until the client disconnects.
            while True:
                data = await websocket.receive_bytes()
                decoded = self._decode_frame_message(data)
                if decoded is None:
                    logger.warning(
                        "Realtime undecodable message | client={} bytes={} head={!r}",
                        client_label,
                        len(data),
                        data[:8],
                    )
                    continue

                frame_id, frame = decoded
                # Diagnostic: payload size + decoded resolution. Compare a local
                # run vs the Android client here — a sideways (height>width) or
                # tiny frame explains low recognition confidence.
                height, width = frame.shape[:2]
                logger.info(
                    "Realtime recv frame | client={} frame_id={} bytes={} decoded={}x{}",
                    client_label,
                    frame_id,
                    len(data),
                    width,
                    height,
                )
                async with frame_lock:
                    frame_state["frame"] = frame
                    frame_state["frame_id"] = frame_id

        except WebSocketDisconnect:
            logger.info("Realtime client disconnected | client={}", client_label)
        except Exception:
            logger.exception("Realtime websocket error | client={}", client_label)
        finally:
            processor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await processor_task
            logger.info("Realtime websocket session ended | client={}", client_label)

    def shutdown(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)

    async def _process_frames(
        self,
        websocket: WebSocket,
        frame_state: dict[str, Any],
        frame_lock: asyncio.Lock,
        send_lock: asyncio.Lock,
        client_label: str,
    ) -> None:
        loop = asyncio.get_running_loop()
        match_frames = self.settings.match_frames

        # Streak of consecutive (plate-bearing) frames whose top plate matches.
        streak_code: str | None = None
        streak_count = 0
        streak_top: PlateResult | None = None
        # Guard so one stable streak emits a single result; a new/changed plate
        # re-arms it. Prevents re-firing every frame now that we stay connected.
        result_emitted = False

        while True:
            await asyncio.sleep(0.01)

            async with frame_lock:
                if frame_state["frame"] is None:
                    continue
                frame = frame_state["frame"]
                frame_id = frame_state["frame_id"]
                frame_state["frame"] = None
                frame_state["frame_id"] = None

            try:
                plates = await loop.run_in_executor(
                    self.executor, self.recognizer.recognize, frame
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(
                    "Realtime recognition failed | frame_id={} error={}",
                    frame_id,
                    exc,
                )
                continue

            self._log_frame(frame_id, plates)
            await self._emit_frame_feedback(websocket, send_lock, frame_id, plates)

            # An empty frame is ignored: it does not advance or reset the streak.
            if not plates:
                continue

            top = plates[0]  # requirement 4: only the largest-area plate matters.

            # Only confident results enter the streak; an unreliable (low conf)
            # frame is ignored, like an empty frame.
            if top.confidence <= self.settings.min_confidence:
                logger.info(
                    "Realtime frame ignored (low confidence) | frame_id={} code={} conf={:.3f} threshold={}",
                    frame_id,
                    top.code,
                    top.confidence,
                    self.settings.min_confidence,
                )
                continue

            if streak_code == top.code:
                streak_count += 1
            else:
                streak_code = top.code
                streak_count = 1
                result_emitted = False  # new plate re-arms result emission
            streak_top = top

            logger.info(
                "Realtime streak | frame_id={} code={} count={}/{}",
                frame_id,
                streak_code,
                streak_count,
                match_frames,
            )

            if (
                streak_count >= match_frames
                and streak_top is not None
                and not result_emitted
            ):
                logger.info(
                    "Realtime result confirmed | client={} code={} type={} matched_frames={}",
                    client_label,
                    streak_top.code,
                    streak_top.plate_type_name,
                    streak_count,
                )
                await self._send_json(
                    websocket,
                    send_lock,
                    {
                        "type": "result",
                        "code": streak_top.code,
                        "confidence": streak_top.confidence,
                        "plate_type": streak_top.plate_type,
                        "plate_type_name": streak_top.plate_type_name,
                        "matched_frames": streak_count,
                        "box": {
                            "x1": streak_top.box[0],
                            "y1": streak_top.box[1],
                            "x2": streak_top.box[2],
                            "y2": streak_top.box[3],
                        },
                    },
                )
                # Stay connected; the client decides when to disconnect.
                result_emitted = True

    async def _emit_frame_feedback(
        self,
        websocket: WebSocket,
        send_lock: asyncio.Lock,
        frame_id: int | None,
        plates: list[PlateResult],
    ) -> None:
        if not self.settings.emit_frame_feedback:
            return

        await self._send_json(
            websocket,
            send_lock,
            {
                "type": "frame",
                "frame_id": frame_id,
                "plate_detected": bool(plates),
                "plates": [
                    {
                        "code": plate.code,
                        "confidence": plate.confidence,
                        "plate_type": plate.plate_type,
                        "plate_type_name": plate.plate_type_name,
                        "area": plate.area,
                        "box": {
                            "x1": plate.box[0],
                            "y1": plate.box[1],
                            "x2": plate.box[2],
                            "y2": plate.box[3],
                        },
                    }
                    for plate in plates
                ],
            },
        )

    @staticmethod
    def _log_frame(frame_id: int | None, plates: list[PlateResult]) -> None:
        if not plates:
            logger.info("Frame | frame_id={} plate_detected=no", frame_id)
            return

        summary = "; ".join(
            f"[{plate.plate_type_name}]{plate.code} "
            f"area={plate.area:.0f} conf={plate.confidence:.3f}"
            for plate in plates
        )
        logger.info(
            "Frame | frame_id={} plate_detected=yes count={} plates(area desc)={}",
            frame_id,
            len(plates),
            summary,
        )

    @staticmethod
    async def _send_json(
        websocket: WebSocket,
        send_lock: asyncio.Lock,
        payload: dict[str, Any],
    ) -> None:
        text = json.dumps(payload, ensure_ascii=False)
        logger.info("Realtime send | type={} payload={}", payload.get("type"), text)
        async with send_lock:
            await websocket.send_text(text)

    # ------------------------------------------------------------------
    # Frame decoding (ported from yolo-general-service for compatibility).
    # ------------------------------------------------------------------
    @staticmethod
    def _decode_frame_message(data: bytes) -> tuple[int, np.ndarray] | None:
        if data.startswith(FRAME_MESSAGE_MAGIC):
            return RealtimePlateService._decode_framed_message(data)

        if len(data) < 8:
            return None

        frame_id = int.from_bytes(data[:8], byteorder="big", signed=False)
        jpeg_bytes = data[8:]
        image_array = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(image_array, cv2.IMREAD_COLOR)
        if frame is None:
            return None

        return frame_id, frame

    @staticmethod
    def _decode_framed_message(data: bytes) -> tuple[int, np.ndarray] | None:
        if len(data) < FRAME_HEADER_PREFIX_SIZE:
            return None

        header_size = int.from_bytes(data[4:8], byteorder="big", signed=False)
        header_start = FRAME_HEADER_PREFIX_SIZE
        header_end = header_start + header_size
        if header_size <= 0 or len(data) < header_end:
            return None

        try:
            header = json.loads(data[header_start:header_end].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

        payload = data[header_end:]
        frame_id = int(header.get("frame_id", 0))
        frame_format = str(header.get("format", "")).lower()

        try:
            if frame_format in {"jpeg", "jpg"}:
                frame = RealtimePlateService._decode_jpeg_payload(payload)
            elif frame_format == "nv21":
                frame = RealtimePlateService._decode_nv21_payload(payload, header)
            elif frame_format in {"yuv420", "yuv_420_888", "imageproxy"}:
                frame = RealtimePlateService._decode_yuv420_payload(payload, header)
            else:
                return None
        except (KeyError, TypeError, ValueError):
            return None

        if frame is None:
            return None

        rotation = int(header.get("rotation", header.get("rotation_degrees", 0)))
        frame = RealtimePlateService._rotate_frame(frame, rotation)
        return frame_id, frame

    @staticmethod
    def _decode_jpeg_payload(payload: bytes) -> np.ndarray | None:
        image_array = np.frombuffer(payload, dtype=np.uint8)
        return cv2.imdecode(image_array, cv2.IMREAD_COLOR)

    @staticmethod
    def _decode_nv21_payload(payload: bytes, header: dict[str, Any]) -> np.ndarray:
        width = int(header["width"])
        height = int(header["height"])
        expected_size = width * height * 3 // 2
        if len(payload) < expected_size:
            raise ValueError("NV21 payload is smaller than expected")

        yuv = np.frombuffer(payload[:expected_size], dtype=np.uint8)
        yuv = yuv.reshape((height * 3 // 2, width))
        return cv2.cvtColor(yuv, cv2.COLOR_YUV2BGR_NV21)

    @staticmethod
    def _decode_yuv420_payload(payload: bytes, header: dict[str, Any]) -> np.ndarray:
        width = int(header["width"])
        height = int(header["height"])
        planes = header.get("planes")
        if not isinstance(planes, list) or len(planes) != 3:
            raise ValueError("YUV420 payload requires three plane metadata entries")

        chroma_width = (width + 1) // 2
        chroma_height = (height + 1) // 2
        offsets = RealtimePlateService._resolve_plane_offsets(payload, planes)
        y = RealtimePlateService._extract_plane(
            payload=payload,
            offset=offsets[0],
            row_stride=int(planes[0]["row_stride"]),
            pixel_stride=int(planes[0].get("pixel_stride", 1)),
            width=width,
            height=height,
        )
        u = RealtimePlateService._extract_plane(
            payload=payload,
            offset=offsets[1],
            row_stride=int(planes[1]["row_stride"]),
            pixel_stride=int(planes[1].get("pixel_stride", 1)),
            width=chroma_width,
            height=chroma_height,
        )
        v = RealtimePlateService._extract_plane(
            payload=payload,
            offset=offsets[2],
            row_stride=int(planes[2]["row_stride"]),
            pixel_stride=int(planes[2].get("pixel_stride", 1)),
            width=chroma_width,
            height=chroma_height,
        )

        i420 = np.concatenate([y.reshape(-1), u.reshape(-1), v.reshape(-1)])
        i420 = i420.reshape((height * 3 // 2, width))
        return cv2.cvtColor(i420, cv2.COLOR_YUV2BGR_I420)

    @staticmethod
    def _resolve_plane_offsets(
        payload: bytes, planes: list[dict[str, Any]]
    ) -> list[int]:
        offsets: list[int] = []
        current_offset = 0
        for plane in planes:
            if "offset" in plane:
                offset = int(plane["offset"])
            else:
                offset = current_offset

            size = int(plane.get("size", 0))
            if size <= 0:
                size = len(payload) - offset

            if offset < 0 or offset + size > len(payload):
                raise ValueError("YUV plane offset/size is outside payload")

            offsets.append(offset)
            current_offset = offset + size

        return offsets

    @staticmethod
    def _extract_plane(
        payload: bytes,
        offset: int,
        row_stride: int,
        pixel_stride: int,
        width: int,
        height: int,
    ) -> np.ndarray:
        if width <= 0 or height <= 0 or row_stride <= 0 or pixel_stride <= 0:
            raise ValueError("Invalid YUV plane shape or stride")

        plane = np.empty((height, width), dtype=np.uint8)
        buffer = np.frombuffer(payload, dtype=np.uint8)

        for row in range(height):
            row_start = offset + row * row_stride
            row_end = row_start + (width - 1) * pixel_stride + 1
            if row_start < 0 or row_end > len(buffer):
                raise ValueError("YUV plane row is outside payload")
            plane[row, :] = buffer[row_start:row_end:pixel_stride][:width]

        return plane

    @staticmethod
    def _rotate_frame(frame: np.ndarray, rotation: int) -> np.ndarray:
        normalized = rotation % 360
        if normalized == 0:
            return frame
        if normalized == 90:
            return cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        if normalized == 180:
            return cv2.rotate(frame, cv2.ROTATE_180)
        if normalized == 270:
            return cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        return frame


def register_realtime_routes(
    app: FastAPI,
    recognizer: LicensePlateRecognizer,
    settings: Settings,
) -> RealtimePlateService:
    realtime_service = RealtimePlateService(recognizer=recognizer, settings=settings)

    @app.websocket("/ws/plate")
    async def ws_plate_endpoint(websocket: WebSocket) -> None:
        await realtime_service.websocket_endpoint(websocket)

    return realtime_service

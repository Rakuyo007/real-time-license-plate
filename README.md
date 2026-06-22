# real-time-license-plate

> 中文说明： [README.zh-CN.md](README.zh-CN.md)

A real-time Chinese license plate recognition service based on HyperLPR3.
Reads blue / green (new-energy) / yellow plates from a video stream over WebSocket.

## How it works

1. A client streams JPEG (or NV21 / YUV420) video frames over a WebSocket.
2. Each frame is recognized with HyperLPR3. For every frame the server logs
   whether a plate was found, and if so lists all plates **sorted by box area
   (largest first)** via `loguru`.
3. Only the **largest-area plate** of each frame is used for the decision.
4. The server tracks a streak of consecutive frames whose top plate number is
   identical. A frame with no plate — or whose top plate confidence is not above
   `MIN_CONFIDENCE` (default 0.9) — is **ignored** (it neither advances nor
   resets the streak). A frame whose top plate differs **restarts** the streak
   from that frame.
5. Once `MATCH_FRAMES` (default 3) consecutive frames agree, the server sends
   the result and closes the connection:

   ```json
   {"type": "result", "code": "苏CAS083", "confidence": 0.99,
    "plate_type": 1, "plate_type_name": "黄牌单层", "matched_frames": 3,
    "box": {"x1": 365, "y1": 242, "x2": 463, "y2": 283}}
   ```

> Frames are processed latest-first (intermediate frames are dropped to stay
> real-time), so "consecutive" means consecutive *processed* frames.

## Run the server

```bash
pip install -r requirements.txt
python server.py            # listens on 0.0.0.0:9997
# or: uvicorn app.main:app --host 0.0.0.0 --port 9997
```

Configuration is via environment variables / `.env` (see `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `LPR_SERVICE_DETECT_LEVEL` | `low` | HyperLPR3 detect level (`low`/`high`) |
| `LPR_SERVICE_MATCH_FRAMES` | `3` | Consecutive matching frames to confirm |
| `LPR_SERVICE_MIN_CONFIDENCE` | `0.9` | Min confidence (exclusive) for a frame to enter the streak |
| `LPR_SERVICE_REALTIME_WORKERS` | `1` | Recognition worker threads |

- WebSocket endpoint: `ws://<host>:9997/ws/plate`
- Health check: `GET /health`

## Test client

```bash
# camera
python scripts/websocket_stream_client.py --camera 0 --fps 12 --show
# video file
python scripts/websocket_stream_client.py --video asserts/plate.mp4
```

The client streams frames and stops as soon as it receives the `result` message.

## Frame protocol

Compatible with `yolo-general-service` (`YGS1` magic):
- **legacy-jpeg**: `8-byte big-endian frame_id` + JPEG bytes
- **framed-jpeg / nv21 / yuv420**: `YGS1` + `4-byte header length` + JSON header + payload

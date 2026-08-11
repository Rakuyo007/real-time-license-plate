# real-time-license-plate

> 中文说明： [README.zh-CN.md](README.zh-CN.md)

A real-time Chinese license plate recognition service based on HyperLPR3.
Reads blue / green (new-energy) / yellow plates from a video stream over WebSocket.

## How it works

1. A client streams JPEG (or NV21 / YUV420) video frames over a WebSocket.
2. On connect the server immediately sends a `connected` message.
3. Each frame is recognized with HyperLPR3. For every frame the server logs
   whether a plate was found, and if so lists all plates **sorted by box area
   (largest first)** via `loguru`. When `EMIT_FRAME_FEEDBACK` is on (default),
   the server also pushes a per-frame `frame` message.
4. Only the **largest-area plate** of each frame is used for the decision.
5. The server tracks a streak of consecutive frames whose top plate number is
   identical. A frame with no plate — or whose top plate confidence is not above
   `MIN_CONFIDENCE` (default 0.9) — is **ignored** (it neither advances nor
   resets the streak). A frame whose top plate differs **restarts** the streak
   from that frame.
6. Once `MATCH_FRAMES` (default 3) consecutive frames agree, the server sends a
   `result` message. The server **does not** close the connection — disconnect
   is controlled by the client. The result is emitted once per stable streak;
   if the plate changes and a new streak forms, a fresh result is sent.

Message types (all JSON text frames):

```json
{"type": "connected", "match_frames": 3, "min_confidence": 0.9}
{"type": "frame", "frame_id": 1, "plate_detected": true,
 "plates": [{"code": "苏CAS083", "confidence": 0.99, "plate_type": 1,
             "plate_type_name": "黄牌单层", "area": 4018,
             "box": {"x1": 365, "y1": 242, "x2": 463, "y2": 283}}]}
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
| `LPR_SERVICE_EMIT_FRAME_FEEDBACK` | `true` | Push a per-frame `frame` message |
| `LPR_SERVICE_REALTIME_WORKERS` | `1` | Recognition worker threads |

- WebSocket endpoint: `ws://<host>:9997/ws/plate`
- Health check: `GET /health`

> `frame` feedback is sent for **every** processed frame, so at high frame
> rates the outbound traffic can be significant. Set
> `LPR_SERVICE_EMIT_FRAME_FEEDBACK=false` to disable it if the client only
> needs the final `result`.

## Test client

```bash
# camera
python scripts/websocket_stream_client.py --camera 0 --fps 12 --show
# video file
python scripts/websocket_stream_client.py --video asserts/plate.mp4
```

The client streams frames and disconnects once it receives the `result` message.

## Frame protocol

Compatible with `yolo-general-service` (`YGS1` magic):
- **legacy-jpeg**: `8-byte big-endian frame_id` + JPEG bytes
- **framed-jpeg / nv21 / yuv420**: `YGS1` + `4-byte header length` + JSON header + payload

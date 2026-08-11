from __future__ import annotations

import argparse
import asyncio
import json
import signal
import time

import cv2
import websockets

FRAME_MESSAGE_MAGIC = b"YGS1"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Stream camera / video frames to the license-plate WebSocket endpoint."
    )
    parser.add_argument("--host", default="localhost", help="Server host.")
    parser.add_argument("--port", type=int, default=9997, help="Server port.")
    parser.add_argument("--camera", type=int, default=0, help="OpenCV camera index.")
    parser.add_argument("--video", default=None, help="Video file path (overrides --camera).")
    parser.add_argument("--fps", type=float, default=12.0, help="Frames per second to send.")
    parser.add_argument("--jpeg-quality", type=int, default=72, help="JPEG quality, 1-100.")
    parser.add_argument("--width", type=int, default=None, help="Optional capture width.")
    parser.add_argument("--height", type=int, default=None, help="Optional capture height.")
    parser.add_argument("--show", action="store_true", help="Show the local preview window.")
    parser.add_argument(
        "--wire-format",
        choices=["legacy-jpeg", "framed-jpeg"],
        default="legacy-jpeg",
        help="Binary frame protocol to use.",
    )
    return parser.parse_args()


def build_ws_url(args: argparse.Namespace) -> str:
    return f"ws://{args.host}:{args.port}/ws/plate"


async def receive_loop(websocket, stop_event: asyncio.Event) -> None:
    async for message in websocket:
        try:
            payload = json.loads(message)
        except json.JSONDecodeError:
            print(f"[server] {message}")
            continue

        msg_type = payload.get("type")
        if msg_type == "connected":
            print(
                "[connected] "
                f"match_frames={payload.get('match_frames')} "
                f"min_confidence={payload.get('min_confidence')}"
            )
            continue

        if msg_type == "frame":
            plates = payload.get("plates", [])
            if plates:
                top = plates[0]
                print(
                    f"[frame] frame_id={payload.get('frame_id')} "
                    f"plates={len(plates)} "
                    f"top=[{top.get('plate_type_name')}]{top.get('code')} "
                    f"conf={top.get('confidence'):.3f}"
                )
            else:
                print(f"[frame] frame_id={payload.get('frame_id')} no plate")
            continue

        if msg_type == "result":
            print(
                "[result] "
                f"[{payload.get('plate_type_name')}]{payload.get('code')} "
                f"confidence={payload.get('confidence'):.3f} "
                f"matched_frames={payload.get('matched_frames')}"
            )
            # Keep the connection open; the client keeps streaming until it is
            # stopped (Ctrl+C) or the video source ends.
            continue
        print(f"[server] {payload}")


async def send_stream_loop(
    args: argparse.Namespace, websocket, stop_event: asyncio.Event
) -> None:
    source = args.video if args.video is not None else args.camera
    capture = cv2.VideoCapture(source)
    if not capture.isOpened():
        raise RuntimeError(f"Cannot open video source {source!r}")

    if args.width:
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    if args.height:
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)

    is_camera = args.video is None
    frame_id = 0
    fail_count = 0
    # Cameras can drop the first reads while warming up; tolerate transient
    # failures instead of treating them as end-of-stream.
    max_camera_fail = 50
    interval = 1.0 / max(args.fps, 0.1)
    encode_params = [int(cv2.IMWRITE_JPEG_QUALITY), args.jpeg_quality]

    try:
        while not stop_event.is_set():
            start = time.perf_counter()
            ok, frame = capture.read()
            if not ok:
                if is_camera:
                    fail_count += 1
                    if fail_count <= max_camera_fail:
                        await asyncio.sleep(0.1)
                        continue
                    print(
                        "Camera is not delivering frames. Check camera permission "
                        "(System Settings > Privacy > Camera) or the --camera index."
                    )
                else:
                    print("End of video file")
                break
            fail_count = 0

            ok, encoded = cv2.imencode(".jpg", frame, encode_params)
            if not ok:
                print("Failed to encode frame")
                continue

            frame_id += 1
            message = build_frame_message(
                frame_id=frame_id,
                jpeg_bytes=encoded.tobytes(),
                frame=frame,
                wire_format=args.wire_format,
            )
            await websocket.send(message)

            if args.show:
                cv2.imshow("license plate stream client", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break

            elapsed = time.perf_counter() - start
            await asyncio.sleep(max(0.0, interval - elapsed))
    finally:
        capture.release()
        if args.show:
            cv2.destroyAllWindows()


def build_frame_message(
    frame_id: int,
    jpeg_bytes: bytes,
    frame,
    wire_format: str,
) -> bytes:
    if wire_format == "legacy-jpeg":
        return frame_id.to_bytes(8, byteorder="big", signed=False) + jpeg_bytes

    header = {
        "frame_id": frame_id,
        "format": "jpeg",
        "width": int(frame.shape[1]),
        "height": int(frame.shape[0]),
    }
    header_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    return (
        FRAME_MESSAGE_MAGIC
        + len(header_bytes).to_bytes(4, byteorder="big", signed=False)
        + header_bytes
        + jpeg_bytes
    )


async def main() -> None:
    args = parse_args()
    url = build_ws_url(args)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    print(f"Connecting to {url}")
    async with websockets.connect(url, max_size=None) as websocket:
        receiver = asyncio.create_task(receive_loop(websocket, stop_event))
        sender = asyncio.create_task(send_stream_loop(args, websocket, stop_event))
        stopper = asyncio.create_task(stop_event.wait())

        done, pending = await asyncio.wait(
            {receiver, sender, stopper},
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()
        for task in pending:
            try:
                await task
            except asyncio.CancelledError:
                pass

        for task in done:
            task.result()


if __name__ == "__main__":
    asyncio.run(main())


# python scripts/websocket_stream_client.py --camera 0 --fps 15 --show --host 118.196.126.166

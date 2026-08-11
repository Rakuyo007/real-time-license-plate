# real-time-license-plate（中文说明）

> English version: [README.md](README.md)

基于 HyperLPR3 的实时中文车牌识别服务，通过 WebSocket 接入视频流，可识别蓝牌 / 绿牌（新能源）/ 黄牌。

## 工作流程

1. 客户端通过 WebSocket 推送 JPEG（或 NV21 / YUV420）视频帧。
2. 连接建立后，服务端立即下发一条 `connected` 消息。
3. 每帧用 HyperLPR3 识别。每一帧都会用 `loguru` 打印**是否识别到车牌**；若识别到，则把所有车牌**按检测框面积从大到小排序**后打印出来。当 `EMIT_FRAME_FEEDBACK` 开启（默认）时，还会逐帧下发一条 `frame` 消息。
4. 每帧只取**面积最大的那块车牌**参与判定。
5. 服务端维护一个连续帧的计数：当连续若干帧的最大车牌号一致时确认结果。
   - 某帧**没有识别到车牌**，或最大车牌的 conf **未超过** `MIN_CONFIDENCE`（默认 0.9） → **忽略该帧**（既不增加计数也不重置）。
   - 某帧最大车牌号与上一帧**不同** → 从该帧**重新开始计数**。
6. 当连续 `MATCH_FRAMES`（默认 3）帧一致后，服务端下发一条 `result` 消息。服务端**不会主动断开连接**，断开由客户端控制。每段稳定的连续匹配只下发一次结果；若车牌变化并形成新的连续匹配，会再次下发结果。

消息类型（均为 JSON 文本帧）：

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

> 帧采用「只处理最新帧、丢弃中间帧」的策略以保持实时，因此「连续」指的是连续**被处理**的帧，而非客户端发送的每一帧。

## 启动服务

```bash
pip install -r requirements.txt
python server.py            # 监听 0.0.0.0:9997
# 或: uvicorn app.main:app --host 0.0.0.0 --port 9997
```

通过环境变量 / `.env` 配置（参见 `.env.example`）：

| 变量 | 默认值 | 含义 |
|---|---|---|
| `LPR_SERVICE_DETECT_LEVEL` | `low` | HyperLPR3 检测等级（`low` 快 / `high` 更精细） |
| `LPR_SERVICE_MATCH_FRAMES` | `3` | 连续多少帧一致才确认结果 |
| `LPR_SERVICE_MIN_CONFIDENCE` | `0.9` | 帧进入连续计数的最低置信度（需严格大于） |
| `LPR_SERVICE_EMIT_FRAME_FEEDBACK` | `true` | 是否逐帧下发 `frame` 消息 |
| `LPR_SERVICE_REALTIME_WORKERS` | `1` | 识别推理线程数（HyperLPR3 非线程安全，建议保持 1） |

- WebSocket 接口：`ws://<host>:9997/ws/plate`
- 健康检查：`GET /health`

> `frame` 消息会对**每一帧**下发，高帧率下回传流量较大。若客户端只需要最终的
> `result`，可设置 `LPR_SERVICE_EMIT_FRAME_FEEDBACK=false` 关闭逐帧回传。

## 测试客户端

```bash
# 摄像头
python scripts/websocket_stream_client.py --camera 0 --fps 12 --show
# 视频文件
python scripts/websocket_stream_client.py --video asserts/plate.mp4
```

客户端会持续推帧，收到 `result` 消息后主动断开。

> macOS 用摄像头若提示 `Camera is not delivering frames`，请检查摄像头权限（系统设置 → 隐私与安全性 → 摄像头），或更换 `--camera` 序号。

## 帧协议

与 `yolo-general-service` 兼容（`YGS1` 魔数）：
- **legacy-jpeg**：`8 字节大端 frame_id` + JPEG 字节
- **framed-jpeg / nv21 / yuv420**：`YGS1` + `4 字节头长度` + JSON 头 + 数据

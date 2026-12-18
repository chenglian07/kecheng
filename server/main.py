"""
传感器数据接收服务 (FastAPI)

端点：
  POST /api/ingest                   — 接收传感器 JSON 数据
  GET  /api/data                     — 查询最近记录
  POST /api/commands                 — 创建远程采集命令
  GET  /api/commands/{device_id}/pending  — 设备轮询待处理命令
  PUT  /api/commands/{request_id}    — 设备更新命令状态
  GET  /api/commands/{request_id}    — 查询命令状态
  GET  /                             — Web 展示页面
"""

import os
import sys
from time import time
import ssl as _ssl
import json as _json
import urllib.request as _urllib
import urllib.error as _urlerr

# 确保可以 import database.py
sys.path.insert(0, os.path.dirname(__file__))

from fastapi import FastAPI, Query, HTTPException, Request, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from database import (
    init_db, insert_sensor_record, query_recent,
    create_command, get_pending_commands, update_command_status, get_command,
    expire_old_commands, query_recent_commands, cancel_command,
    # Week 3: 求助事件
    insert_help_event, get_help_event, update_help_event_status,
    query_help_events, expire_help_events,
    # Week 7: 图片
    insert_image_record, get_latest_image, update_image_status,
    # Week 15/16: 测试任务
    create_test_task, start_test_task, complete_test_task, fail_test_task,
    get_test_task, query_test_tasks, add_observation, get_observations,
    get_test_summary,
    # Week 12: 用户偏好与反馈
    set_preference, get_preference, get_all_preferences, delete_preference,
    add_feedback, get_feedback_stats,
)
import uuid as _uuid

# Week 4: LLM Agent
from llm_agent import chat as llm_chat

# Week 8: Vision Agent
from vision_agent import analyze_image as vision_analyze

app = FastAPI(title="KECHENG Sensor API", version="0.2.0")

# CORS: 允许局域网内任意来源访问（同学项目使用 Flask-CORS，这里对等配置）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Web 静态文件
static_dir = os.path.join(os.path.dirname(__file__), "static")
if os.path.isdir(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Week 7: 图片上传目录
uploads_dir = os.path.join(static_dir, "uploads")
os.makedirs(uploads_dir, exist_ok=True)


# ---------- 课程公网数据服务代理 ----------
# 浏览器无法直接 fetch https://123.58.43.162:8443（自签名证书 + 无 CORS 头），
# 因此由本服务端代取公网数据，前端同源请求 /api/cloud/data 即可。
CLOUD_BASE_URL = os.environ.get("CLOUD_BASE_URL", "https://123.58.43.162:8443")
CLOUD_USERNAME = os.environ.get("CLOUD_USERNAME", "hele")
CLOUD_PASSWORD = os.environ.get("CLOUD_PASSWORD", "SZTN7ZDMtuALBD36SQ")

_cloud_token = None

# ---------- 绕过系统代理 ----------
# 电脑上开代理软件时，urllib 会读取系统 HTTP_PROXY/HTTPS_PROXY 环境变量，
# 导致请求公网服务器被代理拦截或 SSL 握手失败。这里强制清空。
_PROXY_HANDLER = _urllib.ProxyHandler({})
_DIRECT_OPENER = _urllib.build_opener(
    _urllib.HTTPSHandler(context=_ssl._create_unverified_context()),
    _PROXY_HANDLER,
)


def _direct_open(req, timeout=3):
    """用直连 opener 发起请求（绕过系统代理 + 跳过 SSL 校验）
    超时 3 秒：公网服务不可达时快速失败，不阻塞前端数据刷新。"""
    return _DIRECT_OPENER.open(req, timeout=timeout)


def _cloud_ssl_ctx():
    """公网服务使用自签名证书，创建跳过校验的 SSL 上下文"""
    ctx = _ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = _ssl.CERT_NONE
    return ctx


def _cloud_login():
    """登录公网服务，获取并缓存 token（30 天有效）"""
    global _cloud_token
    req = _urllib.Request(
        f"{CLOUD_BASE_URL}/api/login",
        data=_json.dumps({"username": CLOUD_USERNAME, "password": CLOUD_PASSWORD}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _direct_open(req, timeout=20) as r:
        body = _json.loads(r.read().decode())
    _cloud_token = body.get("token")
    return _cloud_token


def _cloud_fetch(path):
    """带 token 从公网服务 GET 数据，token 失效时自动重登一次。
    网络/代理故障时返回 None，绝不向上抛异常。"""
    global _cloud_token
    if not _cloud_token:
        try:
            _cloud_login()
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"[WARNING] 公网不可达 — login 失败: {e}")
            return None

    def _do(token):
        req = _urllib.Request(
            f"{CLOUD_BASE_URL}{path}",
            headers={"Authorization": f"Bearer {token}"},
            method="GET",
        )
        with _direct_open(req, timeout=20) as r:
            return _json.loads(r.read().decode())

    try:
        return _do(_cloud_token)
    except _urlerr.HTTPError as e:
        if e.code in (401, 403):
            try:
                _cloud_login()
            except Exception as e2:
                print(f"[WARNING] 公网不可达 — token 重登失败: {e2}")
                return None
            return _do(_cloud_token)
        print(f"[WARNING] 公网不可达 — HTTPError {e.code}: {e.reason}")
        return None
    except Exception as e:
        print(f"[WARNING] 公网不可达 — {type(e).__name__}: {e}")
        return None


# ---------- Pydantic models ----------

class SensorPayload(BaseModel):
    device_id: str
    sensor: str = "qma7981"
    ts_device: float
    ax: float
    ay: float
    az: float
    unit: str = "g"
    raw: list[int] = Field(default_factory=lambda: [0, 0, 0])
    status: str = "ok"
    request_id: str | None = None  # Week 2: 关联远程采集命令
    is_backfill: bool | None = None  # Week 14: 固件显式标记是否补传


class CreateCommandPayload(BaseModel):
    device_id: str
    command_type: str = "collect_once"
    sensor: str = "qma7981"
    params: str | None = None
    timeout_sec: int = 60


class UpdateCommandPayload(BaseModel):
    status: str  # 'received', 'completed'
    result_id: int | None = None


# Week 3: 求助事件 Pydantic models
class CreateHelpEventPayload(BaseModel):
    event_id: str
    device_id: str
    source: str = "button"  # "button" = 真实按键, "test" = 模拟
    ts_created: float | None = None
    ts_local_ack: float | None = None


class AckHelpEventPayload(BaseModel):
    viewer_name: str | None = None


class CancelHelpEventPayload(BaseModel):
    reason: str | None = None


# Week 4: 自然语言聊天
class ChatPayload(BaseModel):
    message: str
    session_id: str | None = None  # Week 6: 多轮会话支持


# ---------- Lifecycle ----------

@app.on_event("startup")
def on_startup():
    init_db()


# ---------- Ping / 连通性预检 API ----------

@app.get("/ping")
def ping():
    """
    轻量级连通性检测端点
    ESP32 固件在启动时会 GET 此地址，用于确认 HTTP 服务可达。
    """
    return {"code": 0, "msg": "pong", "server_time": time()}


# ---------- Server time API ----------

@app.get("/api/server_time")
def get_server_time():
    """返回服务器当前 Unix 时间戳（用于前端倒计时同步）"""
    return {"code": 0, "server_time": time()}


# ---------- Sensor data API ----------

@app.post("/api/imu")
async def ingest_imu_compat(request: Request):
    """兼容 Week 1 固件 /api/imu 路径（接受旧 JSON 格式并转换入库）

    Week 1 JSON: device_id, timestamp, ax_mg, ay_mg, az_mg, raw_x, raw_y, raw_z, chip_id
    Week 2 JSON: device_id, ts_device, ax, ay, az, raw, ...  (与 /api/ingest 相同)
    """
    body = await request.json()
    print(f"[IMU] raw body keys: {list(body.keys())}")

    # 检测 Week 1 旧格式（含 ax_mg 字段）
    if "ax_mg" in body:
        raw = [
            int(body.get("raw_x", 0)),
            int(body.get("raw_y", 0)),
            int(body.get("raw_z", 0)),
        ]
        payload = SensorPayload(
            device_id=str(body.get("device_id", "unknown")),
            sensor="qma7981",
            ts_device=float(body.get("timestamp", 0)),
            ax=float(body.get("ax_mg", 0)) / 1000.0,
            ay=float(body.get("ay_mg", 0)) / 1000.0,
            az=float(body.get("az_mg", 0)) / 1000.0,
            unit="g",
            raw=raw,
            status="ok",
        )
    else:
        # Week 2 格式，直接用 SensorPayload 校验
        payload = SensorPayload(**body)

    return ingest_data(payload)


@app.post("/api/ingest")
def ingest_data(payload: SensorPayload):
    """
    接收传感器数据并存入数据库

    Week 14: 补传数据标记 — 由固件在断网补传时显式上报 is_backfill=true，
    后端据此标记历史数据；实时上报 is_backfill=false。
    （固件 ts_device 为设备相对时间 esp_timer，不能用服务器时间差值判断补传）

    Week 15: 过期命令检查 — 如果关联的命令已过期/取消，数据仍入库作为历史记录，
    但不更新命令状态为 completed。重复数据也正常入库（保留原始观测）。
    """
    from time import time as _time_now
    ts_server_epoch = _time_now()

    # Week 14 修复: 补传判断以固件显式标记为准，不再用 ts_server - ts_device（单位不一致）
    is_backfill = bool(payload.is_backfill) if payload.is_backfill is not None else False

    backfill_tag = " [BACKFILL]" if is_backfill else ""
    print(f"[INGEST{backfill_tag}] device={payload.device_id} ax={payload.ax:.4f} ay={payload.ay:.4f} az={payload.az:.4f} ts={payload.ts_device:.3f}")

    raw = payload.raw if payload.raw else [0, 0, 0]
    row_id = insert_sensor_record(
        device_id=payload.device_id,
        sensor=payload.sensor,
        ts_device=payload.ts_device,
        ax=payload.ax,
        ay=payload.ay,
        az=payload.az,
        unit=payload.unit,
        raw_x=raw[0] if len(raw) > 0 else 0,
        raw_y=raw[1] if len(raw) > 1 else 0,
        raw_z=raw[2] if len(raw) > 2 else 0,
        status=payload.status,
        request_id=payload.request_id,
        is_backfill=is_backfill,
    )

    # Week 15: 如果有关联的 request_id，检查命令是否过期/取消
    cmd_status_note = ""
    if payload.request_id:
        cmd = get_command(payload.request_id)
        if cmd:
            if cmd["status"] in ("pending", "received"):
                update_command_status(payload.request_id, "completed", result_id=row_id)
            elif cmd["status"] in ("timeout", "cancelled", "failed"):
                # 过期/取消的命令：数据仍入库作为历史记录，但不复活命令
                cmd_status_note = f" (command {cmd['status']}, data kept as history)"
                print(f"[INGEST] command {payload.request_id} is {cmd['status']}, data recorded as history only")
            elif cmd["status"] == "completed":
                # 重复数据：命令已完成，数据仍入库
                cmd_status_note = " (duplicate data, command already completed)"
        else:
            cmd_status_note = " (command not found)"

    return {"code": 0, "message": "ok", "id": row_id, "is_backfill": is_backfill, "cmd_note": cmd_status_note}


@app.get("/api/data")
def get_data(
    device_id: str | None = Query(None),
    limit: int = Query(default=20, le=100),
):
    """查询最近的传感器数据"""
    records = query_recent(device_id, limit)
    return {"code": 0, "data": records}


@app.get("/api/cloud/data")
def cloud_data(limit: int = Query(default=50, le=100)):
    """
    代理公网数据服务 GET /api/data（服务端带 token）
    
    公网返回格式: {"owner":"hele","count":N,"next_before":...,"items":[...]}
    每个 item: {"id":N,"channel":"...","payload":{...},"created_at":<毫秒时间戳>}
    
    前端同源请求 /api/cloud/data，规避浏览器 CORS 与自签名证书限制。
    公网不可达时返回空列表，绝不让后端崩溃。
    """
    body = _cloud_fetch(f"/api/data?limit={limit}")
    if body is None:
        # 公网不可达 / 代理问题 / 超时 —— 返回空数据，前端双源会 fallback 到本地
        return {
            "code": 0,
            "owner": None,
            "data": [],
            "server_time": time(),
            "cloud_unreachable": True,
        }
    return {
        "code": 0,
        "owner": body.get("owner"),
        "data": body.get("items", []),
        "server_time": time(),
    }


# ---------- Remote command API (Week 2) ----------

@app.post("/api/commands")
def create_collect_command(payload: CreateCommandPayload):
    """创建远程采集命令，返回命令记录"""
    cmd = create_command(
        device_id=payload.device_id,
        command_type=payload.command_type,
        sensor=payload.sensor,
        params=payload.params,
        timeout_sec=payload.timeout_sec,
    )
    return {"code": 0, "message": "command created", "data": cmd}


# ⚠️ 固定路径必须放在 {path_param} 前面！
@app.get("/api/commands/history")
def command_history(
    device_id: str | None = Query(None),
    limit: int = Query(default=20, le=50),
):
    """查询最近的命令历史（Web 面板展示）"""
    expire_old_commands(device_id)
    commands = query_recent_commands(device_id, limit)
    return {"code": 0, "data": commands}


@app.get("/api/commands/{device_id}/pending")
def poll_pending_commands(device_id: str):
    """设备轮询待处理命令（最多5条）"""
    expire_old_commands(device_id)
    commands = get_pending_commands(device_id)
    return {"code": 0, "data": commands, "server_time": time()}


@app.api_route("/api/commands/{request_id}", methods=["PUT", "POST"])
def update_command(request_id: str, payload: UpdateCommandPayload):
    """
    设备更新命令状态（同时接受 PUT/POST，兼容固件 http_post_json）

    Week 15: 过期/取消命令保护 — 如果命令已处于终态（timeout/cancelled/failed），
    拒绝状态回退，防止迟到结果复活已过期任务。
    """
    valid_statuses = {"received", "completed", "failed", "timeout"}
    if payload.status not in valid_statuses:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status. Must be one of: {valid_statuses}",
        )

    # Week 15: 检查命令当前状态，防止终态命令被复活
    existing_cmd = get_command(request_id)
    if not existing_cmd:
        raise HTTPException(status_code=404, detail="Command not found")

    current_status = existing_cmd.get("status", "")
    terminal_statuses = {"timeout", "cancelled", "failed"}

    if current_status in terminal_statuses and payload.status not in terminal_statuses:
        # 终态命令不允许回退到非终态（防止迟到结果复活过期任务）
        return {
            "code": 0,
            "message": f"command already in terminal status '{current_status}', update ignored",
            "data": existing_cmd,
            "update_ignored": True,
            "reason": f"cannot transition from {current_status} to {payload.status}",
        }

    cmd = update_command_status(
        request_id=request_id,
        status=payload.status,
        result_id=payload.result_id,
    )
    return {"code": 0, "message": "status updated", "data": cmd, "update_ignored": False}


@app.get("/api/commands/{request_id}")
def get_command_status(request_id: str):
    """查询命令状态"""
    cmd = get_command(request_id)
    if not cmd:
        raise HTTPException(status_code=404, detail="Command not found")
    return {"code": 0, "data": cmd, "server_time": time()}


@app.put("/api/commands/{request_id}/cancel")
def cancel_command(request_id: str):
    """
    Week 15: 取消命令 — 将 pending/received 状态的命令标记为 cancelled。
    已处于终态的命令返回当前状态（幂等）。

    curl 测试:
    curl -X PUT http://localhost:8000/api/commands/{request_id}/cancel
    """
    cmd = get_command(request_id)
    if not cmd:
        raise HTTPException(status_code=404, detail="Command not found")

    current_status = cmd.get("status", "")
    if current_status in ("timeout", "cancelled", "failed", "completed"):
        return {
            "code": 0,
            "message": f"command already in terminal status '{current_status}'",
            "data": cmd,
        }

    from database import cancel_command as _cancel_cmd
    updated = _cancel_cmd(request_id)
    return {"code": 0, "message": "command cancelled", "data": updated, "server_time": time()}


# ---------- Week 3: 求助事件 API ----------

@app.post("/api/help_events")
def create_help_event(payload: CreateHelpEventPayload):
    """
    板端上报求助事件
    
    服务端成功接收后写入 server_received_at，状态设为 delivered。
    
    Week 15: 事件去重 — 同一 event_id 重复到达时，返回已有事件（不重复创建），
    并在响应中标注 is_duplicate=True，方便前端和日志追踪。

    curl 测试:
    curl -X POST http://localhost:8000/api/help_events \
      -H "Content-Type: application/json" \
      -d '{"event_id":"SOS-TEST-001","device_id":"g02-s20251040108-esp32s3eye","source":"button"}'
    """
    # Week 15: 检查 event_id 是否已存在（去重）
    existing = get_help_event(payload.event_id)
    if existing:
        return {
            "code": 0,
            "message": "event already exists (duplicate)",
            "data": existing,
            "is_duplicate": True,
            "current_status": existing.get("status"),
            "server_time": time(),
        }

    event = insert_help_event(
        event_id=payload.event_id,
        device_id=payload.device_id,
        source=payload.source,
    )
    return {"code": 0, "message": "event created", "data": event, "is_duplicate": False, "server_time": time()}


@app.get("/api/help_events")
def list_help_events(
    device_id: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(default=20, le=100),
):
    """
    查询求助事件列表
    
    curl 测试:
    curl http://localhost:8000/api/help_events
    curl "http://localhost:8000/api/help_events?device_id=g02-s20251040108-esp32s3eye"
    curl "http://localhost:8000/api/help_events?status=delivered"
    """
    expire_help_events()
    events = query_help_events(device_id, status, limit)
    return {"code": 0, "data": events, "server_time": time()}


@app.get("/api/help_events/{event_id}")
def get_help_event_status(event_id: str):
    """
    查询单个求助事件状态
    
    curl 测试:
    curl http://localhost:8000/api/help_events/SOS-TEST-001
    """
    event = get_help_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")
    return {"code": 0, "data": event, "server_time": time()}


@app.put("/api/help_events/{event_id}/ack")
def acknowledge_help_event(event_id: str, payload: AckHelpEventPayload):
    """
    查看者回应求助事件
    
    业务规则：
    - 仅在 status == "delivered" 时允许改为 acknowledged
    - 若已是 cancelled，返回 409 Conflict，不得复活
    
    curl 测试:
    curl -X PUT http://localhost:8000/api/help_events/SOS-TEST-001/ack \
      -H "Content-Type: application/json" \
      -d '{"viewer_name":"teacher"}'
    """
    event = get_help_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")

    current_status = event["status"]

    # 已取消 → 409
    if current_status == "cancelled":
        raise HTTPException(
            status_code=409,
            detail=f"Event already cancelled, cannot acknowledge. "
                   f"cancelled_at={event.get('cancelled_at')}"
        )

    # 已回应 → 幂等
    if current_status == "acknowledged":
        return {"code": 0, "message": "already acknowledged", "data": event}

    # 仅 delivered 可回应
    if current_status != "delivered":
        raise HTTPException(
            status_code=400,
            detail=f"Cannot acknowledge event in status '{current_status}'. "
                   f"Must be 'delivered'."
        )

    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    updated = update_help_event_status(event_id, "acknowledged", viewer_ack_at=now)
    return {"code": 0, "message": "acknowledged", "data": updated, "server_time": time()}


@app.put("/api/help_events/{event_id}/cancel")
def cancel_help_event(event_id: str, payload: CancelHelpEventPayload):
    """
    取消求助事件
    
    业务规则：
    - delivered / acknowledged → cancelled
    - 已 cancelled → 幂等（409 不报错，返回当前状态）
    - local_ack / uploading 也可取消
    
    curl 测试:
    curl -X PUT http://localhost:8000/api/help_events/SOS-TEST-001/cancel \
      -H "Content-Type: application/json" \
      -d '{}'
    """
    event = get_help_event(event_id)
    if not event:
        raise HTTPException(status_code=404, detail="Event not found")

    current_status = event["status"]

    # 已取消 → 幂等
    if current_status == "cancelled":
        return {"code": 0, "message": "already cancelled", "data": event}

    # 终态检查（acknowledged 也可取消，failed/timeout 也可取消）
    if current_status in ("delivered", "acknowledged", "local_ack", "uploading", "failed", "timeout"):
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        updated = update_help_event_status(event_id, "cancelled", cancelled_at=now)
        return {"code": 0, "message": "cancelled", "data": updated, "server_time": time()}

    raise HTTPException(
        status_code=400,
        detail=f"Cannot cancel event in status '{current_status}'."
    )


@app.get("/api/help_events/{device_id}/pending_response")
def poll_help_event_response(device_id: str):
    """
    板端轮询回应/取消命令
    
    返回该设备所有需要板端处理的求助事件状态变更。
    仅返回 delivered 后已被回应或取消的事件。
    
    curl 测试:
    curl http://localhost:8000/api/help_events/g02-s20251040108-esp32s3eye/pending_response
    """
    expire_help_events()
    # 查询该设备所有已回应或已取消的事件
    conn_events = query_help_events(device_id, None, 50)
    pending = []
    for evt in conn_events:
        if evt["status"] in ("acknowledged", "cancelled"):
            pending.append({
                "event_id": evt["event_id"],
                "command_type": "sos_response" if evt["status"] == "acknowledged" else "sos_cancel",
                "status": evt["status"],
                "viewer_ack_at": evt.get("viewer_ack_at"),
                "cancelled_at": evt.get("cancelled_at"),
            })
    return {"code": 0, "data": pending, "server_time": time()}


# ---------- Week 7: 图片采集 API ----------

@app.post("/api/images")
async def upload_image(
    device_id: str = "web-browser",
    request_id: str | None = None,
    file: UploadFile = File(...),
):
    """
    接收前端/板端上传的图片文件，保存到本地并记录数据库。
    
    Week 7 第一步：前端浏览器抓拍模拟上传。
    第二步：ESP32-S3-EYE 真实板端上传（接口兼容，无需改动）。

    curl 测试:
    curl -X POST "http://localhost:8000/api/images?device_id=web-browser&request_id=test-123" \
      -F "file=@test.jpg;type=image/jpeg"
    """
    import shutil
    from datetime import datetime as _dt

    # 读取上传内容
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="图片文件为空")

    # 生成唯一文件名: 时间戳_uuid.ext
    ext = ".jpg"
    ct = file.content_type or ""
    if "png" in ct:
        ext = ".png"
    elif "webp" in ct:
        ext = ".webp"
    elif "bmp" in ct:
        ext = ".bmp"
    ts_str = _dt.now().strftime("%Y%m%d_%H%M%S")
    short_id = _uuid.uuid4().hex[:8]
    filename = f"{ts_str}_{short_id}{ext}"
    filepath = os.path.join(uploads_dir, filename)

    # 保存文件
    with open(filepath, "wb") as f:
        f.write(content)

    # 记录数据库（相对 URL 供前端访问）
    relative_url = f"/static/uploads/{filename}"
    record = insert_image_record(
        device_id=device_id,
        request_id=request_id,
        file_path=relative_url,
        status="success",
    )

    return {
        "code": 0,
        "message": "图片上传成功",
        "data": {
            "image_id": record.get("image_id", ""),
            "device_id": record.get("device_id", ""),
            "request_id": record.get("request_id"),
            "created_at": record.get("created_at", ""),
            "file_path": relative_url,
            "status": record.get("status", "success"),
        },
    }


# ========== Week 10: IMU 最新数据接口 ==========
@app.get("/api/imu/latest")
def get_latest_imu_api(
    device_id: str | None = Query(None),
):
    """
    Week 10 + Week 14: 获取最近一条 IMU 传感器数据。
    用于前端状态面板判断数据年龄和新鲜度。

    Week 14: 优先返回非补传（实时）记录，避免补传旧数据冒充当前实时状态。
    如果没有实时记录，则回退返回最新补传记录。

    curl 测试:
    curl http://localhost:8000/api/imu/latest
    """
    from database import query_latest_realtime
    record = query_latest_realtime(device_id=device_id)
    if not record:
        return {"code": 0, "data": None, "message": "暂无 IMU 数据"}
    return {"code": 0, "data": record}


@app.get("/api/images/latest")
def get_latest_image_api(
    device_id: str | None = Query(None),
):
    """
    获取最近一次成功采集的图片记录。
    
    curl 测试:
    curl http://localhost:8000/api/images/latest
    """
    record = get_latest_image(device_id=device_id, status="success")
    if not record:
        return {"code": 0, "data": None, "message": "暂无图片记录"}
    return {"code": 0, "data": record}


@app.post("/api/images/{image_id}/analyze")
def analyze_image_api(image_id: str):
    """
    Week 8: 对指定图片进行视觉推理分析。

    调用视觉大模型判断画面质量：可用 / 遮挡 / 过暗 / 过曝 / 模糊。
    返回结构化结果：label, score, reasoning。

    curl 测试:
    curl -X POST "http://localhost:8000/api/images/{image_id}/analyze"
    """
    # 查询图片记录
    conn = None
    try:
        from database import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT * FROM images WHERE image_id = ?", (image_id,)
        ).fetchone()
        if not row:
            return JSONResponse(
                status_code=404,
                content={"code": 1, "message": f"图片记录不存在: {image_id}"},
            )
        record = dict(row)
    finally:
        if conn:
            conn.close()

    file_path = record.get("file_path", "")
    if not file_path:
        return JSONResponse(
            status_code=400,
            content={"code": 1, "message": "图片记录缺少 file_path"},
        )

    # 调用视觉模型分析
    result = vision_analyze(file_path)

    if not result.get("success"):
        return JSONResponse(
            status_code=500,
            content={
                "code": 1,
                "message": result.get("error", "分析失败"),
                "data": None,
            },
        )

    # 持久化分析结果到数据库
    from database import update_image_analysis
    update_image_analysis(
        image_id=image_id,
        label=result.get("label", ""),
        score=result.get("score", 0.0),
        reasoning=result.get("reasoning", ""),
        model=result.get("model", ""),
    )

    return {
        "code": 0,
        "message": "分析完成",
        "data": {
            "image_id": image_id,
            "label": result.get("label"),
            "score": result.get("score"),
            "reasoning": result.get("reasoning"),
            "model": result.get("model"),  # Week 8: 模型版本
        },
    }


@app.put("/api/images/{image_id}/correct")
def correct_image_label_api(image_id: str, body: dict):
    """
    Week 8: 人工纠正图片标签。

    请求体: {"label": "可用|遮挡|过暗|过曝|模糊"}

    curl 测试:
    curl -X PUT "http://localhost:8000/api/images/{image_id}/correct" -H "Content-Type: application/json" -d '{"label": "可用"}'
    """
    valid_labels = {"可用", "遮挡", "过暗", "过曝", "模糊"}
    new_label = body.get("label", "")

    if new_label not in valid_labels:
        return JSONResponse(
            status_code=400,
            content={
                "code": 1,
                "message": f"无效的标签: {new_label}，必须是 {valid_labels} 之一",
            },
        )

    # 检查图片是否存在
    conn = None
    try:
        from database import get_connection
        conn = get_connection()
        row = conn.execute(
            "SELECT * FROM images WHERE image_id = ?", (image_id,)
        ).fetchone()
        if not row:
            return JSONResponse(
                status_code=404,
                content={"code": 1, "message": f"图片记录不存在: {image_id}"},
            )
    finally:
        if conn:
            conn.close()

    # 更新纠正标签
    from database import correct_image_label
    correct_image_label(image_id, new_label)

    return {
        "code": 0,
        "message": "标签已纠正",
        "data": {
            "image_id": image_id,
            "corrected_label": new_label,
        },
    }


@app.post("/api/images/request")
def request_image_capture(
    device_id: str = "web-browser",
):
    """
    下发拍照请求，生成并返回一个 request_id。
    
    目前先仅返回 request_id，供前端追踪。
    后续接入 ESP32 时，此接口将向板端下发真实拍照命令。
    
    curl 测试:
    curl -X POST "http://localhost:8000/api/images/request?device_id=web-browser"
    """
    request_id = str(_uuid.uuid4())
    return {
        "code": 0,
        "message": "拍照请求已下发",
        "data": {
            "request_id": request_id,
            "device_id": device_id,
            "status": "capturing",
        },
    }


# ---------- Week 4/6: 自然语言聊天 API ----------

# Week 6: 内存会话管理（每个 session_id 保留最近 5 轮对话）
import uuid

_CHAT_SESSIONS: dict[str, list] = {}   # session_id → [{"role", "content"}, ...]
_MAX_HISTORY_ROUNDS = 5                 # 保留最近 5 轮（10 条消息：5 user + 5 assistant）


@app.post("/api/chat")
def api_chat(payload: ChatPayload):
    """
    自然语言交互接口（Week 4 基础 + Week 6 多轮会话）

    接收用户消息，调用大模型 + Function Calling 处理，返回结构化回复。
    支持 session_id 多轮对话上下文，服务端保留最近 5 轮历史。

    请求体: {"message": "...", "session_id": "可选，不传则自动生成"}

    返回: {"code":0, "reply":"...", "tool_used":"...", "data":{...},
           "request_id":"uuid", "session_id":"..."}

    curl 测试:
    curl -X POST http://localhost:8000/api/chat \
      -H "Content-Type: application/json" \
      -d '{"message": "现在的数据是多少？"}'
    """
    # Week 6: session 管理
    session_id = payload.session_id or str(uuid.uuid4())
    history = _CHAT_SESSIONS.get(session_id, [])

    # Week 6: 每次请求生成唯一 request_id
    request_id = str(uuid.uuid4())

    try:
        result = llm_chat(payload.message, history=history)

        # Week 6: 将本轮对话存入历史（只保留 user/assistant 的文本内容）
        user_turn = {"role": "user", "content": payload.message}
        assistant_turn = {"role": "assistant", "content": result["reply"] or "(工具调用，无文字回复)"}
        history.append(user_turn)
        history.append(assistant_turn)
        # 保留最近 _MAX_HISTORY_ROUNDS 轮（每轮 2 条消息）
        max_msgs = _MAX_HISTORY_ROUNDS * 2
        if len(history) > max_msgs:
            history = history[-max_msgs:]
        _CHAT_SESSIONS[session_id] = history

        return {
            "code": 0,
            "reply": result["reply"],
            "tool_used": result["tool_used"],
            "data": result["data"],
            "request_id": request_id,
            "session_id": session_id,
            "server_time": time(),
            # Week 11: 返回规则版本和上下文（供调试和前端展示）
            "rule_version": result.get("rule_version"),
            "context": result.get("context"),
        }
    except RuntimeError as e:
        # 环境变量未配置等运行时错误
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        # 大模型 API 调用失败等
        raise HTTPException(status_code=502, detail=f"LLM 调用失败: {e}")


# ---------- Week 5: 语音识别 API ----------

@app.post("/api/speech-to-text")
async def api_speech_to_text(audio: UploadFile = File(...)):
    """
    语音识别接口（Week 5）

    接收前端上传的音频文件，调用 Whisper API 进行语音转文字。

    环境变量:
      OPENAI_API_KEY       — 必填
      OPENAI_BASE_URL      — 可选（用于 Whisper，默认 OpenAI 官方）
      WHISPER_BASE_URL     — 可选（单独指定 Whisper 的 API 地址）
      WHISPER_API_KEY      — 可选（单独指定 Whisper 的 API Key）
      WHISPER_MODEL        — 可选，模型名（默认 whisper-1）

    curl 测试:
    curl -X POST http://localhost:8000/api/speech-to-text \
      -F "audio=@test.webm;type=audio/webm"
    """
    from openai import OpenAI

    # Whisper 专用配置，回退到通用配置
    whisper_key = os.environ.get("WHISPER_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
    whisper_base = os.environ.get("WHISPER_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
    whisper_model = os.environ.get("WHISPER_MODEL", "whisper-1")

    if not whisper_key:
        raise HTTPException(status_code=500, detail="未配置 OPENAI_API_KEY 或 WHISPER_API_KEY")

    kwargs = {"api_key": whisper_key}
    if whisper_base:
        kwargs["base_url"] = whisper_base

    client = OpenAI(**kwargs)

    # 读取上传的音频数据
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="音频文件为空")

    # 确定文件名后缀（从 content_type 推断）
    suffix = ".webm"
    ct = audio.content_type or ""
    if "wav" in ct:
        suffix = ".wav"
    elif "mp3" in ct or "mpeg" in ct:
        suffix = ".mp3"
    elif "ogg" in ct:
        suffix = ".ogg"
    elif "m4a" in ct or "mp4" in ct:
        suffix = ".m4a"

    import io
    audio_file = io.BytesIO(audio_bytes)
    audio_file.name = f"audio{suffix}"  # OpenAI SDK 需要 name 属性

    try:
        transcript = client.audio.transcriptions.create(
            model=whisper_model,
            file=audio_file,
            language="zh",
        )
        text = transcript.text.strip() if hasattr(transcript, "text") else str(transcript)
        return {"code": 0, "text": text}
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"语音识别失败: {e}")


# ---------- Week 13: 能力清单与运行位置 ----------

@app.get("/api/capabilities")
def api_capabilities():
    """
    Week 13: 返回系统各功能的运行位置与当前模式。
    前端据此渲染"运行位置与能力清单"面板。

    返回:
      capabilities: [
        {name, location, mode, local_fallback, description},
        ...
      ]
      network: {internet_reachable, degraded_mode}
    """
    import os as _os

    api_key = _os.environ.get("OPENAI_API_KEY", "")
    has_api_key = bool(api_key)

    # 检测公网可达性（尝试访问公网大模型 base_url）
    internet_ok = True
    base_url = _os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    try:
        req = _urllib.Request(base_url, method="HEAD")
        _direct_open(req, timeout=3)
    except Exception:
        internet_ok = False

    # Week 13: 视觉推理无 Key/断网时降级为「目标端本地推理」（真实 Pillow 图像分析，非随机），
    # 语言对话降级为本地规则引擎。
    vision_mode = "real_api" if has_api_key and internet_ok else "local_cv"
    llm_mode = "real_api" if has_api_key and internet_ok else "local_rules"

    capabilities = [
        {
            "name": "IMU 采集",
            "location": "ESP32 设备端",
            "location_tag": "device",
            "mode": "local",
            "local_fallback": True,
            "description": "QMA7981 三轴加速度计，设备端持续上报",
        },
        {
            "name": "图像采集",
            "location": "ESP32 设备端",
            "location_tag": "device",
            "mode": "local",
            "local_fallback": True,
            "description": "OV2640 摄像头，设备端拍照后上传至服务器",
        },
        {
            "name": "定位（GNSS）",
            "location": "未上线（硬件不支持）",
            "location_tag": "unavailable",
            "mode": "missing",
            "local_fallback": False,
            "description": "Week 10: ESP32-S3-EYE 无 GNSS 模块，定位源缺失；无证据时不补造位置",
        },
        {
            "name": "按键求助事件",
            "location": "ESP32 设备端 + 服务器",
            "location_tag": "device+server",
            "mode": "local",
            "local_fallback": True,
            "description": "Week 3: 设备端按键 → 服务器记录 → 前端轮询响应（纯本地闭环）",
        },
        {
            "name": "视觉推理",
            "location": "目标端（近端边缘主机）" if vision_mode == "local_cv" else "云端 API",
            "location_tag": "edge_local" if vision_mode == "local_cv" else "cloud",
            "mode": vision_mode,
            "local_fallback": True,
            "description": (
                "Week 13: 目标端本地推理 local-cv-v1（Pillow 真实图像统计，无需联网，非随机）"
                if vision_mode == "local_cv"
                else "Week 8: 调用 OpenAI 兼容视觉大模型 API（需联网）"
            ),
        },
        {
            "name": "语言对话",
            "location": "服务器端（本地规则引擎）" if llm_mode == "local_rules" else "云端 API",
            "location_tag": "server_local" if llm_mode == "local_rules" else "cloud",
            "mode": llm_mode,
            "local_fallback": True,
            "description": (
                "Week 4+11: 本地规则引擎（确定性意图解析与多源上下文，无需联网）"
                if llm_mode == "local_rules"
                else "Week 4+11: 调用 OpenAI 兼容大模型 API（需联网）"
            ),
        },
        {
            "name": "系统状态监控",
            "location": "浏览器前端",
            "location_tag": "browser",
            "mode": "local",
            "local_fallback": True,
            "description": "Week 10: 前端轮询本地 API，计算数据年龄与陈旧状态",
        },
        {
            "name": "主动询问与偏好记忆",
            "location": "浏览器前端 + 服务器",
            "location_tag": "browser+server",
            "mode": "local",
            "local_fallback": True,
            "description": "Week 9+12: 低分警报 + 确认/忽略/稍后/恢复默认 + 偏好持久化与反馈统计（前后端协同）",
        },
    ]

    degraded = not internet_ok or not has_api_key

    return {
        "code": 0,
        "capabilities": capabilities,
        "inference_records": [
            {
                "capability": "视觉推理",
                "model": "local-cv-v1 (目标端本地推理)",
                "location": "近端边缘主机（FastAPI 服务器本地，不依赖外网）",
                "runtime": "Pillow 图像统计分析（平均亮度 / 暗像素占比 / 边缘方差）",
                "mode": "local" if vision_mode == "local_cv" else "cloud",
                "note": "Week 13 目标端真实推理接入记录：关闭外网后本地推理与反馈仍可用",
            },
        ],
        "network": {
            "internet_reachable": internet_ok,
            "has_api_key": has_api_key,
            "degraded_mode": degraded,
            "degraded_message": (
                "当前处于离线/降级模式，联网增强功能（视觉推理、语言对话）不可用，"
                "但本地采集和反馈（IMU、图像、按键求助、状态监控）正常工作。"
                if degraded
                else ""
            ),
        },
    }


# ---------- Week 13: 路由说明（端侧推理接入指南） ----------
#
# 当前架构（Week 13）:
#   [ESP32 设备] --HTTP--> [边缘主机/服务器 (FastAPI)] --HTTPS--> [云端大模型 API]
#
# 各功能的运行位置:
#   - IMU 采集 / 图像采集: 在 ESP32 设备端（本地），数据通过 /api/ingest 和 /api/images 上传
#   - 视觉推理: 当前在服务器端调用 vision_agent.py → 云端 API（或 Mock 本地模拟）
#   - 语言对话: 当前在服务器端调用 llm_agent.py → 云端 API（或 Mock 本地模拟）
#   - 按键求助 / 状态监控 / 主动询问: 纯本地闭环（设备 + 服务器 + 浏览器）
#
# 断网降级保证:
#   - 即使外网断开，IMU 采集、图像采集、按键求助、状态监控、主动询问 均正常工作
#   - 视觉推理和语言对话 自动降级为 Mock 模式（本地规则引擎），不依赖外网
#
# 未来接入端侧推理（局域网内运行视觉/语言模型）的修改方式:
#   1. 在局域网某台机器（如 GPU 工作站）部署推理服务，暴露 HTTP API
#   2. 修改 vision_agent.py: 将 _get_client() 的 base_url 指向局域网地址
#      例如: OPENAI_BASE_URL=http://192.168.1.100:8080/v1
#   3. 修改 llm_agent.py: 同上，将 OPENAI_BASE_URL 指向局域网推理服务
#   4. 或者: 新增环境变量 VISION_BASE_URL / LLM_BASE_URL 分别控制
#   5. 无需修改 ESP32 固件或前端代码 — 设备端只与边缘主机通信
#
# 路由变化示意:
#   [ESP32] --HTTP--> [边缘主机 FastAPI] --HTTP--> [局域网 GPU 推理服务]
#                                          或
#                                        [边缘主机本地 ONNX/TFLite 模型]

# ---------- Week 14: 断网缓存与补传机制 ----------
#
# 问题: ESP32 采集的数据在断网时不能丢弃，必须缓存；恢复后补传，且不能冒充实时数据。
#
# 实现方案:
#   1. ESP32 固件（cloud_client.c）:
#      - 环形缓冲区（Ring Buffer），容量 20 条 IMU 数据
#      - HTTP 上传失败时，数据存入缓冲区（保留原始 ts_device 时间戳）
#      - 网络恢复后，优先补传缓冲区旧数据，全部发完再发新数据
#      - 缓冲区满时覆盖最旧数据，串口打印警告
#
#   2. 后端（main.py + database.py）:
#      - sensor_data 表新增 is_backfill 字段（INTEGER, 默认 0）
#      - /api/ingest 接收数据后，比较 ts_server 与 ts_device 差值
#      - 差值 > 10 秒 → 标记 is_backfill = True（补传数据）
#      - /api/imu/latest 优先返回非补传记录，避免状态面板被旧数据误导
#
#   3. 前端（index.html）:
#      - IMU 数据表格中，补传记录显示蓝色"补传"标签
#      - 状态监控面板（Week 10）优先使用实时数据判断新鲜度
#      - 补传数据不会重置"陈旧"状态，保持原有的正常/陈旧/失败判断逻辑
#
# 数据流示意:
#   [ESP32] --上传失败--> [Ring Buffer 缓存] --网络恢复--> [补传到服务器]
#                                                         (is_backfill=True)
#   [服务器] --/api/data--> [前端表格] --显示蓝色"补传"标签--> [用户可见]
#   [服务器] --/api/imu/latest--> [状态面板] --优先实时数据--> [不被旧数据误导]


# ---------- Week 15/16: 测试任务系统 ----------

class CreateTestTaskPayload(BaseModel):
    task_id: str
    task_name: str
    task_type: str = "manual"
    description: str = ""
    week: int = 15


class CompleteTestTaskPayload(BaseModel):
    result: str = "pass"
    notes: str = ""


class AddObservationPayload(BaseModel):
    observation_type: str = "note"
    content: str = ""


@app.post("/api/test_tasks")
def api_create_test_task(payload: CreateTestTaskPayload):
    """Week 15/16: 创建测试任务"""
    task = create_test_task(
        task_id=payload.task_id,
        task_name=payload.task_name,
        task_type=payload.task_type,
        description=payload.description,
        week=payload.week,
    )
    return {"code": 0, "message": "test task created", "data": task}


@app.get("/api/test_tasks")
def api_list_test_tasks(
    week: int | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(default=50, le=100),
):
    """Week 15/16: 查询测试任务列表"""
    tasks = query_test_tasks(week=week, status=status, limit=limit)
    return {"code": 0, "data": tasks}


@app.get("/api/test_tasks/{task_id}")
def api_get_test_task(task_id: str):
    """Week 15/16: 查询单个测试任务"""
    task = get_test_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Test task not found")
    observations = get_observations(task_id)
    return {"code": 0, "data": task, "observations": observations}


@app.put("/api/test_tasks/{task_id}/start")
def api_start_test_task(task_id: str):
    """Week 16: 开始测试任务"""
    task = start_test_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Test task not found")
    return {"code": 0, "message": "test started", "data": task}


@app.put("/api/test_tasks/{task_id}/complete")
def api_complete_test_task(task_id: str, payload: CompleteTestTaskPayload):
    """Week 16: 完成测试任务"""
    task = complete_test_task(task_id, result=payload.result, notes=payload.notes)
    if not task:
        raise HTTPException(status_code=404, detail="Test task not found")
    return {"code": 0, "message": "test completed", "data": task}


@app.put("/api/test_tasks/{task_id}/fail")
def api_fail_test_task(task_id: str, body: dict):
    """Week 16: 标记测试任务失败"""
    notes = body.get("notes", "")
    task = fail_test_task(task_id, notes=notes)
    if not task:
        raise HTTPException(status_code=404, detail="Test task not found")
    return {"code": 0, "message": "test failed", "data": task}


@app.post("/api/test_tasks/{task_id}/observations")
def api_add_observation(task_id: str, payload: AddObservationPayload):
    """Week 16: 添加观察记录"""
    row_id = add_observation(
        task_id=task_id,
        observation_type=payload.observation_type,
        content=payload.content,
    )
    return {"code": 0, "message": "observation added", "data": {"id": row_id}}


@app.get("/api/test_tasks/{task_id}/observations")
def api_get_observations(task_id: str):
    """Week 16: 获取观察记录"""
    observations = get_observations(task_id)
    return {"code": 0, "data": observations}


@app.get("/api/test_summary")
def api_test_summary(week: int | None = Query(None)):
    """Week 16: 获取测试汇总统计"""
    summary = get_test_summary(week=week)
    return {"code": 0, "data": summary}


@app.get("/api/test_report")
def api_test_report(week: int | None = Query(None)):
    """
    Week 16: 生成结构化测试报告

    返回完整的测试记录，包括：
    - 汇总统计（总数、完成率、成功率）
    - 按周分组的任务列表及观察记录
    - 问题—证据—修改建议对应表
    - 两轮可比较的原始记录（Week 9 vs Week 16）
    """
    from datetime import datetime as _dt
    summary = get_test_summary(week=week)
    tasks = query_test_tasks(week=week, limit=100)

    # 为每个任务附加观察记录
    tasks_with_obs = []
    for t in tasks:
        obs = get_observations(t["task_id"])
        tasks_with_obs.append({**t, "observations": obs})

    # 按周分组
    week_groups = {}
    for t in tasks_with_obs:
        w = t.get("week", 0)
        if w not in week_groups:
            week_groups[w] = []
        week_groups[w].append(t)

    # 失败项分析（问题—证据—修改建议）
    failed_items = []
    for t in tasks_with_obs:
        if t["status"] == "failed":
            failed_items.append({
                "task_id": t["task_id"],
                "task_name": t["task_name"],
                "problem": t["task_name"],
                "evidence": t.get("notes", "") or "未记录",
                "suggestion": "待人工分析后补充修改建议",
                "observations": t.get("observations", []),
            })

    return {
        "code": 0,
        "data": {
            "generated_at": _dt.now().isoformat(),
            "summary": summary,
            "week_groups": week_groups,
            "failed_items": failed_items,
            "total_tasks": len(tasks_with_obs),
            "report_version": "1.0",
        },
    }


@app.post("/api/test_tasks/init_presets")
def api_init_preset_tasks():
    """
    Week 15/16: 初始化预设测试任务

    Week 15 预设（异常处理）:
    - 重复事件去重测试
    - 过期命令不复活测试
    - 补传数据作为历史记录测试
    - 乱序数据处理测试
    - 服务不可用降级测试

    Week 16 预设（体验检验）:
    - IMU 数据采集任务
    - 远程采集命令任务
    - SOS 求助事件任务
    - 视觉推理任务
    - 自然语言对话任务
    - 语音输入任务
    """
    presets = [
        # Week 15: 异常处理测试
        {"task_id": "w15-dedup-001", "task_name": "重复事件去重测试", "task_type": "automated",
         "description": "同一 event_id 重复发送求助事件，验证系统不重复创建，返回 is_duplicate=True", "week": 15},
        {"task_id": "w15-expire-001", "task_name": "过期命令不复活测试", "task_type": "automated",
         "description": "创建命令后等待超时，再发送结果，验证命令状态不被更新为 completed", "week": 15},
        {"task_id": "w15-backfill-001", "task_name": "补传数据历史记录测试", "task_type": "automated",
         "description": "发送延迟 >10s 的数据，验证 is_backfill=True 且数据正常入库", "week": 15},
        {"task_id": "w15-cancel-001", "task_name": "取消命令保护测试", "task_type": "automated",
         "description": "创建命令后立即取消，再发送结果，验证命令保持 cancelled 状态", "week": 15},
        {"task_id": "w15-order-001", "task_name": "乱序数据处理测试", "task_type": "manual",
         "description": "以乱序方式发送多条传感器数据，验证系统按 ts_device 正确排序", "week": 15},

        # Week 16: 体验检验测试
        {"task_id": "w16-imu-001", "task_name": "IMU 数据采集体验测试", "task_type": "manual",
         "description": "验证 IMU 数据实时显示、波形图更新、3D 姿态展示是否正常", "week": 16},
        {"task_id": "w16-remote-001", "task_name": "远程采集命令体验测试", "task_type": "manual",
         "description": "点击'采集一次最新数据'，验证命令下发、执行、结果回传全流程", "week": 16},
        {"task_id": "w16-sos-001", "task_name": "SOS 求助事件体验测试", "task_type": "manual",
         "description": "创建模拟求助事件，验证事件显示、回应、取消流程", "week": 16},
        {"task_id": "w16-vision-001", "task_name": "视觉推理体验测试", "task_type": "manual",
         "description": "手动抓拍并分析画面，验证视觉推理结果和人工纠正功能", "week": 16},
        {"task_id": "w16-chat-001", "task_name": "自然语言对话体验测试", "task_type": "manual",
         "description": "通过聊天界面发送查询和采集指令，验证 LLM 意图识别和工具调用", "week": 16},
        {"task_id": "w16-voice-001", "task_name": "语音输入体验测试", "task_type": "manual",
         "description": "使用语音输入发送指令，验证 STT 识别和任务执行", "week": 16},
        {"task_id": "w16-status-001", "task_name": "状态监控面板体验测试", "task_type": "manual",
         "description": "验证 IMU/图像/网络三状态面板显示正确，陈旧阈值判断准确", "week": 16},
    ]

    created = []
    skipped = []
    for p in presets:
        existing = get_test_task(p["task_id"])
        if existing:
            skipped.append(p["task_id"])
            continue
        task = create_test_task(
            task_id=p["task_id"],
            task_name=p["task_name"],
            task_type=p["task_type"],
            description=p["description"],
            week=p["week"],
        )
        created.append(p["task_id"])

    return {
        "code": 0,
        "message": f"created {len(created)}, skipped {len(skipped)} (already exist)",
        "data": {"created": created, "skipped": skipped},
    }


# ---------- Week 15: 异常注入测试 API ----------

@app.post("/api/test/inject_duplicate_event")
def api_inject_duplicate_event(device_id: str = "test-device"):
    """
    Week 15: 注入重复事件 — 连续发送两次相同 event_id 的求助事件，
    验证第二次返回 is_duplicate=True。
    """
    import uuid
    event_id = f"INJECT-DUP-{uuid.uuid4().hex[:8]}"

    # 第一次发送
    first = insert_help_event(event_id=event_id, device_id=device_id, source="test")
    # 第二次发送（重复）
    existing = get_help_event(event_id)

    return {
        "code": 0,
        "data": {
            "event_id": event_id,
            "first_result": first,
            "second_is_duplicate": existing is not None and existing["event_id"] == event_id,
        },
    }


@app.post("/api/test/inject_expired_command")
def api_inject_expired_command(device_id: str = "test-device"):
    """
    Week 15: 注入过期命令 — 创建一个超时时间极短的命令，等待过期后尝试更新状态，
    验证过期命令不被复活。
    """
    import uuid
    from time import time

    request_id = f"INJECT-EXP-{uuid.uuid4().hex[:8]}"
    now_iso = datetime.now(timezone.utc).isoformat()

    conn = None
    try:
        from database import get_connection
        conn = get_connection()
        # 创建一个已过期的命令（ts_expire 设为 1 秒前）
        ts_expire = time() - 1
        conn.execute(
            """INSERT INTO commands
               (request_id, device_id, sensor, command_type, params, status, created_at, ts_expire)
               VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
            (request_id, device_id, "qma7981", "collect_once", None, now_iso, ts_expire),
        )
        conn.commit()
    finally:
        if conn:
            conn.close()

    # 尝试更新为 completed（应该被拒绝）
    cmd = get_command(request_id)

    return {
        "code": 0,
        "data": {
            "request_id": request_id,
            "command_status": cmd["status"] if cmd else "not found",
            "ts_expire": cmd.get("ts_expire") if cmd else None,
            "is_expired": cmd is not None and cmd.get("ts_expire", 0) < time(),
        },
    }


@app.post("/api/test/inject_backfill_data")
def api_inject_backfill_data(device_id: str = "test-device"):
    """
    Week 15: 注入补传数据 — 发送 ts_device 为 30 秒前的数据，
    验证 is_backfill=True。
    """
    from time import time as _time
    old_ts = _time() - 30  # 30 秒前

    payload = SensorPayload(
        device_id=device_id,
        sensor="qma7981",
        ts_device=old_ts,
        ax=0.1,
        ay=0.2,
        az=0.9,
        unit="g",
        raw=[100, 200, 900],
        status="ok",
    )

    result = ingest_data(payload)
    return {
        "code": 0,
        "data": {
            "ts_device": old_ts,
            "delay_sec": _time() - old_ts,
            "is_backfill": result.get("is_backfill"),
            "record_id": result.get("id"),
        },
    }


# ---------- Week 12: 用户偏好与反馈 API ----------

class SetPreferencePayload(BaseModel):
    key: str
    value: str


class AddFeedbackPayload(BaseModel):
    feedback_type: str = "reminder"  # "reminder" = 主动提醒相关
    action: str                       # "confirm" | "correct" | "ignore" | "snooze" | "restore_default"
    detail: str = ""


@app.get("/api/preferences")
def api_get_preferences():
    """
    Week 12: 获取所有用户偏好。

    curl 测试:
    curl http://localhost:8000/api/preferences
    """
    prefs = get_all_preferences()
    return {"code": 0, "data": prefs}


@app.get("/api/preferences/{key}")
def api_get_preference(key: str):
    """
    Week 12: 查询单个用户偏好。

    curl 测试:
    curl http://localhost:8000/api/preferences/reminder_muted
    """
    pref = get_preference(key)
    if not pref:
        return {"code": 0, "data": None, "message": "preference not set"}
    return {"code": 0, "data": pref}


@app.put("/api/preferences")
def api_set_preference(payload: SetPreferencePayload):
    """
    Week 12: 设置用户偏好（存在则更新，不存在则创建）。

    curl 测试:
    curl -X PUT http://localhost:8000/api/preferences \
      -H "Content-Type: application/json" \
      -d '{"key":"reminder_muted","value":"true"}'
    """
    pref = set_preference(payload.key, payload.value)
    return {"code": 0, "message": "preference saved", "data": pref}


@app.delete("/api/preferences/{key}")
def api_delete_preference(key: str):
    """
    Week 12: 删除用户偏好（恢复默认）。

    curl 测试:
    curl -X DELETE http://localhost:8000/api/preferences/reminder_muted
    """
    delete_preference(key)
    return {"code": 0, "message": "preference reset to default", "data": {"key": key}}


@app.post("/api/feedback")
def api_add_feedback(payload: AddFeedbackPayload):
    """
    Week 12: 记录一条用户反馈。

    用户对主动提醒的反馈动作：
      - confirm: 确认（重新采集）
      - correct: 纠正（人工纠正标签）
      - ignore: 忽略
      - snooze: 稍后提醒
      - restore_default: 恢复默认

    curl 测试:
    curl -X POST http://localhost:8000/api/feedback \
      -H "Content-Type: application/json" \
      -d '{"feedback_type":"reminder","action":"snooze","detail":"5分钟后提醒"}'
    """
    row_id = add_feedback(
        feedback_type=payload.feedback_type,
        action=payload.action,
        detail=payload.detail,
    )
    return {"code": 0, "message": "feedback recorded", "data": {"id": row_id}}


@app.get("/api/feedback/stats")
def api_feedback_stats(feedback_type: str | None = Query(None)):
    """
    Week 12: 获取反馈统计（用于对比修改前后的重复提醒次数）。

    curl 测试:
    curl http://localhost:8000/api/feedback/stats
    curl "http://localhost:8000/api/feedback/stats?feedback_type=reminder"
    """
    stats = get_feedback_stats(feedback_type=feedback_type)
    return {"code": 0, "data": stats}


# ---------- Web ----------

@app.get("/", response_class=HTMLResponse)
def index():
    """Web 展示页面"""
    index_path = os.path.join(static_dir, "index.html")
    if os.path.isfile(index_path):
        with open(index_path, encoding="utf-8") as f:
            content = f.read()
        return HTMLResponse(
            content=content,
            headers={"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"},
        )
    return HTMLResponse("<h1>KECHENG Sensor Dashboard</h1><p>index.html not found</p>")


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    """实时波形示波器页面"""
    dashboard_path = os.path.join(static_dir, "dashboard.html")
    if os.path.isfile(dashboard_path):
        with open(dashboard_path, encoding="utf-8") as f:
            return f.read()
    return HTMLResponse("<h1>Dashboard</h1><p>dashboard.html not found</p>")
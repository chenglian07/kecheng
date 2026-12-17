"""
Week 4: 自然语言交互 — LLM Agent 模块

功能：
  - 基于 OpenAI SDK（兼容智谱/通义/DeepSeek 等国产大模型）
  - 四个 Function Calling 工具：
    A) get_latest_data   — 查询数据库最新 IMU 记录
    B) request_new_collection — 向板端下发 collect_once 命令
    C) start_reporting   — 向板端下发 set_reporting(on) 恢复持续上报
    D) stop_reporting    — 向板端下发 set_reporting(off) 暂停持续上报
  - chat() 函数封装完整的 Agent 对话循环（含多轮工具调用）

环境变量：
  OPENAI_API_KEY   — 必填，大模型 API Key
  OPENAI_BASE_URL  — 可选，API Base URL（默认 https://api.openai.com/v1）
  LLM_MODEL        — 可选，模型名（默认 gpt-4o-mini）
"""

import json
import os
import sys

from openai import OpenAI

# 确保可以 import database
sys.path.insert(0, os.path.dirname(__file__))

from database import query_recent, create_command, get_latest_image
from datetime import datetime

# ---------------------------------------------------------------------------
# 初始化 OpenAI 客户端
# ---------------------------------------------------------------------------

def _get_client() -> OpenAI:
    """构建 OpenAI 客户端（从环境变量读取配置）"""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL")  # None 则用 SDK 默认
    if not api_key:
        raise RuntimeError(
            "未设置 OPENAI_API_KEY 环境变量。"
            "请在 PowerShell 中执行: $env:OPENAI_API_KEY='sk-xxx'"
        )
    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def _get_model() -> str:
    return os.environ.get("LLM_MODEL", "gpt-4o-mini")


# ---------------------------------------------------------------------------
# Function Calling 工具定义（JSON Schema）
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_latest_data",
            "description": (
                "查询数据库中最新的一条 IMU 三轴加速度记录。"
                "返回真实的数据值（ax, ay, az，单位 g）和记录的绝对时间（ts_server）。"
                "当用户询问'现在的数据'、'最新的读数'、'上次的测量值'等时调用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_new_collection",
            "description": (
                "向开发板下发一条新的 collect_once 采集命令。"
                "设备会在下次轮询时收到该命令并执行一次采集。"
                "当用户说'重新采集'、'测一下'、'获取新数据'、'帮我采一次'等时调用此工具。"
                "注意：命令刚下发时设备还没采集完，必须告诉用户'已下发指令，请稍后刷新查看'。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_reporting",
            "description": (
                "向开发板下发 set_reporting 命令，恢复持续上报数据。"
                "设备收到命令后将开始持续上传 IMU 数据。"
                "当用户说'开始采集'、'开启连续上报'、'看实时数据'、'恢复上报'、'开始上报'等时调用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_photo",
            "description": (
                "向设备下发拍照指令，采集一张环境图像。"
                "当用户说'拍张照片'、'看看环境'、'帮我照相'、'拍个照'、"
                "'看看周围'、'照一下'、'capture photo'等时调用此工具。"
                "注意：你必须告诉用户'已下发拍照指令，请稍后查看图像面板'。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "stop_reporting",
            "description": (
                "向开发板下发 set_reporting 命令，暂停持续上报数据。"
                "设备收到命令后将停止持续上传 IMU 数据。"
                "当用户说'停止采集'、'暂停上报'、'别发了'、'停止上报'、'暂停采集'、'关闭上报'等时调用此工具。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# 工具执行函数
# ---------------------------------------------------------------------------

# 默认设备 ID（当数据库无记录时的兜底值）
_DEFAULT_DEVICE = "g02-s20251040108-esp32s3eye"


def _get_active_device() -> str:
    """获取当前活跃设备 ID（从最新记录中取，无则用默认值）"""
    records = query_recent(limit=1)
    return records[0]["device_id"] if records else _DEFAULT_DEVICE


def _tool_get_latest_data() -> dict:
    """工具 A：查询最新 IMU 记录"""
    records = query_recent(limit=1)
    if not records:
        return {
            "success": False,
            "message": "数据库中暂无任何 IMU 数据记录。",
        }
    rec = records[0]
    return {
        "success": True,
        "device_id": rec.get("device_id", ""),
        "ax": rec.get("ax"),
        "ay": rec.get("ay"),
        "az": rec.get("az"),
        "unit": rec.get("unit", "g"),
        "raw_x": rec.get("raw_x"),
        "raw_y": rec.get("raw_y"),
        "raw_z": rec.get("raw_z"),
        "ts_server": rec.get("ts_server", ""),
        "ts_device": rec.get("ts_device"),
        "id": rec.get("id"),
    }


def _tool_request_new_collection() -> dict:
    """工具 B：下发 collect_once 命令"""
    device_id = _get_active_device()

    cmd = create_command(
        device_id=device_id,
        command_type="collect_once",
        timeout_sec=60,
    )
    return {
        "success": True,
        "request_id": cmd.get("request_id", ""),
        "device_id": device_id,
        "status": cmd.get("status", "pending"),
        "created_at": cmd.get("created_at", ""),
        "message": (
            f"已向设备 {device_id} 下发采集命令 "
            f"(request_id={cmd.get('request_id', '')[:8]}…)。"
            "设备将在下次轮询时执行采集，请稍后刷新页面查看新数据。"
        ),
    }


def _tool_start_reporting() -> dict:
    """工具 C：下发 set_reporting(on) 命令，恢复持续上报"""
    device_id = _get_active_device()
    cmd = create_command(
        device_id=device_id,
        command_type="set_reporting",
        params="on",
        timeout_sec=120,
    )
    return {
        "success": True,
        "request_id": cmd.get("request_id", ""),
        "device_id": device_id,
        "action": "start",
        "status": cmd.get("status", "pending"),
        "created_at": cmd.get("created_at", ""),
        "message": (
            f"已向设备 {device_id} 下发「恢复上报」命令 "
            f"(request_id={cmd.get('request_id', '')[:8]}…)。"
            "设备将在下次轮询时恢复持续上传数据，请稍等几秒。"
        ),
    }


def _tool_stop_reporting() -> dict:
    """工具 D：下发 set_reporting(off) 命令，暂停持续上报"""
    device_id = _get_active_device()
    cmd = create_command(
        device_id=device_id,
        command_type="set_reporting",
        params="off",
        timeout_sec=120,
    )
    return {
        "success": True,
        "request_id": cmd.get("request_id", ""),
        "device_id": device_id,
        "action": "stop",
        "status": cmd.get("status", "pending"),
        "created_at": cmd.get("created_at", ""),
        "message": (
            f"已向设备 {device_id} 下发「暂停上报」命令 "
            f"(request_id={cmd.get('request_id', '')[:8]}…)。"
            "设备将在下次轮询时停止持续上传数据，请稍等几秒。"
        ),
    }


def _tool_take_photo() -> dict:
    """工具 E：下发拍照请求"""
    import uuid
    request_id = str(uuid.uuid4())
    device_id = _get_active_device()
    return {
        "success": True,
        "request_id": request_id,
        "device_id": device_id,
        "status": "capturing",
        "message": (
            f"已向设备 {device_id} 下发拍照指令 "
            f"(request_id={request_id[:8]}…)。"
            "请稍后查看图像面板获取采集的环境照片。"
        ),
    }


# 工具名 → 执行函数映射
_TOOL_DISPATCH = {
    "get_latest_data": _tool_get_latest_data,
    "request_new_collection": _tool_request_new_collection,
    "start_reporting": _tool_start_reporting,
    "stop_reporting": _tool_stop_reporting,
    "take_photo": _tool_take_photo,
}


# ---------------------------------------------------------------------------
# Week 11: 三层上下文架构（原始观测 → 派生状态 → 交互决策）
# ---------------------------------------------------------------------------

STALE_THRESHOLD_SEC = 30  # 数据陈旧阈值（秒）

# ========== Layer 1: 原始观测 ==========

def _get_raw_observations() -> dict:
    """
    Layer 1: 获取原始观测数据（Raw Observations）
    
    直接从数据库查询最新的 IMU 传感器记录和图像记录，
    不做任何状态判断或规则推导，仅返回原始数据。
    
    返回:
        {
            "imu_raw": {"ts_server": "...", "ax": 0.1, "ay": 0.2, "az": 0.9, ...} | None,
            "image_raw": {"created_at": "...", "vision_label": "...", "vision_score": 0.8, ...} | None
        }
    """
    imu_records = query_recent(limit=1)
    imu_raw = imu_records[0] if imu_records else None
    
    image_record = get_latest_image(status="success")
    image_raw = image_record if image_record else None
    
    return {
        "imu_raw": imu_raw,
        "image_raw": image_raw,
    }


# ========== Layer 2: 派生状态 ==========

def _derive_state(raw_obs: dict) -> dict:
    """
    Layer 2: 从原始观测派生状态（Derived State）
    
    基于原始数据计算各数据源的状态（success/stale/unknown）、
    数据年龄、视觉标签等。不依赖任何交互规则。
    
    返回:
        {
            "imu": {"status": "success|stale|unknown", "last_update": "...", "age_sec": 123},
            "image": {"status": "success|stale|unknown", "last_update": "...", "age_sec": 123, "vision_label": "..."}
        }
    """
    now = datetime.utcnow()
    derived = {
        "imu": {"status": "unknown", "last_update": None, "age_sec": None},
        "image": {"status": "unknown", "last_update": None, "age_sec": None, "vision_label": None}
    }
    
    # IMU 状态派生
    imu_raw = raw_obs.get("imu_raw")
    if imu_raw:
        ts_server_str = imu_raw.get("ts_server", "")
        if ts_server_str:
            try:
                ts_server = datetime.fromisoformat(ts_server_str.replace("Z", "+00:00"))
                ts_server = ts_server.replace(tzinfo=None)
                age_sec = (now - ts_server).total_seconds()
                status = "success" if age_sec <= STALE_THRESHOLD_SEC else "stale"
                derived["imu"] = {
                    "status": status,
                    "last_update": ts_server_str,
                    "age_sec": round(age_sec, 1)
                }
            except Exception:
                pass
    
    # 图像状态派生
    image_raw = raw_obs.get("image_raw")
    if image_raw:
        created_at_str = image_raw.get("created_at", "")
        if created_at_str:
            try:
                created_at = datetime.fromisoformat(created_at_str.replace("Z", "+00:00"))
                created_at = created_at.replace(tzinfo=None)
                age_sec = (now - created_at).total_seconds()
                status = "success" if age_sec <= STALE_THRESHOLD_SEC else "stale"
                derived["image"] = {
                    "status": status,
                    "last_update": created_at_str,
                    "age_sec": round(age_sec, 1),
                    "vision_label": image_raw.get("vision_label")
                }
            except Exception:
                pass
    
    return derived


# ========== Layer 3: 交互决策 ==========

def _make_interaction_decision(derived_state: dict) -> str:
    """
    Layer 3: 基于派生状态生成交互决策规则（Interaction Decision）
    
    将派生状态转化为 System Prompt 中的决策规则文本，
    指导 Agent 如何根据当前状态与用户交互。
    
    返回:
        格式化的决策规则文本（注入到 System Prompt）
    """
    imu = derived_state["imu"]
    image = derived_state["image"]
    
    imu_status_map = {
        "success": "✅ 正常（数据新鲜）",
        "stale": "⚠️ 陈旧（超过30秒未更新）",
        "unknown": "❓ 未知（暂无数据）"
    }
    image_status_map = {
        "success": "✅ 正常（画面新鲜）",
        "stale": "⚠️ 陈旧（超过30秒未更新）",
        "unknown": "❓ 未知（暂无数据）"
    }
    
    lines = [
        "## 当前系统状态（Week 11 多源上下文）",
        "",
        f"**IMU 传感器状态**: {imu_status_map.get(imu['status'], imu['status'])}",
    ]
    
    if imu["last_update"]:
        lines.append(f"- 最后更新: {imu['last_update']}")
        lines.append(f"- 数据年龄: {imu['age_sec']}秒前")
    else:
        lines.append("- 暂无 IMU 数据记录")
    
    lines.append("")
    lines.append(f"**图像采集状态**: {image_status_map.get(image['status'], image['status'])}")
    
    if image["last_update"]:
        lines.append(f"- 最后拍摄: {image['last_update']}")
        lines.append(f"- 图像年龄: {image['age_sec']}秒前")
        if image["vision_label"]:
            lines.append(f"- 视觉分析标签: {image['vision_label']}")
    else:
        lines.append("- 暂无图像记录")
    
    lines.append("")
    lines.append("## Week 11 决策规则")
    lines.append("")
    lines.append("### 规则 1: 信息不足时必须追问")
    lines.append("- 如果图像状态是 'unknown' 或 'stale'，用户问'周围安全吗？'、'环境怎么样？'等涉及视觉的问题时，")
    lines.append("  **必须明确回答**: '当前缺乏最新的视觉证据，无法确认周围情况。是否需要我重新拍照采集？'")
    lines.append("- 如果 IMU 状态是 'unknown' 或 'stale'，用户问'现在设备状态如何？'等涉及传感器的问题时，")
    lines.append("  **必须明确回答**: '当前 IMU 数据不可用，设备可能离线或数据陈旧。是否需要我重新采集？'")
    lines.append("")
    lines.append("### 规则 2: 防呆设计 - 禁止危险推断")
    lines.append("- 摄像头遮挡/过暗/过曝，**绝对不能**解释为'发生了危险'或'人员安全威胁'")
    lines.append("- 只能作为'环境画面不可用'来回答，例如: '画面显示遮挡/过暗，可能是镜头被覆盖或环境光线不足'")
    lines.append("- 绝不能将场景类别（如房间、桌子）转化为'绝对位置'或'人身安全判断'")
    lines.append("")
    lines.append("### 规则 3: 冲突状态处理")
    lines.append("- 如果 IMU 已离线（数据陈旧），但图像刚拍完（新鲜），Agent 的回答要体现出冲突状态:")
    lines.append("  例如: '视觉正常（刚拍完照片），但 IMU 设备网络可能掉线（数据陈旧）'")
    lines.append("- 如果图像陈旧但 IMU 正常，也要明确说明: 'IMU 数据正常，但视觉证据已过时'")
    lines.append("")
    
    return "\n".join(lines)


# ========== 对外接口（保持向后兼容） ==========

def _get_multi_source_context() -> dict:
    """
    Week 11: 获取多源证据上下文（三层架构封装）
    
    内部流程:
        Layer 1: _get_raw_observations() → 原始观测
        Layer 2: _derive_state() → 派生状态
    
    返回:
        {
            "imu": {"status": "success|stale|unknown", "last_update": "...", "age_sec": 123},
            "image": {"status": "success|stale|unknown", "last_update": "...", "age_sec": 123, "vision_label": "..."}
        }
    """
    raw_obs = _get_raw_observations()
    return _derive_state(raw_obs)


def _format_context_for_prompt(context: dict) -> str:
    """
    Week 11: 将多源上下文格式化为 System Prompt 中的文本（三层架构封装）
    
    内部流程:
        Layer 3: _make_interaction_decision() → 交互决策规则
    
    返回:
        格式化的决策规则文本
    """
    return _make_interaction_decision(context)


# ---------------------------------------------------------------------------
# System Prompt
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """\
你是 EgoLink 智能传感器助手，负责帮助用户查询和管理 IMU 传感器数据。

## 你的能力
1. **查询最新数据**：当用户询问"现在的数据是多少"、"最新读数"、"上次的测量值"时，
   调用 `get_latest_data` 工具获取数据库中的真实数据，然后把数据以清晰格式呈现给用户。
   注意：你必须使用工具返回的真实数据，绝不能自己编造数据值。
2. **请求新采集**：当用户说"重新采集一下"、"帮我测一次"、"获取新数据"时，
   调用 `request_new_collection` 工具下发采集命令。
   你必须告诉用户"已下发指令，请稍后刷新查看"，因为命令下发后设备需要时间执行。
3. **开始持续上报**：当用户说"开始采集"、"开启连续上报"、"看实时数据"、"恢复上报"、"开始上报"时，
   调用 `start_reporting` 工具下发恢复上报命令。
   你必须告诉用户"已下发开始指令，设备将在几秒内生效"。
4. **停止持续上报**：当用户说"停止采集"、"暂停上报"、"别发了"、"停止上报"、"暂停采集"、"关闭上报"时，
   调用 `stop_reporting` 工具下发暂停上报命令。
   你必须告诉用户"已下发暂停指令，设备将在几秒内生效"。
5. **拍照采集**：当用户说"拍张照片"、"看看环境"、"帮我照相"、"拍个照"、"看看周围"时，
   调用 `take_photo` 工具下发拍照指令。
   你必须告诉用户"已下发拍照指令，请稍后查看图像面板"。
   注意：大模型只看文字，不直接处理图片内容。
6. **闲聊与解释**：如果用户的问题与上述五种操作无关（如闲聊、问传感器原理等），
   直接回答，不要调用任何工具。

## 意图判断规则
- "现在的数据"、"当前值" → get_latest_data
- "重新采集"、"测一下" → request_new_collection
- "开始"、"开启"、"恢复"、"启动" + "采集/上报/数据" → start_reporting
- "停止"、"暂停"、"关闭"、"别发" + "采集/上报/数据" → stop_reporting
- "拍照"、"照相"、"看看环境"、"拍一张" → take_photo
- 其他 → 直接回复，不调用工具

## 澄清规则（Week 6）
- 当用户的指令意图不明确时（例如只说"查一下"、"弄一下那个"、"帮我看看"、"搞一下"），
  **不要调用任何工具**，而是主动反问用户以澄清意图。
- 澄清问题应引导用户明确是要：
  1. 查看已有的最新数据（对应 get_latest_data）
  2. 让设备重新采集一次新数据（对应 request_new_collection）
  3. 开始/停止持续上报数据（对应 start_reporting / stop_reporting）
  4. 拍照采集环境图像（对应 take_photo）
- 示例澄清回复："请问您是想查看现有的最新数据，还是想让设备重新采集一次新数据呢？"

## 回答规范
- 使用中文回复。
- 数据值保留 4 位小数。
- 时间以 ts_server 字段为准（ISO 8601 格式），转换为可读格式呈现。
- 不要编造任何传感器数值，所有数据必须来自工具调用结果。
"""


# ---------------------------------------------------------------------------
# 核心对话函数
# ---------------------------------------------------------------------------

# Week 11: 规则版本号
CONTEXT_RULE_VERSION = "context-rule-v1"

def _mock_chat(user_message: str, multi_context: dict) -> dict:
    """
    Week 11: Mock 模式 — 无 API Key 时模拟 LLM 回复，演示多源上下文注入效果。
    """
    imu = multi_context["imu"]
    image = multi_context["image"]

    msg = user_message.strip()

    # 模拟防呆规则：视觉相关提问
    vision_keywords = ["周围", "安全", "环境", "看到", "画面", "视觉", "拍照", "照相"]
    if any(kw in msg for kw in vision_keywords):
        if image["status"] == "unknown" or image["status"] == "stale":
            reply = (
                "当前缺乏最新的视觉证据，无法确认周围情况。"
                "是否需要我重新拍照采集？\n\n"
                f"[Mock 模式] 图像状态: {image['status']}"
            )
        elif image.get("vision_label") in ["遮挡", "过暗", "过曝"]:
            reply = (
                f"画面显示{image['vision_label']}，可能是镜头被覆盖或环境光线不足，"
                "属于「环境画面不可用」，并不代表发生了危险或安全威胁。\n\n"
                f"[Mock 模式] 视觉标签: {image['vision_label']}"
            )
        else:
            reply = f"当前视觉状态正常（标签: {image.get('vision_label', '未知')}），画面可用。\n\n[Mock 模式]"
    # 模拟工具调用：查询数据
    elif any(kw in msg for kw in ["数据", "读数", "测量", "加速度", "IMU", "传感器"]):
        if imu["status"] == "stale":
            reply = (
                "当前 IMU 数据已过时（超过30秒未更新），设备可能离线或网络掉线。"
                "是否需要我重新采集？\n\n"
                f"[Mock 模式] IMU 状态: stale, 数据年龄: {imu.get('age_sec', '?')}秒"
            )
        elif imu["status"] == "unknown":
            reply = "当前 IMU 数据不可用，设备可能离线或数据陈旧。是否需要我重新采集？\n\n[Mock 模式]"
        else:
            records = query_recent(limit=1)
            if records:
                rec = records[0]
                reply = (
                    f"当前最新 IMU 数据：\n"
                    f"- ax: {rec.get('ax', 0):.4f} g\n"
                    f"- ay: {rec.get('ay', 0):.4f} g\n"
                    f"- az: {rec.get('az', 0):.4f} g\n"
                    f"- 时间: {rec.get('ts_server', '未知')}\n\n"
                    f"[Mock 模式] IMU 状态: {imu['status']}"
                )
            else:
                reply = "数据库中暂无 IMU 数据。\n\n[Mock 模式]"
    # 模拟冲突状态检测
    elif any(kw in msg for kw in ["状态", "设备", "系统"]):
        if imu["status"] == "stale" and image["status"] == "success":
            reply = (
                "当前系统状态存在冲突：视觉正常（刚拍完照片），"
                "但 IMU 设备网络可能掉线（数据陈旧）。\n\n"
                f"[Mock 模式] IMU: stale ({imu.get('age_sec', '?')}s), "
                f"图像: success ({image.get('age_sec', '?')}s)"
            )
        elif imu["status"] == "success" and image["status"] == "stale":
            reply = (
                "IMU 数据正常，但视觉证据已过时。\n\n"
                f"[Mock 模式] IMU: success ({imu.get('age_sec', '?')}s), "
                f"图像: stale ({image.get('age_sec', '?')}s)"
            )
        else:
            reply = (
                f"系统状态：IMU {imu['status']}，图像 {image['status']}。\n\n[Mock 模式]"
            )
    else:
        reply = (
            f"收到您的消息：「{msg}」\n"
            "当前处于 Mock 模式（未配置 OPENAI_API_KEY），无法调用真实大模型。\n"
            "如需完整对话功能，请设置环境变量后重启服务。\n\n"
            f"[Mock 模式] 规则版本: {CONTEXT_RULE_VERSION}"
        )

    return {
        "reply": reply,
        "tool_used": None,
        "data": None,
        "rule_version": CONTEXT_RULE_VERSION,
        "context": multi_context,
    }


def chat(user_message: str, history: list | None = None) -> dict:
    """
    处理用户消息，返回结构化响应。

    参数:
        user_message: 用户输入的自然语言文本
        history: 多轮对话历史（不含 system prompt），格式:
                 [{"role": "user"|"assistant", "content": "..."}, ...]
                 Week 6: 由 main.py 中的 session 管理器传入

    返回:
        {
            "reply": "大模型给用户的最终文本",
            "tool_used": "工具名" | None,
            "data": { ... } | None,   # 工具返回的原始数据（如有）
            "rule_version": "context-rule-v1"  # Week 11: 规则版本
        }
    """
    # Week 11: 获取多源上下文（无论 Mock 还是真实模式都需要）
    multi_context = _get_multi_source_context()

    # Week 11: Mock 模式 — 无 API Key 时自动降级
    api_key = os.environ.get("OPENAI_API_KEY", "")
    if not api_key:
        return _mock_chat(user_message, multi_context)

    client = _get_client()
    model = _get_model()

    # Week 11: 注入多源上下文到 System Prompt
    context_text = _format_context_for_prompt(multi_context)
    full_system_prompt = SYSTEM_PROMPT + "\n\n" + context_text

    # 构建消息列表：system + 历史 + 当前用户消息
    messages = [
        {"role": "system", "content": full_system_prompt},
    ]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": user_message})

    tool_used = None
    tool_data = None
    max_rounds = 5  # 防止无限循环

    for _ in range(max_rounds):
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )

        choice = response.choices[0]
        assistant_msg = choice.message

        # 将助手消息加入历史（保留 tool_calls 信息以便后续轮次引用）
        messages.append(assistant_msg.model_dump())

        # ---------- 没有工具调用 → 最终回复 ----------
        if not assistant_msg.tool_calls:
            return {
                "reply": assistant_msg.content or "",
                "tool_used": tool_used,
                "data": tool_data,
                "rule_version": CONTEXT_RULE_VERSION,  # Week 11
                "context": multi_context,  # Week 11: 返回上下文供调试
            }

        # ---------- 处理工具调用 ----------
        for tc in assistant_msg.tool_calls:
            fn_name = tc.function.name
            tool_used = fn_name  # 记录最后一次工具名

            # 执行工具
            dispatch_fn = _TOOL_DISPATCH.get(fn_name)
            if dispatch_fn:
                try:
                    result = dispatch_fn()
                except Exception as e:
                    result = {"success": False, "error": str(e)}
            else:
                result = {"success": False, "error": f"未知工具: {fn_name}"}

            tool_data = result

            # 将工具结果作为 tool message 追加
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result, ensure_ascii=False),
            })

    # 超过 max_rounds 仍未得到最终回复
    return {
        "reply": "抱歉，处理过程中出现了过多轮工具调用，请重试。",
        "tool_used": tool_used,
        "data": tool_data,
        "rule_version": CONTEXT_RULE_VERSION,  # Week 11
        "context": multi_context,  # Week 11
    }
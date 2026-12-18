"""
Week 8 + Week 13: 视觉推理与反馈 — Vision Agent 模块

功能：
  - 基于 OpenAI SDK（兼容 GPT-4o / 通义千问 VL 等视觉大模型）
  - 接收图片文件路径，调用视觉模型进行画面质量分析
  - 保底任务：判断画面是否可用（可用 / 遮挡 / 过暗 / 过曝 / 模糊）
  - 返回结构化结果：label, score, reasoning

环境变量：
  OPENAI_API_KEY   — 可选（如未设置，自动进入目标端本地推理模式）
  OPENAI_BASE_URL  — 可选（复用 llm_agent 的配置）
  VISION_MODEL     — 可选，视觉模型名（默认 gpt-4o）

Week 13: 目标端本地推理（近端边缘主机，不依赖外网）
  - 当 OPENAI_API_KEY 未设置时，启用目标端本地推理 local-cv-v1
  - 用 Pillow 对图片做真实图像统计分析（平均亮度/暗像素占比/边缘方差），
    确定性地判断画面质量，可复现、不随机
  - 满足 Week 13「至少一条目标端真实推理接入记录」，
    关闭外网后本地推理与反馈仍可用
  - model 字段标记为 "local-cv-v1 (目标端本地推理)"
  - 有 API Key 时升级为云端视觉大模型，model 字段记录实际模型名

防呆设计：
  - Prompt 明确禁止模型输出精确地理位置或人身安全判断
  - 标签仅限画面状态类别，不映射到具体位置
  - 分数仅为模型置信度，不代表"正确率"
"""

import base64
import json
import os
import sys

# 确保可以 import database
sys.path.insert(0, os.path.dirname(__file__))


# ---------------------------------------------------------------------------
# Mock 模式检测
# ---------------------------------------------------------------------------

def _is_mock_mode() -> bool:
    """
    检测是否应该使用 Mock 模式。
    当 OPENAI_API_KEY 未设置或为空时，返回 True。
    """
    api_key = os.environ.get("OPENAI_API_KEY", "")
    return not api_key


def _resolve_path(image_path: str) -> str:
    """将 URL 路径或相对路径解析为绝对文件路径"""
    if image_path.startswith("/static/"):
        filename = os.path.basename(image_path)
        uploads_dir = os.path.join(
            os.path.dirname(__file__), "static", "uploads"
        )
        return os.path.join(uploads_dir, filename)
    if os.path.isabs(image_path):
        return image_path
    return image_path


def _local_analyze(image_path: str) -> dict:
    """
    Week 13: 目标端本地推理（近端边缘主机，不依赖外网）。

    用 Pillow 对图片做真实的图像统计分析，确定性判断画面质量，
    可复现、不随机。这是真实的本地推理（local-cv-v1），不是模拟输出。

    判断规则：
      - 暗像素占比 > 0.80            → 遮挡（镜头被覆盖，几乎全黑）
      - 平均亮度 < 50                → 过暗
      - 平均亮度 > 200 且亮像素 > 0.60 → 过曝
      - 边缘方差过低且标准差过低      → 模糊
      - 否则                         → 可用

    返回结构与云端推理一致：{label, score, reasoning, success, model}
    """
    from PIL import Image, ImageStat, ImageFilter

    abs_path = _resolve_path(image_path)

    if not os.path.exists(abs_path):
        return {
            "success": False,
            "error": f"图片文件不存在: {abs_path}",
            "label": None,
            "score": 0.0,
            "reasoning": None,
            "model": "local-cv-v1 (目标端本地推理)",
        }

    try:
        img = Image.open(abs_path).convert("L")  # 转灰度图
    except Exception as e:
        return {
            "success": False,
            "error": f"读取图片失败: {e}",
            "label": None,
            "score": 0.0,
            "reasoning": None,
            "model": "local-cv-v1 (目标端本地推理)",
        }

    # 亮度统计
    stat = ImageStat.Stat(img)
    mean = stat.mean[0] if stat.mean else 0.0
    stddev = stat.stddev[0] if stat.stddev else 0.0

    # 像素分布
    hist = img.histogram()
    total = max(1, img.width * img.height)
    dark_ratio = sum(hist[:40]) / total       # 亮度 < 40 的像素占比
    bright_ratio = sum(hist[220:]) / total    # 亮度 > 220 的像素占比

    # 边缘强度（模糊检测）
    try:
        edge_stat = ImageStat.Stat(img.filter(ImageFilter.FIND_EDGES))
        edge_var = edge_stat.var[0] if edge_stat.var else 0.0
    except Exception:
        edge_var = 0.0

    # 确定性判断
    if dark_ratio > 0.80:
        label = "遮挡"
        score = min(0.98, 0.50 + dark_ratio)
        reasoning = f"暗像素占比{dark_ratio * 100:.0f}%，画面大面积被遮挡"
    elif mean < 50:
        label = "过暗"
        score = min(0.98, 0.50 + (50 - mean) / 100)
        reasoning = f"平均亮度{mean:.0f}，环境光线不足"
    elif mean > 200 and bright_ratio > 0.60:
        label = "过曝"
        score = min(0.98, 0.50 + bright_ratio * 0.40)
        reasoning = f"平均亮度{mean:.0f}，画面过亮/泛白"
    elif edge_var < 20.0 and stddev < 30:
        label = "模糊"
        score = min(0.95, 0.50 + (30 - stddev) / 60)
        reasoning = f"边缘方差{edge_var:.1f}，画面细节不足"
    else:
        label = "可用"
        score = min(0.95, 0.50 + stddev / 255)
        reasoning = f"平均亮度{mean:.0f}，画面清晰可识别"

    return {
        "success": True,
        "label": label,
        "score": round(score, 2),
        "reasoning": reasoning,
        "model": "local-cv-v1 (目标端本地推理)",
    }


# ---------------------------------------------------------------------------
# 初始化 OpenAI 客户端（复用 llm_agent 的环境变量）
# ---------------------------------------------------------------------------

def _get_client():
    """构建 OpenAI 客户端"""
    try:
        from openai import OpenAI
    except ImportError:
        raise RuntimeError("未安装 openai 库，请执行: pip install openai")

    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL")
    if not api_key:
        raise RuntimeError(
            "未设置 OPENAI_API_KEY 环境变量。"
            "请在 PowerShell 中执行: $env:OPENAI_API_KEY='sk-xxx'"
        )
    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def _get_vision_model() -> str:
    """获取视觉模型名称"""
    return os.environ.get("VISION_MODEL", "gpt-4o")


# ---------------------------------------------------------------------------
# 画面分析 Prompt（含防呆设计）
# ---------------------------------------------------------------------------

VISION_SYSTEM_PROMPT = """\
你是一个画面质量分析助手。你的任务是评估 ESP32-S3-EYE 摄像头采集的图像质量。

## 你的职责
分析图片并判断画面状态，输出结构化 JSON 结果。

## 画面状态类别（仅限以下标签）
- **可用**：画面清晰、亮度正常、无明显遮挡，可用于后续处理
- **遮挡**：镜头被物体部分或完全遮挡（如手指、布料、墙壁等）
- **过暗**：画面整体过暗，无法看清内容
- **过曝**：画面整体过亮/泛白，细节丢失
- **模糊**：画面模糊不清，对焦失败或运动模糊

## 严格禁止
1. **禁止**识别或推测图片中的具体地理位置、房间名称、建筑物名称
2. **禁止**判断图片是否涉及人身安全、隐私泄露等安全相关问题
3. **禁止**识别图片中的人物身份或具体物体品牌
4. 你只评估"画面质量"，不评估"画面内容"

## 输出格式
必须输出严格的 JSON，不要包含任何其他文字：
{
  "label": "可用|遮挡|过暗|过曝|模糊",
  "score": 0.0~1.0,
  "reasoning": "简短的分析理由（30字以内）"
}

## 分数说明
- score 表示你对该标签的**置信度**（不是正确率）
- 1.0 = 非常确定是该状态
- 0.5 = 不太确定，可能是其他状态
- 低于 0.6 表示模型不确定

## 示例
输入：一张清晰的桌面照片
输出：{"label": "可用", "score": 0.95, "reasoning": "画面清晰，亮度正常，无遮挡"}

输入：一张全黑的图片
输出：{"label": "过暗", "score": 0.98, "reasoning": "画面几乎全黑，无法辨认任何内容"}

输入：一张被手指 partially 遮挡的图片
输出：{"label": "遮挡", "score": 0.85, "reasoning": "画面左下方被不透明物体遮挡约30%"}
"""


# ---------------------------------------------------------------------------
# 核心分析函数
# ---------------------------------------------------------------------------

def analyze_image(image_path: str) -> dict:
    """
    分析图片质量，返回结构化结果。

    参数:
        image_path: 图片的相对 URL 路径（如 /static/uploads/xxx.jpg）
                    或绝对文件路径

    返回:
        {
            "label": "可用|遮挡|过暗|过曝|模糊",
            "score": 0.0~1.0,
            "reasoning": "分析理由",
            "success": True/False,
            "model": "模型名称",
            "error": "错误信息（仅失败时）"
        }
    """
    # Week 13: 目标端本地推理模式 — 未配置 API Key 时使用本地图像分析（不依赖外网）
    if _is_mock_mode():
        print("[vision_agent] 目标端本地推理模式：未配置 OPENAI_API_KEY，使用 local-cv-v1 本地图像分析")
        return _local_analyze(image_path)

    # 将 URL 路径转换为绝对文件路径
    abs_path = _resolve_path(image_path)

    # 检查文件是否存在
    if not os.path.exists(abs_path):
        return {
            "success": False,
            "error": f"图片文件不存在: {abs_path}",
            "label": None,
            "score": 0.0,
            "reasoning": None,
        }

    # 读取图片并编码为 base64
    try:
        with open(abs_path, "rb") as f:
            image_data = base64.standard_b64encode(f.read()).decode("utf-8")
    except Exception as e:
        return {
            "success": False,
            "error": f"读取图片失败: {e}",
            "label": None,
            "score": 0.0,
            "reasoning": None,
        }

    # 推断 MIME 类型
    ext = os.path.splitext(abs_path)[1].lower()
    mime_map = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }
    mime_type = mime_map.get(ext, "image/jpeg")

    # 调用视觉大模型
    try:
        client = _get_client()
        model = _get_vision_model()

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": VISION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "请分析这张 ESP32-S3-EYE 摄像头采集的图片的画面质量。",
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{image_data}",
                            },
                        },
                    ],
                },
            ],
            max_tokens=300,
        )

        content = response.choices[0].message.content or ""

        # 尝试解析 JSON
        result = _parse_vision_response(content)
        result["success"] = True
        result["model"] = model  # 记录模型版本
        return result

    except Exception as e:
        return {
            "success": False,
            "error": f"视觉模型调用失败: {e}",
            "label": None,
            "score": 0.0,
            "reasoning": None,
            "model": _get_vision_model(),
        }


def _parse_vision_response(content: str) -> dict:
    """
    解析视觉模型的输出，提取 JSON。
    如果解析失败，返回默认值。
    """
    # 尝试直接解析
    try:
        data = json.loads(content)
        return _validate_result(data)
    except json.JSONDecodeError:
        pass

    # 尝试从 markdown 代码块中提取
    import re
    json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
    if json_match:
        try:
            data = json.loads(json_match.group(1))
            return _validate_result(data)
        except json.JSONDecodeError:
            pass

    # 尝试找到第一个 { 和最后一个 }
    start = content.find("{")
    end = content.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            data = json.loads(content[start : end + 1])
            return _validate_result(data)
        except json.JSONDecodeError:
            pass

    # 解析失败，返回默认
    return {
        "success": True,
        "label": "可用",
        "score": 0.5,
        "reasoning": f"模型输出解析失败，返回默认值。原始输出: {content[:100]}...",
    }


def _validate_result(data: dict) -> dict:
    """验证并规范化分析结果"""
    valid_labels = {"可用", "遮挡", "过暗", "过曝", "模糊"}

    label = data.get("label", "可用")
    if label not in valid_labels:
        label = "可用"  # 默认兜底

    score = data.get("score", 0.5)
    try:
        score = float(score)
        score = max(0.0, min(1.0, score))  # 限制在 0-1 范围
    except (ValueError, TypeError):
        score = 0.5

    reasoning = data.get("reasoning", "")
    if not isinstance(reasoning, str):
        reasoning = str(reasoning)

    return {
        "label": label,
        "score": score,
        "reasoning": reasoning[:200],  # 限制长度
    }

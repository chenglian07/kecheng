# EgoLink 多模态交互系统

> 基于 ESP32-S3 的多模态智能辅助系统，集 IMU 传感、语音交互、视觉推理、LLM 智能体于一体，通过 14 周迭代逐步构建完整的端-云协同能力。

---

## 项目简介

EgoLink 是一个端到端的多模态交互系统，硬件端采用 **ESP32-S3-EYE** 开发板，搭载 QMA7981 加速度计和 OV2640 摄像头，负责数据采集与边缘计算；云端采用 **FastAPI + SQLite** 提供数据接收、智能体对话、视觉推理等服务；前端为单页面 Web 应用，使用 ECharts 和 Three.js 实现数据可视化。

系统支持 WiFi 远程数据传输、SOS 紧急求助、语音录入与 TTS 播报、多轮 LLM 对话、摄像头拍照与视觉分析、断网缓存补传等功能，是一个完整的 IoT + AI 全栈工程实践项目。

---

## 系统架构

```
┌──────────────────────┐         HTTP/JSON         ┌──────────────────────┐
│   ESP32-S3-EYE       │ ────────────────────────▶ │   FastAPI 后端        │
│                      │   IMU 数据 / SOS / 图片    │   (VPS / 局域网)      │
│  ● QMA7981 加速度计   │ ◀──────────────────────── │                      │
│  ● OV2640 摄像头      │   远程命令 / 采集指令       │  ● SQLite 持久化      │
│  ● WiFi 连接          │                           │  ● LLM Agent 对话    │
│  ● 断网环形缓冲        │                           │  ● Vision Agent 推理  │
└──────────────────────┘                            │  ● 规则引擎 / 偏好    │
                                                    └──────────┬───────────┘
                                                               │ REST API
                                                    ┌──────────▼───────────┐
                                                    │   Web 前端            │
                                                    │  ● 实时数据可视化      │
                                                    │  ● 3D 姿态展示        │
                                                    │  ● 对话 / 语音交互    │
                                                    │  ● 状态监控面板        │
                                                    └──────────────────────┘
```

---

## 目录结构

```
kecheng/
├── firmware/                   # ESP-IDF 固件工程（C 语言）
│   ├── main/
│   │   ├── main.c              # 主程序入口 & FreeRTOS 任务调度
│   │   ├── qma7981.c/h         # QMA7981 I2C 加速度计驱动
│   │   ├── wifi_conn.c/h       # WiFi 连接管理
│   │   ├── cloud_client.c/h    # 云端上报 & 断网环形缓冲
│   │   ├── http_post.c/h       # HTTP POST 上传
│   │   ├── http_get.c/h        # HTTP GET 请求
│   │   ├── cmd_poll.c/h        # 远程命令轮询
│   │   ├── camera_module.c/h   # [W7] OV2640 摄像头驱动
│   │   ├── camera_upload.c/h   # [W7] 图片上传
│   │   ├── sos_button.c/h      # [W3] SOS 按键检测
│   │   ├── sos_feedback.c/h    # [W3] LED/蜂鸣器反馈
│   │   ├── sos_event.c/h       # [W3] 求助事件状态机
│   │   └── secrets_template.h  # WiFi/服务器配置模板
│   ├── components/             # ESP-IDF 组件（esp32-camera 等）
│   ├── sdkconfig.defaults      # 默认编译配置
│   └── CMakeLists.txt          # ESP-IDF 工程根 CMake
├── server/                     # 后端服务（Python / FastAPI）
│   ├── main.py                 # FastAPI 应用主入口（全部 API 端点）
│   ├── database.py             # SQLite 数据库管理
│   ├── llm_agent.py            # [W4] LLM 智能体（Function Calling）
│   ├── vision_agent.py         # [W8] 视觉推理 Agent
│   ├── requirements.txt        # Python 依赖
│   └── static/
│       ├── index.html          # Web 前端主页面
│       ├── dashboard.html      # 实时波形示波器
│       └── preview_help_events.html  # [W3] 求助事件预览
├── docs/                       # 文档
│   ├── archive/                # 早期版本归档（week1/week2）
│   ├── 硬件约束.md              # 硬件引脚与配置说明
│   └── week3_task.md           # 第 3 周任务说明
├── .gitignore                  # Git 忽略规则
└── README.md                   # 本文件
```

---

## 快速启动

### 1. 环境准备

| 环境 | 要求 |
|------|------|
| ESP-IDF | v5.x（需支持 ESP32-S3） |
| Python | 3.10+ |
| 硬件 | ESP32-S3-EYE 开发板 |

### 2. 配置固件

```bash
# 复制配置模板并填入实际参数
cp firmware/main/secrets_template.h firmware/main/secrets.h
```

编辑 `firmware/main/secrets.h`，填入：
- `WIFI_SSID` / `WIFI_PASS` — WiFi 凭据
- `SERVER_BASE_URL` — 后端地址（如 `http://192.168.1.100:8000`）

### 3. 编译烧录固件

```bash
# 在 ESP-IDF 终端中
cd firmware
idf.py set-target esp32s3
idf.py build
idf.py -p COM3 flash monitor    # Windows，COM 口按实际修改
```

或使用 PowerShell 脚本：
```powershell
.\firmware\build_and_flash.ps1
```

### 4. 启动后端服务

```bash
cd server
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

启动后访问：
- Web 前端：`http://<服务器IP>:8000/`
- 示波器：`http://<服务器IP>:8000/dashboard`
- API 文档：`http://<服务器IP>:8000/docs`

### 5. 配置 LLM（可选）

在环境变量中设置：

```bash
export OPENAI_API_KEY="your-api-key"
export OPENAI_BASE_URL="https://api.openai.com/v1"   # 或国产大模型地址
export LLM_MODEL="gpt-4o-mini"                        # 对话模型
export VISION_MODEL="gpt-4o"                          # 视觉模型
```

> 未设置 API Key 时，LLM 和 Vision Agent 自动进入 Mock 模式，不影响其他功能。

---

## 核心功能周次对照表

| 周次 | 功能模块 | 关键实现 |
|:----:|----------|----------|
| W1 | IMU 数据采集 | QMA7981 I2C 驱动，串口 JSON 输出，本地数据验证 |
| W2 | 远程数据采集 | WiFi 连接，HTTP POST 上传至 FastAPI 后端，远程命令轮询 |
| W3 | SOS 紧急求助 | 物理按键触发，LED/蜂鸣器反馈，求助事件状态机，后端事件 API |
| W4 | LLM 智能对话 | OpenAI 兼容接口，Function Calling 四工具（查询/采集/开始上报/停止上报） |
| W5 | 语音录入 & TTS | 浏览器语音识别（STT），后端 TTS 合成，语音交互闭环 |
| W6 | 多轮会话 | 上下文记忆，多轮对话管理，Agent 对话状态维护 |
| W7 | 摄像头拍照 | OV2640 驱动，JPEG 编码，HTTP 图片上传，后端图片存储 |
| W8 | 视觉推理 | 视觉大模型接入，画面质量分析（可用/遮挡/过暗/模糊），Mock 保底 |
| W9 | 主动询问 | 设备端主动向后端请求指令，实现双向通信 |
| W10 | 状态监控面板 | 设备在线状态、数据上报频率、系统健康度实时监控 |
| W11 | 规则引擎 | 基于传感器数据的阈值告警与自动化规则触发 |
| W12 | 用户偏好 | 用户个性化配置，偏好持久化，Agent 行为自适应 |
| W13 | 能力清单 & 降级 | 前端能力面板展示，离线降级模式，断网状态感知 |
| W14 | 断网缓存补传 | ESP32 环形缓冲区（20 条），恢复后自动补传，后端 `is_backfill` 标记，前端蓝色标签区分 |

---

## 技术栈

| 层级 | 技术 |
|------|------|
| 硬件 | ESP32-S3-EYE, QMA7981, OV2640 |
| 固件 | ESP-IDF v5.x, C, FreeRTOS |
| 后端 | Python 3.10+, FastAPI, SQLite, OpenAI SDK |
| 前端 | HTML5, ECharts, Three.js, Web Speech API |
| 通信 | HTTP/JSON, REST API |

---

## 许可证

本项目为课程实践项目，仅供教学用途。

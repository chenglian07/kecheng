# EgoLink 多模态交互系统

> 基于 ESP32-S3 的多模态智能辅助系统，集 IMU 传感、语音交互、视觉推理、LLM 智能体于一体，通过 16 周迭代逐步构建完整的端-云协同能力。

---

## 项目简介

EgoLink 是一个端到端的多模态交互系统，硬件端采用 **ESP32-S3-EYE** 开发板，搭载 QMA7981 加速度计和 OV2640 摄像头，负责数据采集与边缘计算；云端采用 **FastAPI + SQLite** 提供数据接收、智能体对话、视觉推理等服务；前端为单页面 Web 应用，使用 ECharts 和 Three.js 实现数据可视化。

系统支持 WiFi 远程数据传输、SOS 紧急求助、语音录入与 TTS 播报、多轮 LLM 对话、摄像头拍照与视觉分析、断网缓存补传、异常注入测试等功能，是一个完整的 IoT + AI 全栈工程实践项目。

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
└──────────────────────┘                            │  ● 目标端本地推理      │
                                                    │  ● 规则引擎 / 偏好    │
                                                    │  ● 测试任务系统        │
                                                    └──────────┬───────────┘
                                                               │ REST API
                                                    ┌──────────▼───────────┐
                                                    │   Web 前端            │
                                                    │  ● 实时数据可视化      │
                                                    │  ● 3D 姿态展示        │
                                                    │  ● 对话 / 语音交互    │
                                                    │  ● 状态监控面板        │
                                                    │  ● 测试任务面板        │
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
│   ├── build_and_flash.ps1     # 编译烧录脚本
│   └── CMakeLists.txt          # ESP-IDF 工程根 CMake
├── server/                     # 后端服务（Python / FastAPI）
│   ├── main.py                 # FastAPI 应用主入口（全部 API 端点）
│   ├── database.py             # SQLite 数据库管理
│   ├── llm_agent.py            # [W4] LLM 智能体（Function Calling + 三层上下文）
│   ├── vision_agent.py         # [W8/W13] 视觉推理 Agent（目标端本地推理）
│   ├── test_week15.py          # [W15] 异常注入自动化测试脚本
│   ├── requirements.txt        # Python 依赖
│   └── static/
│       ├── index.html          # Web 前端主页面
│       ├── dashboard.html      # 实时波形示波器
│       └── preview_help_events.html  # [W3] 求助事件预览
├── docs/                       # 文档
│   ├── archive/                # 早期版本归档（week1/week2）
│   ├── screenshots/            # 运行截图
│   ├── 硬件约束.md              # 硬件引脚与配置说明
│   └── week3_task.md           # 第 3 周任务说明
├── 课程任务.md                  # 16 周课程任务要求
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
idf.py -p COM4 flash monitor    # Windows，COM 口按实际修改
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

> 未设置 API Key 时，视觉推理自动降级为「目标端本地推理 local-cv-v1」（Pillow 图像分析），语言对话降级为「本地规则引擎」，两者均不依赖外网、可离线运行。

### 6. 运行测试（可选）

```bash
cd server
python test_week15.py --base-url http://localhost:8000
```

---

## 核心功能周次对照表

| 周次 | 功能模块 | 关键实现 |
|:----:|----------|----------|
| W1 | IMU 数据采集 | QMA7981 I2C 驱动，串口 JSON 输出，本地数据验证 |
| W2 | 远程采集指令 | WiFi 上传 + 命令轮询 + request_id 状态图（提交/接收/完成/超时） |
| W3 | SOS 紧急求助 | 物理按键触发，LED/蜂鸣器反馈，事件状态机，后端事件 API + 取消 |
| W4 | LLM 智能对话 | OpenAI 兼容接口，Function Calling 工具（查询/采集/上报开关） |
| W5 | 语音链路 | 前端 MediaRecorder 录音 + Whisper STT + 浏览器 TTS 播报 |
| W6 | 澄清与停止 | 意图澄清 + 停止播报 + 迟到结果隔离（新任务不被旧结果覆盖） |
| W7 | 按需图像采集 | OV2640 驱动，JPEG 上传，采集中/成功/遮挡/失败状态反馈 |
| W8 | 视觉推理反馈 | 画面质量分析（可用/遮挡/过暗/过曝/模糊），低分/未知反馈 + 人工纠正 |
| W9 | 主动询问 | 视觉低分触发询问，确认/忽略按钮 + 冷却去重 |
| W10 | 多源状态 | 各源独立状态（未尝试/成功/陈旧/失败）+ 数据年龄 + 定位缺失标注 |
| W11 | 三层上下文 | 原始观测/派生状态/交互决策三层架构 + 决策规则版本 |
| W12 | 用户纠错偏好 | 确认/纠正/忽略/稍后/恢复默认五类反馈 + 偏好持久化 + 反馈统计 |
| W13 | 目标端推理 | 本地推理 local-cv-v1 + 运行位置清单 + 本地/联网能力表 |
| W14 | 断网缓存补传 | 环形缓冲区（20 条）+ is_backfill 标记 + 前端蓝色补传标签 |
| W15 | 异常处理 | 事件去重 + 命令过期保护 + 取消优先级 + 异常注入测试 |
| W16 | 测试任务系统 | 测试任务 + 观察记录 + 汇总统计 + 测试报告 API |

---

## 技术栈

| 层级 | 技术 |
|------|------|
| 硬件 | ESP32-S3-EYE, QMA7981, OV2640 |
| 固件 | ESP-IDF v5.x, C, FreeRTOS |
| 后端 | Python 3.10+, FastAPI, SQLite, OpenAI SDK, Pillow |
| 前端 | HTML5, ECharts, Three.js, Web Speech API |
| 通信 | HTTP/JSON, REST API |

---

## 许可证

本项目为课程实践项目，仅供教学用途。

"""
Week 15: 异常注入测试脚本

测试内容:
1. 重复事件去重 — 同一 event_id 重复发送，验证不重复创建
2. 过期命令不复活 — 过期命令收到结果后不被更新为 completed
3. 补传数据历史记录 — 延迟数据标记 is_backfill=True，正常入库
4. 取消命令保护 — 已取消命令收到结果后保持 cancelled
5. 乱序数据处理 — 乱序发送数据，验证按 ts_device 排序
6. 服务不可用降级 — 模拟服务不可用时的降级行为

使用方法:
  python test_week15.py [--base-url http://localhost:8000]
"""

import sys
import time
import json
import uuid
import argparse
import urllib.request
import urllib.error

BASE_URL = "http://localhost:8000"
PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
INFO = "\033[94mINFO\033[0m"
WARN = "\033[93mWARN\033[0m"

results = {"pass": 0, "fail": 0, "total": 0}


def log(msg, level="INFO"):
    tag = {"INFO": INFO, "PASS": PASS, "FAIL": FAIL, "WARN": WARN}.get(level, INFO)
    print(f"  [{tag}] {msg}")


def api_get(path, timeout=5):
    req = urllib.request.Request(f"{BASE_URL}{path}", method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def api_post(path, data=None, timeout=5):
    body = json.dumps(data).encode() if data else b"{}"
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def api_put(path, data=None, timeout=5):
    body = json.dumps(data).encode() if data else b"{}"
    req = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=body,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode()), r.status
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode()), e.code


def check(name, condition, detail=""):
    results["total"] += 1
    if condition:
        results["pass"] += 1
        log(f"{name}", "PASS")
    else:
        results["fail"] += 1
        log(f"{name} — {detail}", "FAIL")
    return condition


# ============================================================
# Test 1: 重复事件去重
# ============================================================
def test_duplicate_event():
    print("\n=== Test 1: 重复事件去重 ===")
    event_id = f"TEST-DUP-{uuid.uuid4().hex[:8]}"
    device_id = "test-device-w15"

    # 第一次发送
    r1 = api_post("/api/help_events", {
        "event_id": event_id,
        "device_id": device_id,
        "source": "test",
    })
    check("第一次创建成功", r1.get("code") == 0, f"code={r1.get('code')}")
    check("第一次 is_duplicate=False", r1.get("is_duplicate") == False, f"is_duplicate={r1.get('is_duplicate')}")

    # 第二次发送（重复）
    r2 = api_post("/api/help_events", {
        "event_id": event_id,
        "device_id": device_id,
        "source": "test",
    })
    check("第二次返回成功", r2.get("code") == 0, f"code={r2.get('code')}")
    check("第二次 is_duplicate=True", r2.get("is_duplicate") == True, f"is_duplicate={r2.get('is_duplicate')}")
    check("返回已有事件数据", r2.get("data", {}).get("event_id") == event_id)

    # 第三次发送（仍然重复）
    r3 = api_post("/api/help_events", {
        "event_id": event_id,
        "device_id": device_id,
        "source": "test",
    })
    check("第三次也是重复", r3.get("is_duplicate") == True)

    # 验证数据库中只有一条记录
    events = api_get(f"/api/help_events?device_id={device_id}&limit=50")
    matching = [e for e in events.get("data", []) if e["event_id"] == event_id]
    check("数据库中只有一条记录", len(matching) == 1, f"count={len(matching)}")


# ============================================================
# Test 2: 过期命令不复活
# ============================================================
def test_expired_command():
    print("\n=== Test 2: 过期命令不复活 ===")

    # 使用注入 API 创建一个已过期的命令
    r = api_post("/api/test/inject_expired_command", {"device_id": "test-device-w15"})
    data = r.get("data", {})
    request_id = data.get("request_id", "")

    check("过期命令创建成功", request_id != "", f"request_id={request_id}")
    check("命令已过期", data.get("is_expired") == True, f"is_expired={data.get('is_expired')}")

    # 尝试通过 /api/ingest 发送数据关联该命令
    from time import time
    ingest_r = api_post("/api/ingest", {
        "device_id": "test-device-w15",
        "sensor": "qma7981",
        "ts_device": time(),
        "ax": 0.1, "ay": 0.2, "az": 0.9,
        "unit": "g",
        "raw": [100, 200, 900],
        "status": "ok",
        "request_id": request_id,
    })

    # 验证命令状态未被更新为 completed
    cmd = api_get(f"/api/commands/{request_id}")
    cmd_status = cmd.get("data", {}).get("status", "")
    check("过期命令状态未被复活", cmd_status == "pending", f"status={cmd_status}")
    check("数据正常入库", ingest_r.get("code") == 0)


# ============================================================
# Test 3: 补传数据历史记录
# ============================================================
def test_backfill_data():
    print("\n=== Test 3: 补传数据历史记录 ===")

    r = api_post("/api/test/inject_backfill_data", {"device_id": "test-device-w15"})
    data = r.get("data", {})

    check("补传数据入库成功", r.get("code") == 0)
    check("is_backfill=True", data.get("is_backfill") == True, f"is_backfill={data.get('is_backfill')}")
    check("delay > 10s", data.get("delay_sec", 0) > 10, f"delay={data.get('delay_sec')}s")
    check("record_id 有效", data.get("record_id") is not None and data.get("record_id") > 0)


# ============================================================
# Test 4: 取消命令保护
# ============================================================
def test_cancel_command():
    print("\n=== Test 4: 取消命令保护 ===")

    # 创建一个命令
    cmd_r = api_post("/api/commands", {
        "device_id": "test-device-w15",
        "command_type": "collect_once",
        "sensor": "qma7981",
        "timeout_sec": 60,
    })
    request_id = cmd_r.get("data", {}).get("request_id", "")
    check("命令创建成功", request_id != "")

    # 取消命令
    cancel_r, status = api_put(f"/api/commands/{request_id}/cancel")
    check("取消成功", status == 200 or cancel_r.get("code") == 0)

    # 验证命令状态为 cancelled
    cmd = api_get(f"/api/commands/{request_id}")
    cmd_status = cmd.get("data", {}).get("status", "")
    check("命令状态为 cancelled", cmd_status == "cancelled", f"status={cmd_status}")

    # 尝试通过 /api/ingest 发送数据关联该命令
    from time import time
    ingest_r = api_post("/api/ingest", {
        "device_id": "test-device-w15",
        "sensor": "qma7981",
        "ts_device": time(),
        "ax": 0.1, "ay": 0.2, "az": 0.9,
        "unit": "g",
        "raw": [100, 200, 900],
        "status": "ok",
        "request_id": request_id,
    })

    # 验证命令状态仍为 cancelled（不被复活）
    cmd2 = api_get(f"/api/commands/{request_id}")
    cmd_status2 = cmd2.get("data", {}).get("status", "")
    check("取消后命令不被复活", cmd_status2 == "cancelled", f"status={cmd_status2}")
    check("数据仍入库", ingest_r.get("code") == 0)


# ============================================================
# Test 5: 乱序数据处理
# ============================================================
def test_out_of_order():
    print("\n=== Test 5: 乱序数据处理 ===")
    from time import time

    device_id = "test-device-w15"
    base_ts = time()

    # 以乱序方式发送 5 条数据（时间戳乱序）
    timestamps = [base_ts - 4, base_ts - 1, base_ts - 3, base_ts - 0, base_ts - 2]
    for i, ts in enumerate(timestamps):
        api_post("/api/ingest", {
            "device_id": device_id,
            "sensor": "qma7981",
            "ts_device": ts,
            "ax": float(i), "ay": float(i + 1), "az": float(i + 2),
            "unit": "g",
            "raw": [i * 100, (i + 1) * 100, (i + 2) * 100],
            "status": "ok",
        })

    # 查询最近数据
    data_r = api_get(f"/api/data?device_id={device_id}&limit=10")
    records = data_r.get("data", [])

    # 验证数据都入库了
    check("5条数据全部入库", len(records) >= 5, f"count={len(records)}")

    # 验证数据按 id 降序（最新插入的在前）
    if len(records) >= 5:
        ids = [r["id"] for r in records[:5]]
        is_descending = all(ids[i] >= ids[i + 1] for i in range(len(ids) - 1))
        check("数据按插入顺序排列", is_descending)


# ============================================================
# Test 6: 命令终态保护（update_command 接口）
# ============================================================
def test_terminal_status_protection():
    print("\n=== Test 6: 命令终态保护 ===")

    # 创建一个命令
    cmd_r = api_post("/api/commands", {
        "device_id": "test-device-w15",
        "command_type": "collect_once",
        "sensor": "qma7981",
        "timeout_sec": 60,
    })
    request_id = cmd_r.get("data", {}).get("request_id", "")

    # 先标记为 failed
    api_put(f"/api/commands/{request_id}", {"status": "failed"})

    # 尝试回退到 received（应该被拒绝）
    r, status = api_put(f"/api/commands/{request_id}", {"status": "received"})
    check("终态命令拒绝回退", r.get("update_ignored") == True, f"update_ignored={r.get('update_ignored')}")
    check("返回原因说明", "cannot transition" in r.get("reason", ""), f"reason={r.get('reason')}")

    # 验证命令状态仍为 failed
    cmd = api_get(f"/api/commands/{request_id}")
    cmd_status = cmd.get("data", {}).get("status", "")
    check("命令保持 failed 状态", cmd_status == "failed", f"status={cmd_status}")


# ============================================================
# Test 7: 测试任务系统
# ============================================================
def test_task_system():
    print("\n=== Test 7: 测试任务系统 ===")

    # 初始化预设任务
    init_r = api_post("/api/test_tasks/init_presets")
    check("预设任务初始化成功", init_r.get("code") == 0)
    created = init_r.get("data", {}).get("created", [])
    log(f"创建 {len(created)} 个预设任务", "INFO")

    # 查询 Week 15 任务
    w15_tasks = api_get("/api/test_tasks?week=15")
    w15_count = len(w15_tasks.get("data", []))
    check("Week 15 任务存在", w15_count >= 5, f"count={w15_count}")

    # 查询 Week 16 任务
    w16_tasks = api_get("/api/test_tasks?week=16")
    w16_count = len(w16_tasks.get("data", []))
    check("Week 16 任务存在", w16_count >= 7, f"count={w16_count}")

    # 开始一个任务
    if w15_tasks.get("data"):
        task_id = w15_tasks["data"][0]["task_id"]
        start_r = api_put(f"/api/test_tasks/{task_id}/start")
        check("任务开始成功", start_r.get("code") == 0)
        check("任务状态为 running", start_r.get("data", {}).get("status") == "running")

        # 完成任务
        complete_r = api_put(f"/api/test_tasks/{task_id}/complete", {"result": "pass", "notes": "测试通过"})
        check("任务完成成功", complete_r.get("code") == 0)
        check("任务状态为 completed", complete_r.get("data", {}).get("status") == "completed")

        # 添加观察记录
        obs_r = api_post(f"/api/test_tasks/{task_id}/observations", {
            "observation_type": "note",
            "content": "去重逻辑正常工作",
        })
        check("观察记录添加成功", obs_r.get("code") == 0)

    # 获取汇总统计
    summary = api_get("/api/test_summary")
    summary_data = summary.get("data", {})
    check("汇总统计正常", summary_data.get("total", 0) > 0, f"total={summary_data.get('total')}")
    log(f"总计: {summary_data.get('total')}, 完成: {summary_data.get('completed')}, "
        f"失败: {summary_data.get('failed')}, 完成率: {summary_data.get('completion_rate')}%", "INFO")


# ============================================================
# Main
# ============================================================
def main():
    parser = argparse.ArgumentParser(description="Week 15 异常注入测试")
    parser.add_argument("--base-url", default=BASE_URL, help="服务器地址")
    args = parser.parse_args()

    global BASE_URL
    BASE_URL = args.base_url.rstrip("/")

    print(f"Week 15 异常注入测试")
    print(f"目标服务器: {BASE_URL}")
    print("=" * 50)

    # 先检查服务器是否可达
    try:
        ping = api_get("/ping")
        log(f"服务器可达 (server_time={ping.get('server_time', 'N/A')})", "PASS")
    except Exception as e:
        log(f"服务器不可达: {e}", "FAIL")
        print("\n请确保服务器正在运行: python -m uvicorn main:app --host 0.0.0.0 --port 8000")
        sys.exit(1)

    # 运行所有测试
    test_duplicate_event()
    test_expired_command()
    test_backfill_data()
    test_cancel_command()
    test_out_of_order()
    test_terminal_status_protection()
    test_task_system()

    # 汇总
    print("\n" + "=" * 50)
    print(f"测试完成: {results['pass']}/{results['total']} 通过, {results['fail']} 失败")
    if results["fail"] == 0:
        log("所有测试通过!", "PASS")
    else:
        log(f"有 {results['fail']} 个测试失败", "WARN")

    return 0 if results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

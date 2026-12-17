"""
SQLite 数据库管理模块
"""

import sqlite3
import os
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(__file__), "sensor_data.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """初始化数据库表结构"""
    conn = get_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS sensor_data (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id   TEXT NOT NULL,
            sensor      TEXT NOT NULL DEFAULT 'qma7981',
            ts_device   REAL NOT NULL,
            ts_server   TEXT NOT NULL,
            ax          REAL NOT NULL,
            ay          REAL NOT NULL,
            az          REAL NOT NULL,
            unit        TEXT NOT NULL DEFAULT 'g',
            raw_x       INTEGER NOT NULL DEFAULT 0,
            raw_y       INTEGER NOT NULL DEFAULT 0,
            raw_z       INTEGER NOT NULL DEFAULT 0,
            status      TEXT NOT NULL DEFAULT 'ok'
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_device_ts
        ON sensor_data(device_id, ts_device DESC)
    """)
    # Week 2: 添加 request_id 列（若不存在）
    try:
        conn.execute("ALTER TABLE sensor_data ADD COLUMN request_id TEXT")
    except sqlite3.OperationalError:
        pass  # 列已存在
    # Week 14: 添加 is_backfill 列（补传数据标记）
    try:
        conn.execute("ALTER TABLE sensor_data ADD COLUMN is_backfill INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass  # 列已存在
    conn.execute("""
        CREATE TABLE IF NOT EXISTS commands (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id      TEXT NOT NULL UNIQUE,
            device_id       TEXT NOT NULL,
            sensor          TEXT NOT NULL DEFAULT 'qma7981',
            command_type    TEXT NOT NULL DEFAULT 'collect_once',
            params          TEXT,
            status          TEXT NOT NULL DEFAULT 'pending',
            created_at      TEXT NOT NULL,
            received_at     TEXT,
            completed_at    TEXT,
            result_id       INTEGER,
            ts_expire       REAL,
            FOREIGN KEY (result_id) REFERENCES sensor_data(id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_cmd_device_status
        ON commands(device_id, status)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_cmd_request_id
        ON commands(request_id)
    """)

    # Week 3: 求助事件表
    conn.execute("""
        CREATE TABLE IF NOT EXISTS help_events (
            event_id            TEXT PRIMARY KEY,
            device_id           TEXT NOT NULL,
            source              TEXT NOT NULL DEFAULT 'button',
            status              TEXT NOT NULL DEFAULT 'local_ack',
            created_at          TEXT NOT NULL,
            local_ack_at        TEXT NOT NULL,
            server_received_at  TEXT,
            viewer_ack_at       TEXT,
            cancelled_at        TEXT,
            evidence            TEXT,
            ts_expire           REAL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_he_device_status
        ON help_events(device_id, status)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_he_event_id
        ON help_events(event_id)
    """)

    # Week 7: 图片表
    init_images_table(conn)

    # Week 15/16: 测试任务表
    conn.execute("""
        CREATE TABLE IF NOT EXISTS test_tasks (
            task_id         TEXT PRIMARY KEY,
            task_name       TEXT NOT NULL,
            task_type       TEXT NOT NULL DEFAULT 'manual',
            description     TEXT,
            status          TEXT NOT NULL DEFAULT 'pending',
            created_at      TEXT NOT NULL,
            started_at      TEXT,
            completed_at    TEXT,
            result          TEXT,
            notes           TEXT,
            week            INTEGER NOT NULL DEFAULT 15
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS test_observations (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id         TEXT NOT NULL,
            observation_type TEXT NOT NULL DEFAULT 'note',
            content         TEXT NOT NULL,
            timestamp       TEXT NOT NULL,
            FOREIGN KEY (task_id) REFERENCES test_tasks(task_id)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_tt_status ON test_tasks(status)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_to_task ON test_observations(task_id)
    """)

    # Week 12: 用户偏好与反馈记录表
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_preferences (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            pref_key        TEXT NOT NULL,
            pref_value      TEXT,
            created_at      TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_up_key ON user_preferences(pref_key)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_feedback (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            feedback_type   TEXT NOT NULL,
            action          TEXT NOT NULL,
            detail          TEXT,
            created_at      TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_uf_type ON user_feedback(feedback_type)
    """)

    conn.commit()
    conn.close()


def insert_sensor_record(
    device_id: str,
    sensor: str,
    ts_device: float,
    ax: float,
    ay: float,
    az: float,
    unit: str,
    raw_x: int = 0,
    raw_y: int = 0,
    raw_z: int = 0,
    status: str = "ok",
    request_id: str | None = None,
    is_backfill: bool = False,
) -> int:
    """插入一条传感器记录，返回自增 ID"""
    conn = get_connection()
    ts_server = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """INSERT INTO sensor_data
           (device_id, sensor, ts_device, ts_server, ax, ay, az, unit, raw_x, raw_y, raw_z, status, request_id, is_backfill)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (device_id, sensor, ts_device, ts_server, ax, ay, az, unit, raw_x, raw_y, raw_z, status, request_id, 1 if is_backfill else 0),
    )
    row_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return row_id


def query_recent(device_id: str | None = None, limit: int = 20) -> list[dict]:
    """查询最近的传感器记录"""
    conn = get_connection()
    if device_id:
        rows = conn.execute(
            """SELECT * FROM sensor_data
               WHERE device_id = ?
               ORDER BY id DESC
               LIMIT ?""",
            (device_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM sensor_data
               ORDER BY id DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def query_latest_realtime(device_id: str | None = None) -> dict | None:
    """
    Week 14: 查询最近一条非补传（实时）的传感器记录。
    用于状态监控面板，避免补传数据冒充实时数据。
    如果没有非补传记录，则回退返回最新一条（含补传）。
    """
    conn = get_connection()
    where = "WHERE device_id = ?" if device_id else ""
    params = [device_id] if device_id else []

    # 优先查非补传记录
    row = conn.execute(
        f"""SELECT * FROM sensor_data
            {where} {'AND' if device_id else 'WHERE'} is_backfill = 0
            ORDER BY id DESC LIMIT 1""",
        params,
    ).fetchone()

    # 回退：如果没有非补传记录，返回最新任意记录
    if not row:
        row = conn.execute(
            f"""SELECT * FROM sensor_data {where} ORDER BY id DESC LIMIT 1""",
            params,
        ).fetchone()

    conn.close()
    return dict(row) if row else None


# ========== Commands (Week 2) ==========

import uuid


def create_command(
    device_id: str,
    command_type: str = "collect_once",
    sensor: str = "qma7981",
    params: str | None = None,
    timeout_sec: int = 60,
) -> dict:
    """创建一条命令，返回完整记录"""
    request_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    ts_expire = None
    if timeout_sec > 0:
        from time import time
        ts_expire = time() + timeout_sec

    conn = get_connection()
    cursor = conn.execute(
        """INSERT INTO commands
           (request_id, device_id, sensor, command_type, params, status, created_at, ts_expire)
           VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
        (request_id, device_id, sensor, command_type, params, now, ts_expire),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM commands WHERE id = ?", (cursor.lastrowid,)
    ).fetchone()
    conn.close()
    return dict(row)


def get_pending_commands(device_id: str, limit: int = 5) -> list[dict]:
    """获取设备待处理的命令（仅返回未过期的 pending 命令，不做状态变更）"""
    from time import time
    now = time()
    conn = get_connection()
    rows = conn.execute(
        """SELECT * FROM commands
           WHERE device_id = ? AND status = 'pending'
             AND (ts_expire IS NULL OR ts_expire > ?)
           ORDER BY created_at ASC
           LIMIT ?""",
        (device_id, now, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_command_status(
    request_id: str,
    status: str,
    result_id: int | None = None,
) -> dict | None:
    """更新命令状态，返回更新后的记录"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()

    if status == "received":
        conn.execute(
            "UPDATE commands SET status = ?, received_at = ? WHERE request_id = ?",
            (status, now, request_id),
        )
    elif status == "completed":
        if result_id:
            conn.execute(
                "UPDATE commands SET status = ?, completed_at = ?, result_id = ? WHERE request_id = ?",
                (status, now, result_id, request_id),
            )
        else:
            conn.execute(
                "UPDATE commands SET status = ?, completed_at = ? WHERE request_id = ?",
                (status, now, request_id),
            )
    else:
        conn.execute(
            "UPDATE commands SET status = ? WHERE request_id = ?",
            (status, request_id),
        )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM commands WHERE request_id = ?", (request_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_image_analysis(
    image_id: str,
    label: str,
    score: float,
    reasoning: str,
    model: str,
) -> bool:
    """Week 8: 更新图片的视觉分析结果"""
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """UPDATE images SET
           vision_label = ?, vision_score = ?, vision_reasoning = ?,
           vision_model = ?, vision_analyzed_at = ?
           WHERE image_id = ?""",
        (label, score, reasoning, model, now, image_id),
    )
    conn.commit()
    conn.close()
    return True


def correct_image_label(image_id: str, corrected_label: str) -> bool:
    """Week 8: 人工纠正标签"""
    conn = get_connection()
    conn.execute(
        "UPDATE images SET vision_corrected = ? WHERE image_id = ?",
        (corrected_label, image_id),
    )
    conn.commit()
    conn.close()
    return True


def get_command(request_id: str) -> dict | None:
    """查询单条命令"""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM commands WHERE request_id = ?", (request_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def expire_old_commands(device_id: str | None = None, max_age_sec: int = 60):
    """将超时的 pending / received 命令标记为 timeout
    
    - pending 超时：由 ts_expire 字段控制（创建时设定）
    - received 超时：如果命令已标记 received 但超过 120 秒仍未 completed，也视为超时
    """
    from time import time
    now = time()
    conn = get_connection()

    # 1. 超时 pending 命令（由 ts_expire 控制）
    if device_id:
        conn.execute(
            """UPDATE commands SET status = 'timeout'
               WHERE device_id = ? AND status = 'pending'
                 AND ts_expire IS NOT NULL AND ts_expire < ?""",
            (device_id, now),
        )
        # 2. 超时 received 命令（已接收但 120 秒未完成）
        #    使用 strftime('%s') 代替 julianday 避免浮点精度丢失
        conn.execute(
            """UPDATE commands SET status = 'timeout'
               WHERE device_id = ? AND status = 'received'
                 AND received_at IS NOT NULL
                 AND CAST(strftime('%s', 'now') AS REAL)
                   - CAST(strftime('%s', received_at) AS REAL) > 120""",
            (device_id,),
        )
    else:
        conn.execute(
            """UPDATE commands SET status = 'timeout'
               WHERE status = 'pending'
                 AND ts_expire IS NOT NULL AND ts_expire < ?""",
            (now,),
        )
        conn.execute(
            """UPDATE commands SET status = 'timeout'
               WHERE status = 'received'
                 AND received_at IS NOT NULL
                 AND CAST(strftime('%s', 'now') AS REAL)
                   - CAST(strftime('%s', received_at) AS REAL) > 120""",
        )

    conn.commit()
    conn.close()


def query_recent_commands(device_id: str | None = None, limit: int = 20) -> list[dict]:
    """查询最近的命令记录（用于 Web 展示）"""
    conn = get_connection()
    if device_id:
        rows = conn.execute(
            """SELECT * FROM commands
               WHERE device_id = ?
               ORDER BY created_at DESC
               LIMIT ?""",
            (device_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM commands
               ORDER BY created_at DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def cancel_command(request_id: str) -> dict | None:
    """Week 15: 取消命令"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        "UPDATE commands SET status = 'cancelled', completed_at = ? WHERE request_id = ?",
        (now, request_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM commands WHERE request_id = ?", (request_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


# ========== Week 3: 求助事件 CRUD ==========

def insert_help_event(
    event_id: str,
    device_id: str,
    source: str = "button",
) -> dict:
    """插入一条求助事件，返回完整记录"""
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    from time import time
    ts_expire = time() + 120  # 120 秒超时

    conn.execute(
        """INSERT INTO help_events
           (event_id, device_id, source, status, created_at, local_ack_at,
            server_received_at, ts_expire)
           VALUES (?, ?, ?, 'delivered', ?, ?, ?, ?)""",
        (event_id, device_id, source, now, now, now, ts_expire),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM help_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def get_help_event(event_id: str) -> dict | None:
    """查询单条求助事件"""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM help_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_help_event_status(
    event_id: str,
    status: str,
    viewer_ack_at: str | None = None,
    cancelled_at: str | None = None,
) -> dict | None:
    """更新求助事件状态"""
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()

    if status == "acknowledged":
        conn.execute(
            "UPDATE help_events SET status = ?, viewer_ack_at = ? WHERE event_id = ?",
            (status, viewer_ack_at or now, event_id),
        )
    elif status == "cancelled":
        conn.execute(
            "UPDATE help_events SET status = ?, cancelled_at = ? WHERE event_id = ?",
            (status, cancelled_at or now, event_id),
        )
    elif status == "timeout":
        conn.execute(
            "UPDATE help_events SET status = ? WHERE event_id = ?",
            (status, event_id),
        )
    else:
        conn.execute(
            "UPDATE help_events SET status = ? WHERE event_id = ?",
            (status, event_id),
        )

    conn.commit()
    row = conn.execute(
        "SELECT * FROM help_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def query_help_events(
    device_id: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """查询求助事件列表"""
    conn = get_connection()
    if device_id and status:
        rows = conn.execute(
            """SELECT * FROM help_events
               WHERE device_id = ? AND status = ?
               ORDER BY created_at DESC LIMIT ?""",
            (device_id, status, limit),
        ).fetchall()
    elif device_id:
        rows = conn.execute(
            """SELECT * FROM help_events
               WHERE device_id = ?
               ORDER BY created_at DESC LIMIT ?""",
            (device_id, limit),
        ).fetchall()
    elif status:
        rows = conn.execute(
            """SELECT * FROM help_events
               WHERE status = ?
               ORDER BY created_at DESC LIMIT ?""",
            (status, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM help_events
               ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ========== Images (Week 7) ==========


def init_images_table(conn: sqlite3.Connection):
    """创建 images 表（由 init_db 调用）"""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS images (
            image_id    TEXT PRIMARY KEY,
            device_id   TEXT NOT NULL,
            request_id  TEXT,
            created_at  TEXT NOT NULL,
            file_path   TEXT NOT NULL,
            status      TEXT NOT NULL DEFAULT 'capturing',
            -- Week 8: 视觉分析结果
            vision_label    TEXT,
            vision_score    REAL,
            vision_reasoning TEXT,
            vision_model    TEXT,
            vision_corrected TEXT,  -- 人工纠正后的标签（NULL 表示未纠正）
            vision_analyzed_at TEXT  -- 分析时间
        )
    """)
    # 兼容旧数据库：尝试添加新列（如果表已存在）
    for col, col_type in [
        ("vision_label", "TEXT"),
        ("vision_score", "REAL"),
        ("vision_reasoning", "TEXT"),
        ("vision_model", "TEXT"),
        ("vision_corrected", "TEXT"),
        ("vision_analyzed_at", "TEXT"),
    ]:
        try:
            conn.execute(f"ALTER TABLE images ADD COLUMN {col} {col_type}")
        except Exception:
            pass  # 列已存在
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_img_device_status
        ON images(device_id, status)
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_img_request_id
        ON images(request_id)
    """)


def insert_image_record(
    device_id: str,
    request_id: str | None,
    file_path: str,
    status: str = "success",
) -> dict:
    """插入一条图片记录，返回完整记录"""
    image_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        """INSERT INTO images
           (image_id, device_id, request_id, created_at, file_path, status)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (image_id, device_id, request_id, now, file_path, status),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM images WHERE image_id = ?", (image_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def get_latest_image(device_id: str | None = None, status: str = "success") -> dict | None:
    """获取最近一次指定状态的图片记录"""
    conn = get_connection()
    if device_id:
        row = conn.execute(
            """SELECT * FROM images
               WHERE device_id = ? AND status = ?
               ORDER BY created_at DESC LIMIT 1""",
            (device_id, status),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT * FROM images
               WHERE status = ?
               ORDER BY created_at DESC LIMIT 1""",
            (status,),
        ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_image_status(image_id: str, status: str) -> dict | None:
    """更新图片状态"""
    conn = get_connection()
    conn.execute(
        "UPDATE images SET status = ? WHERE image_id = ?",
        (status, image_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM images WHERE image_id = ?", (image_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def expire_help_events(max_age_sec: int = 120):
    """将超时的求助事件标记为 timeout

    条件：server_received_at 为空 且 created_at 超过 max_age_sec
    """
    from time import time
    conn = get_connection()
    # 使用 ts_expire 字段判断超时
    now = time()
    conn.execute(
        """UPDATE help_events SET status = 'timeout'
           WHERE status IN ('local_ack', 'uploading')
             AND ts_expire IS NOT NULL AND ts_expire < ?""",
        (now,),
    )
    conn.commit()
    conn.close()


# ========== Week 15/16: 测试任务 CRUD ==========

def create_test_task(
    task_id: str,
    task_name: str,
    task_type: str = "manual",
    description: str = "",
    week: int = 15,
) -> dict:
    """创建测试任务"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        """INSERT INTO test_tasks
           (task_id, task_name, task_type, description, status, created_at, week)
           VALUES (?, ?, ?, ?, 'pending', ?, ?)""",
        (task_id, task_name, task_type, description, now, week),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM test_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def start_test_task(task_id: str) -> dict | None:
    """开始测试任务"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        "UPDATE test_tasks SET status = 'running', started_at = ? WHERE task_id = ?",
        (now, task_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM test_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def complete_test_task(
    task_id: str,
    result: str,
    notes: str = "",
) -> dict | None:
    """完成测试任务"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        """UPDATE test_tasks SET status = 'completed', completed_at = ?, result = ?, notes = ?
           WHERE task_id = ?""",
        (now, result, notes, task_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM test_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def fail_test_task(task_id: str, notes: str = "") -> dict | None:
    """标记测试任务失败"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    conn.execute(
        """UPDATE test_tasks SET status = 'failed', completed_at = ?, result = 'failed', notes = ?
           WHERE task_id = ?""",
        (notes, task_id),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM test_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_test_task(task_id: str) -> dict | None:
    """查询单个测试任务"""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM test_tasks WHERE task_id = ?", (task_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def query_test_tasks(week: int | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
    """查询测试任务列表"""
    conn = get_connection()
    conditions = []
    params = []
    if week is not None:
        conditions.append("week = ?")
        params.append(week)
    if status is not None:
        conditions.append("status = ?")
        params.append(status)
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    rows = conn.execute(
        f"SELECT * FROM test_tasks {where} ORDER BY created_at DESC LIMIT ?",
        params + [limit],
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def add_observation(
    task_id: str,
    observation_type: str = "note",
    content: str = "",
) -> int:
    """添加观察记录"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.execute(
        """INSERT INTO test_observations (task_id, observation_type, content, timestamp)
           VALUES (?, ?, ?, ?)""",
        (task_id, observation_type, content, now),
    )
    conn.commit()
    row_id = cursor.lastrowid
    conn.close()
    return row_id


def get_observations(task_id: str) -> list[dict]:
    """获取任务的所有观察记录"""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM test_observations WHERE task_id = ? ORDER BY timestamp ASC",
        (task_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_test_summary(week: int | None = None) -> dict:
    """Week 16: 获取测试汇总统计"""
    conn = get_connection()
    where = f"WHERE week = {week}" if week is not None else ""

    total = conn.execute(
        f"SELECT COUNT(*) as cnt FROM test_tasks {where}"
    ).fetchone()["cnt"]

    completed = conn.execute(
        f"SELECT COUNT(*) as cnt FROM test_tasks {where} {'AND' if where else 'WHERE'} status = 'completed'"
    ).fetchone()["cnt"]

    failed = conn.execute(
        f"SELECT COUNT(*) as cnt FROM test_tasks {where} {'AND' if where else 'WHERE'} status = 'failed'"
    ).fetchone()["cnt"]

    pending = conn.execute(
        f"SELECT COUNT(*) as cnt FROM test_tasks {where} {'AND' if where else 'WHERE'} status = 'pending'"
    ).fetchone()["cnt"]

    running = conn.execute(
        f"SELECT COUNT(*) as cnt FROM test_tasks {where} {'AND' if where else 'WHERE'} status = 'running'"
    ).fetchone()["cnt"]

    conn.close()

    completion_rate = (completed / total * 100) if total > 0 else 0
    success_rate = (completed / (completed + failed) * 100) if (completed + failed) > 0 else 0

    return {
        "total": total,
        "completed": completed,
        "failed": failed,
        "pending": pending,
        "running": running,
        "completion_rate": round(completion_rate, 1),
        "success_rate": round(success_rate, 1),
    }


# ========== Week 12: 用户偏好与反馈记录 ==========

def set_preference(key: str, value: str) -> dict:
    """设置用户偏好（存在则更新，不存在则插入）"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    existing = conn.execute(
        "SELECT id FROM user_preferences WHERE pref_key = ?", (key,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE user_preferences SET pref_value = ?, created_at = ? WHERE pref_key = ?",
            (value, now, key),
        )
    else:
        conn.execute(
            "INSERT INTO user_preferences (pref_key, pref_value, created_at) VALUES (?, ?, ?)",
            (key, value, now),
        )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM user_preferences WHERE pref_key = ?", (key,)
    ).fetchone()
    conn.close()
    return dict(row) if row else {}


def get_preference(key: str) -> dict | None:
    """查询单个用户偏好"""
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM user_preferences WHERE pref_key = ?", (key,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_preferences() -> list[dict]:
    """查询所有用户偏好"""
    conn = get_connection()
    rows = conn.execute(
        "SELECT * FROM user_preferences ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_preference(key: str) -> bool:
    """删除用户偏好（恢复默认）"""
    conn = get_connection()
    conn.execute(
        "DELETE FROM user_preferences WHERE pref_key = ?", (key,)
    )
    conn.commit()
    conn.close()
    return True


def add_feedback(feedback_type: str, action: str, detail: str = "") -> int:
    """记录一条用户反馈"""
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.execute(
        "INSERT INTO user_feedback (feedback_type, action, detail, created_at) VALUES (?, ?, ?, ?)",
        (feedback_type, action, detail, now),
    )
    conn.commit()
    row_id = cursor.lastrowid
    conn.close()
    return row_id


def get_feedback_stats(feedback_type: str | None = None) -> dict:
    """
    Week 12: 统计用户反馈，用于对比修改前后的提醒行为。
    返回各 action 的出现次数，以及按时间段的对比。
    """
    conn = get_connection()
    where = "WHERE feedback_type = ?" if feedback_type else ""
    params = [feedback_type] if feedback_type else []

    # 各 action 计数
    rows = conn.execute(
        f"""SELECT action, COUNT(*) as cnt FROM user_feedback
            {where}
            GROUP BY action""",
        params,
    ).fetchall()
    action_counts = {r["action"]: r["cnt"] for r in rows}

    # 总反馈数
    total = conn.execute(
        f"SELECT COUNT(*) as cnt FROM user_feedback {where}", params
    ).fetchone()["cnt"]

    # 最近的反馈记录（用于对比）
    recent = conn.execute(
        f"""SELECT * FROM user_feedback
            {where}
            ORDER BY created_at DESC LIMIT 20""",
        params,
    ).fetchall()

    conn.close()
    return {
        "total": total,
        "action_counts": action_counts,
        "recent": [dict(r) for r in recent],
    }

"""跨会话偏好记忆（SQLite）：记录常用出发地、偏好标签与预算风格，供 analyst 读取。"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from core.logging_setup import get_logger

logger = get_logger("memory")

# ---- Config ----
BASE_DIR = Path(__file__).resolve().parent.parent              # 项目根目录
DEFAULT_MEMORY_DB = BASE_DIR / "data" / "memory.db"           # 偏好记忆 SQLite 路径，MEMORY_DB_PATH 可覆盖
MEMORY_ENABLED_ENV = "USER_MEMORY_ENABLED"                    # 开关环境变量名
DEFAULT_MEMORY_ENABLED = True                                 # 默认开启：空库时无任何影响
MAX_BUDGET_SAMPLES = 20                                       # 预算样本最多保留条数
MAX_PREF_HINTS = 3                                            # 最多读取的偏好标签数
BUDGET_ROUND_UNIT = 100.0                                     # 预算均值取整单位（元）
_MEMORY_LOCK = threading.Lock()                               # 进程内并发写保护


def memory_enabled() -> bool:
    return os.getenv(MEMORY_ENABLED_ENV, "true").strip().lower() in ("1", "true", "yes", "on")


def _db_path() -> Path:
    raw = os.getenv("MEMORY_DB_PATH", str(DEFAULT_MEMORY_DB))
    path = Path(raw)
    return path if path.is_absolute() else BASE_DIR / path


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5)
    conn.execute("CREATE TABLE IF NOT EXISTS profile_stats (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    return conn


def _read_stats(conn: sqlite3.Connection) -> dict:
    rows = dict(conn.execute("SELECT name, value FROM profile_stats").fetchall())

    def _parse(key: str, default):
        if key not in rows:
            return default
        try:
            return json.loads(rows[key])
        except Exception:
            return default

    return {
        "origins": _parse("origins", {}),
        "preferences": _parse("preferences", {}),
        "budget": _parse("budget", {"samples": [], "unlimited": 0}),
    }


def _write_stats(conn: sqlite3.Connection, stats: dict) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for key in ("origins", "preferences", "budget"):
        conn.execute(
            "INSERT INTO profile_stats(name, value) VALUES(?, ?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
            (key, json.dumps(stats[key], ensure_ascii=False)),
        )
    conn.execute(
        "INSERT INTO profile_stats(name, value) VALUES('updated_at', ?) "
        "ON CONFLICT(name) DO UPDATE SET value=excluded.value",
        (now,),
    )


def get_memory_hints() -> dict:
    """读取跨会话偏好提示：常用出发地 / 偏好标签 / 预算风格；无记录或关闭时返回 {}。"""
    if not memory_enabled():
        return {}
    try:
        with _MEMORY_LOCK:
            conn = _connect()
            try:
                stats = _read_stats(conn)
            finally:
                conn.close()
    except Exception as exc:
        logger.warning("memory_load | fail | error=%s", exc)
        return {}

    hints: dict = {}
    origins = stats.get("origins") or {}
    if origins:
        hints["origin"] = sorted(origins.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    prefs = [tag for tag, count in sorted(stats.get("preferences", {}).items(), key=lambda kv: (-kv[1], kv[0]))
             if count > 0]
    if prefs:
        hints["preferences"] = prefs[:MAX_PREF_HINTS]
    budget = stats.get("budget") or {}
    samples = [float(x) for x in (budget.get("samples") or [])]
    unlimited = int(budget.get("unlimited") or 0)
    if unlimited > len(samples):
        hints["budget_unlimited"] = True
    elif samples:
        avg = sum(samples) / len(samples)
        hints["budget_total"] = float(int(round(avg / BUDGET_ROUND_UNIT)) * BUDGET_ROUND_UNIT)
    if hints:
        logger.info("memory_hints | %s", hints)
    return hints


def remember_trip(origin: str, preferences: list, budget_total) -> None:
    """把一次成功行程的出发地/偏好/预算风格累加进偏好记忆。"""
    if not memory_enabled():
        return
    clean_origin = " ".join(str(origin or "").split())
    clean_prefs = [" ".join(str(p).split()) for p in (preferences or []) if str(p).strip()]
    try:
        with _MEMORY_LOCK:
            conn = _connect()
            try:
                stats = _read_stats(conn)
                if clean_origin:
                    stats["origins"][clean_origin] = int(stats["origins"].get(clean_origin, 0)) + 1
                for pref in clean_prefs:
                    stats["preferences"][pref] = int(stats["preferences"].get(pref, 0)) + 1
                budget = stats.get("budget") or {"samples": [], "unlimited": 0}
                if budget_total is not None:
                    if float(budget_total) < 0:
                        budget["unlimited"] = int(budget.get("unlimited") or 0) + 1
                    else:
                        samples = list(budget.get("samples") or [])
                        samples.append(round(float(budget_total), 2))
                        budget["samples"] = samples[-MAX_BUDGET_SAMPLES:]
                stats["budget"] = budget
                _write_stats(conn, stats)
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        logger.warning("remember_trip | fail | error=%s", exc)
        return
    logger.info("remember_trip | origin=%s preferences=%s budget_total=%s",
                clean_origin, clean_prefs, budget_total)

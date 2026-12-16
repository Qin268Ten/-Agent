"""业务日志：统一写入 data/app.log（Query 清洗、节点执行、校验重试与 LLM 耗时）。"""
import logging
import os
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ---- Config ----
BASE_DIR = Path(__file__).resolve().parent.parent          # 项目根目录（日志放在根目录 data/ 下）
DEFAULT_LOG_FILE = BASE_DIR / "data" / "app.log"          # 业务日志路径，LOG_FILE 可覆盖
DEFAULT_LOG_LEVEL = "INFO"                                 # 日志级别，LOG_LEVEL 可覆盖
LOG_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"  # 时间|级别|模块|内容
LOG_MAX_BYTES = 5 * 1024 * 1024                            # 单文件上限 5MB，超出滚动
LOG_BACKUP_COUNT = 3                                       # 滚动保留历史文件数量
LOGGER_NAME = "trip_agent"                                 # 业务日志根 logger 名
DEFAULT_LOG_RETENTION_DAYS = 30                            # 历史日志保留天数，超期由定时任务删除；LOG_RETENTION_DAYS 可覆盖
LOG_CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60                # 日志定时清理周期：每 24 小时检查一次

_configured = False


def _resolve_log_path() -> Path:
    log_path = Path(os.getenv("LOG_FILE", str(DEFAULT_LOG_FILE)))
    if not log_path.is_absolute():
        log_path = BASE_DIR / log_path
    return log_path


def _retention_days() -> float:
    try:
        days = float(os.getenv("LOG_RETENTION_DAYS", str(DEFAULT_LOG_RETENTION_DAYS)))
    except (TypeError, ValueError):
        return float(DEFAULT_LOG_RETENTION_DAYS)
    return days if days > 0 else 0.0


def cleanup_old_logs(log_path: Path | None = None) -> list[str]:
    """删除超过保留天数的历史日志文件（匹配当前日志文件名前缀，不动正在写入的当前日志文件）。"""
    path = log_path or _resolve_log_path()
    days = _retention_days()
    if days <= 0 or not path.parent.exists():
        return []
    cutoff = time.time() - days * 86400
    removed: list[str] = []
    for candidate in path.parent.glob(path.name + "*"):
        if candidate == path or not candidate.is_file():
            continue
        try:
            if candidate.stat().st_mtime < cutoff:
                candidate.unlink()
                removed.append(candidate.name)
        except OSError:
            continue
    return removed


def _start_cleanup_timer(log_path: Path) -> None:
    """后台守护线程：启动时清理一次，之后每 LOG_CLEANUP_INTERVAL_SECONDS 清理一次过期日志。"""
    def _loop() -> None:
        log = logging.getLogger(LOGGER_NAME)
        while True:
            removed = cleanup_old_logs(log_path)
            log.info("log_cleanup | removed=%s | retention_days=%s", removed or "无", _retention_days())
            time.sleep(LOG_CLEANUP_INTERVAL_SECONDS)

    threading.Thread(target=_loop, name="log-cleanup", daemon=True).start()


def setup_logging() -> None:
    """初始化业务日志（幂等）：UTF-8 滚动文件，不影响 Flask 默认访问日志。"""
    global _configured
    if _configured:
        return
    log_path = _resolve_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(os.getenv("LOG_LEVEL", DEFAULT_LOG_LEVEL).upper())
    logger.propagate = False  # 不重复输出到根 logger（Flask 访问日志仍走标准输出）
    handler = RotatingFileHandler(
        log_path, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    _configured = True
    _start_cleanup_timer(log_path)


def get_logger(name: str) -> logging.Logger:
    """获取业务子 logger，日志格式统一带 trip_agent.<name> 前缀。"""
    setup_logging()
    return logging.getLogger(f"{LOGGER_NAME}.{name}")

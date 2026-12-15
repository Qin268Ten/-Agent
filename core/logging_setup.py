"""业务日志：统一写入 data/app.log（Query 清洗、节点执行、校验重试与 LLM 耗时）。"""
import logging
import os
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

_configured = False


def setup_logging() -> None:
    """初始化业务日志（幂等）：UTF-8 滚动文件，不影响 Flask 默认访问日志。"""
    global _configured
    if _configured:
        return
    log_path = Path(os.getenv("LOG_FILE", str(DEFAULT_LOG_FILE)))
    if not log_path.is_absolute():
        log_path = BASE_DIR / log_path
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


def get_logger(name: str) -> logging.Logger:
    """获取业务子 logger，日志格式统一带 trip_agent.<name> 前缀。"""
    setup_logging()
    return logging.getLogger(f"{LOGGER_NAME}.{name}")

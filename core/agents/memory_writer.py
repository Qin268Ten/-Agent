"""记忆写入节点：成功方案结束后把常用出发地/偏好/预算风格写入跨会话偏好记忆。"""
from core.logging_setup import get_logger
from core.memory import remember_trip
from core.state import TripState

logger = get_logger("memory_writer")


def memory_writer_node(state: TripState) -> dict:
    """仅在最终校验 PASS 时写入偏好记忆；失败不影响主流程。"""
    if state.get("validation_result") != "PASS":
        logger.info("memory_writer | skipped | validation=%s", state.get("validation_result"))
        return {}
    try:
        remember_trip(
            origin=state.get("origin") or "",
            preferences=state.get("preferences") or [],
            budget_total=state.get("budget_total"),
        )
    except Exception as exc:
        logger.warning("memory_writer | fail | error=%s", exc)
    return {}

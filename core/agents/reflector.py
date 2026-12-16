"""反思节点：validator 校验后记录失败原因、已尝试方案、工具结果摘要与修正建议，供 planner 重试避免重复试错。"""
from core.logging_setup import get_logger
from core.state import TripState, guard_update

logger = get_logger("reflection")

# ---- Config ----
MAX_REFLECTION_ENTRIES = 10     # reflection 最多保留条数（保留最近 N 次失败）
PROMPT_REFLECTION_LIMIT = 3     # planner Prompt 中引用的最近失败条数


def _plan_attempt(plan: list[dict]) -> list[list[str]]:
    return [[item.get("name", "") for item in day.get("items", [])] for day in (plan or [])]


def _build_hint(reason: str) -> str:
    """按失败原因生成确定性修正建议（不调用 LLM）。"""
    tips: list[str] = []
    if "预算" in reason:
        tips.append("优先选择免费或低价景点，降低门票支出")
    if "重复" in reason:
        tips.append("全行程避免重复安排已出现的景点")
    if "闭馆" in reason:
        tips.append("避开对应日期的闭馆景点")
    if "必去" in reason:
        tips.append("必须安排用户指定必去景点")
    if "未按要求" in reason or "缺少行程" in reason:
        tips.append("按要求补齐对应天数的日程安排")
    if "缺少" in reason or "齐全" in reason:
        tips.append("确保每天景点、酒店与交通选项齐全")
    if not tips:
        tips.append("针对失败原因修正行程，并避免重复上次已尝试的景点组合")
    return "；".join(tips)


def summarize_reflection(reflection: list[dict] | None) -> list[str]:
    """把最近失败记录整理成 Prompt 文本行。"""
    lines = []
    for entry in (reflection or [])[-PROMPT_REFLECTION_LIMIT:]:
        attempted = "、".join(entry.get("attempted_names") or []) or "无"
        lines.append(
            f"- 第{entry.get('round', '?')}次失败：{entry.get('reason', '')}；"
            f"已尝试景点：{attempted[:120]}；建议：{entry.get('hint', '')}"
        )
    return lines


def reflector_node(state: TripState) -> dict:
    """仅在 validator 判定 FAIL 时追加反思记录；同一失败原因与同一方案不重复记录。"""
    if state.get("validation_result") != "FAIL":
        return {}
    reason = state.get("validation_reason") or "校验未通过"
    history = list(state.get("reflection") or [])
    attempted = _plan_attempt(state.get("daily_plan") or [])
    if history and history[-1].get("reason") == reason and history[-1].get("attempted") == attempted:
        logger.info("reflection | skipped_duplicate | reason=%s", reason)
        return {}
    attempted_names = sorted({name for day in attempted for name in day if name})
    tool_notes = [dict(note) for note in (state.get("planner_tool_notes") or [])]
    entry = {
        "round": len(history) + 1,
        "reason": reason,
        "attempted": attempted,
        "attempted_names": attempted_names,
        "hint": _build_hint(reason),
        "tool_notes": tool_notes,
        "retry_count": int(state.get("retry_count", 0)),
    }
    history.append(entry)
    history = history[-MAX_REFLECTION_ENTRIES:]
    logger.info("reflection | recorded | round=%d reason=%s attempted=%s tool_notes=%d hint=%s",
                entry["round"], reason, attempted_names, len(tool_notes), entry["hint"])
    return guard_update("reflection", {"reflection": history}, state)

"""Supervisor 调度主管（阶段 2）：LLM 结构化输出 {next, reason}，代码护栏限定合法转移、最大步数与重试上限。"""
import os
from typing import Literal

from pydantic import BaseModel, Field

from core.agents.llm import invoke_structured, load_prompt
from core.agents.validator import MAX_RETRY
from core.logging_setup import get_logger
from core.state import TripState, guard_update

logger = get_logger("supervisor")

# ---- Config ----
PROMPT_NAME = "supervisor"               # 对应 prompts/supervisor.txt
ROUTE_ENV_NAME = "SUPERVISOR_AUTONOMY"   # 灰度开关：是否改用 supervisor 自主路由
DEFAULT_MAX_STEPS = 12                   # supervisor 最大决策步数（硬上限 10~12）
MAX_STEPS_ENV_NAME = "SUPERVISOR_MAX_STEPS"  # 步数上限环境变量（可选覆盖）
MAX_SELF_FIXES = 1                       # 预算超支时 supervisor 自主打回 planner 的最大次数
ROUTE_FINISH = "finish"                  # 结束路由标记


class SupervisorDecision(BaseModel):
    next: Literal["analyst", "planner", "booker", "budgeter", "validator", "finish"] = Field(
        description="下一步要执行的节点或 finish"
    )
    reason: str = Field(description="选择下一步的简短中文理由（30 字内）")


def is_supervisor_enabled() -> bool:
    return os.getenv(ROUTE_ENV_NAME, "false").strip().lower() in ("1", "true", "yes", "on")


def _max_steps() -> int:
    try:
        return max(1, int(os.getenv(MAX_STEPS_ENV_NAME, str(DEFAULT_MAX_STEPS))))
    except ValueError:
        return DEFAULT_MAX_STEPS


def _analyst_done(state: TripState) -> bool:
    return bool(
        state.get("destination") and state.get("origin") and state.get("days")
        and state.get("budget_total") is not None and state.get("travelers")
    )


def _allowed_next(state: TripState) -> tuple[list[str], dict]:
    """代码护栏：根据状态推导合法下一步集合与附加提示（LLM 只能从中选择）。"""
    if not _analyst_done(state):
        return ["analyst"], {}
    plan_rev = int(state.get("plan_revision", 0))
    service_rev = int(state.get("service_revision", 0))
    budget_rev = int(state.get("budget_revision", 0))
    validated_rev = int(state.get("validated_revision", 0))
    if not state.get("daily_plan") or plan_rev <= 0:
        return ["planner"], {}
    if service_rev < plan_rev:
        return ["booker"], {}
    if budget_rev < plan_rev:
        return ["budgeter"], {}
    retry_count = int(state.get("retry_count", 0))
    if validated_rev < plan_rev:
        cost = state.get("cost_summary") or {}
        over_budget = bool(cost.get("over_budget"))
        self_fixes = int(state.get("supervisor_self_fixes", 0))
        if over_budget and self_fixes < MAX_SELF_FIXES and retry_count < MAX_RETRY:
            hint = (f"预算超支：总费用 {cost.get('total')} 元超出预算 {cost.get('budget')} 元"
                    f"（超出 {cost.get('diff')} 元），请优先选择免费或低价景点并重新组合行程。")
            return ["validator", "planner"], {"hint": hint, "over_budget": True}
        return ["validator"], {}
    if state.get("validation_result") == "PASS":
        return ["finish"], {}
    if retry_count >= MAX_RETRY:
        return ["finish"], {}
    hint = state.get("validation_reason") or "上次校验未通过，请针对性修正行程"
    return ["planner"], {"hint": hint, "from_validation": True}


def _state_summary(state: TripState, allowed: list[str], steps: int, max_steps: int) -> str:
    cost = state.get("cost_summary") or {}
    lines = [
        f"当前决策步数：{steps}/{max_steps}",
        f"合法下一步（只能从中选一个）：{'、'.join(allowed)}",
        f"next 必须取值为：{allowed[0]}" if len(allowed) == 1 else f"可选 next：{' / '.join(allowed)}",
        f"目的地：{state.get('destination') or '未定'}；出发地：{state.get('origin') or '未定'}；"
        f"天数：{state.get('days') or '未定'}；人数：{state.get('travelers') or '未定'}；"
        f"预算：{state.get('budget_total', '未定')}",
        f"进度：plan_revision={state.get('plan_revision', 0)} service_revision={state.get('service_revision', 0)} "
        f"budget_revision={state.get('budget_revision', 0)} validated_revision={state.get('validated_revision', 0)}",
        f"预算核算：total={cost.get('total', '无')} over_budget={cost.get('over_budget', '无')}",
        f"校验：result={state.get('validation_result') or '未校验'} retry_count={state.get('retry_count', 0)} "
        f"reason={state.get('validation_reason') or '无'}",
        f"预算超支自主重排已用次数：{state.get('supervisor_self_fixes', 0)}/{MAX_SELF_FIXES}",
    ]
    reflection = state.get("reflection") or []
    if reflection:
        last = reflection[-1]
        lines.append(f"最近反思：第{last.get('round')}次失败原因={last.get('reason')}；建议={last.get('hint')}")
    return "\n".join(lines)


def supervisor_node(state: TripState) -> dict:
    """读取状态 → LLM 选择合法下一步并写回 supervisor 字段（ownership: supervisor）。"""
    steps = int(state.get("supervisor_steps", 0))
    max_steps = _max_steps()
    if steps >= max_steps:
        logger.warning("supervisor | max_steps_reached | steps=%d max=%d -> finish", steps, max_steps)
        return guard_update("supervisor", {
            "supervisor_route": ROUTE_FINISH,
            "supervisor_reason": f"达到最大步数上限（{max_steps}），结束并输出当前结果",
            "supervisor_steps": steps,
            "planner_hint": "",
        }, state)

    allowed, extra = _allowed_next(state)
    default_next = allowed[0]
    decision_next, reason = default_next, ""
    summary = _state_summary(state, allowed, steps, max_steps)
    try:
        decision = invoke_structured(SupervisorDecision, load_prompt(PROMPT_NAME), summary)
        candidate = str(decision.next or "").strip()
        reason = str(decision.reason or "").strip()
        if candidate in allowed:
            decision_next = candidate
        else:
            logger.warning("supervisor | rejected | choice=%s allowed=%s reason=%s", candidate, allowed, reason)
            decision_next = default_next
            reason = f"LLM 选择 {candidate} 不在合法集合 {allowed}，回退默认 {default_next}"
    except Exception as exc:
        logger.warning("supervisor | llm_fail | allowed=%s error=%s", allowed, exc)
        reason = f"LLM 决策失败，回退默认 {default_next}：{exc}"

    hint = ""
    self_fixes = int(state.get("supervisor_self_fixes", 0))
    if decision_next == "planner" and extra.get("over_budget"):
        self_fixes += 1
        hint = extra["hint"]
    steps += 1
    updates = {
        "supervisor_route": decision_next,
        "supervisor_reason": reason,
        "supervisor_steps": steps,
        "planner_hint": hint,
        "supervisor_self_fixes": self_fixes,
    }
    logger.info("supervisor | decision | step=%d next=%s allowed=%s reason=%s",
                steps, decision_next, allowed, reason)
    return guard_update("supervisor", updates, state)


def route_from_supervisor(state: TripState) -> str:
    """条件边：读取 supervisor_route 决定下一节点。"""
    route = state.get("supervisor_route") or ROUTE_FINISH
    logger.info("supervisor | route -> %s", route)
    return route

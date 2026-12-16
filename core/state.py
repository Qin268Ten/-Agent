"""TripState 全局状态定义（TypedDict）与字段所有权守卫。"""
from typing import Literal, TypedDict

# ---- Config ----
IMMUTABLE_FIELDS = frozenset({
    "destination", "days", "dates", "budget_total", "travelers", "preferences", "origin",
})

OWNERS: dict[str, str] = {
    "user_query": "app",
    "destination": "analyst",
    "days": "analyst",
    "dates": "analyst",
    "budget_total": "analyst",
    "travelers": "analyst",
    "preferences": "analyst",
    "origin": "analyst",
    "must_visit": "analyst",
    "scheduled_visits": "analyst",
    "missing_info": "analyst",
    "interrupt_question": "analyst",
    "daily_plan": "planner",
    "plan_revision": "planner",
    "planner_tool_notes": "planner",
    "hotel_options": "booker",
    "transport_options": "booker",
    "service_revision": "booker",
    "cost_summary": "budgeter",
    "budget_revision": "budgeter",
    "validation_result": "validator",
    "validation_reason": "validator",
    "retry_count": "validator",
    "final_warning": "validator",
    "validated_revision": "validator",
    "supervisor_route": "supervisor",
    "supervisor_reason": "supervisor",
    "supervisor_steps": "supervisor",
    "planner_hint": "supervisor",
    "supervisor_self_fixes": "supervisor",
    "reflection": "reflection",
}


class TripState(TypedDict, total=False):
    # 初始输入（app.py 写入）
    user_query: str

    # analyst
    destination: str
    days: int
    dates: dict            # {"start": str|None, "end": str|None}
    budget_total: float
    travelers: int
    preferences: list[str]
    origin: str
    must_visit: list[str]
    scheduled_visits: list[dict]  # [{"day": int, "name": str}] 指定第几天去某景点
    missing_info: list[str]
    interrupt_question: str

    # planner
    daily_plan: list[dict]
    plan_revision: int              # planner 每次生成/修订 +1，供 supervisor 判断产出新鲜度
    planner_tool_notes: list[dict]  # 本次规划工具调用摘要（tool/ok/summary），供 reflection 记录

    # booker
    hotel_options: list[dict]
    transport_options: list[dict]
    service_revision: int           # booker 执行时对应的 plan_revision

    # budgeter
    cost_summary: dict
    budget_revision: int            # budgeter 执行时对应的 plan_revision

    # validator
    validation_result: Literal["PASS", "FAIL"]
    validation_reason: str
    retry_count: int
    final_warning: str
    validated_revision: int         # validator 执行时对应的 plan_revision

    # supervisor（阶段 2）
    supervisor_route: str           # 最近一次决策的下一步
    supervisor_reason: str          # 决策理由
    supervisor_steps: int           # 已执行决策步数（硬上限 12）
    planner_hint: str               # supervisor 给 planner 的修正提示（如预算超支重排）
    supervisor_self_fixes: int      # 预算超支自主打回 planner 的已用次数（上限 1）

    # reflection（阶段 3）
    reflection: list[dict]          # 失败原因、已尝试方案、工具摘要与修正建议


class ImmutableFieldError(Exception):
    """跨权写入或修改不可变字段时抛出。"""


def guard_update(agent: str, updates: dict, state: TripState | None = None) -> dict:
    """每个 Agent 返回状态前必须调用：阻断写入非自身字段与修改不可变字段。"""
    for field, value in updates.items():
        owner = OWNERS.get(field)
        if owner != agent:
            raise ImmutableFieldError(f"{agent} 无权写入字段 '{field}'（写入者应为 {owner}）")
        if state is not None and field in IMMUTABLE_FIELDS:
            old = state.get(field)
            if old not in (None, "", [], {}) and value != old:
                raise ImmutableFieldError(f"不可变字段 '{field}' 禁止修改（原值 {old!r} → 新值 {value!r}）")
    return updates

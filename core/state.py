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
    "missing_info": "analyst",
    "interrupt_question": "analyst",
    "daily_plan": "planner",
    "hotel_options": "booker",
    "transport_options": "booker",
    "cost_summary": "budgeter",
    "validation_result": "validator",
    "validation_reason": "validator",
    "retry_count": "validator",
    "final_warning": "validator",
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
    missing_info: list[str]
    interrupt_question: str

    # planner
    daily_plan: list[dict]

    # booker
    hotel_options: list[dict]
    transport_options: list[dict]

    # budgeter
    cost_summary: dict

    # validator
    validation_result: Literal["PASS", "FAIL"]
    validation_reason: str
    retry_count: int
    final_warning: str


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

"""方案校验员：纯规则确定性校验（不调用 LLM），输出 PASS/FAIL 裁决及原因。"""
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from core.logging_setup import get_logger
from core.state import TripState, guard_update
from core.tools.budget_calc import calculate_budget
from core.tools.mock_api import get_opening_hours

logger = get_logger("validator")

# ---- Config ----
MAX_RETRY = 3            # 校验失败最大重试次数，达到后强制 END，来源 WORKFLOW.md
AMOUNT_TOLERANCE = 0.01  # 预算复算金额比对容差（元）


class ValidationOutput(BaseModel):
    result: Literal["PASS", "FAIL"] = Field(description="校验裁决")
    reason: str = Field(default="", description="FAIL 时的具体原因")


def _weekday_of(date_str) -> int | None:
    try:
        return date.fromisoformat(str(date_str)).weekday()
    except (TypeError, ValueError):
        return None


def validate_route(state: TripState) -> ValidationOutput:
    """规则校验：天数完整、景点合法且非闭馆日、预定选项齐全、费用复算一致、不超预算。"""
    issues: list[str] = []
    destination = state["destination"]
    days = int(state["days"])
    daily_plan = state.get("daily_plan") or []
    plan_by_day = {int(d.get("day", 0)): d for d in daily_plan}

    seen_across_days: set[str] = set()
    for day in range(1, days + 1):
        plan = plan_by_day.get(day)
        if not plan or not plan.get("items"):
            issues.append(f"第{day}天缺少行程安排")
            continue
        weekday = _weekday_of(plan.get("date"))
        for item in plan["items"]:
            name = item.get("name", "")
            if name in seen_across_days:
                issues.append(f"景点重复安排：{name}")
            else:
                seen_across_days.add(name)
            hours = get_opening_hours(name, destination)
            if not hours.get("is_known"):
                issues.append(f"第{day}天景点不在候选数据中：{name}")
            elif weekday is not None and weekday in hours.get("closed_weekdays", []):
                issues.append(f"第{day}天安排了闭馆景点：{name}")

    for required_name in state.get("must_visit") or []:
        if required_name and required_name not in seen_across_days:
            issues.append(f"未安排用户指定景点：{required_name}")

    for scheduled in state.get("scheduled_visits") or []:
        day = int(scheduled.get("day", 0))
        name = scheduled.get("name", "")
        if not name:
            continue
        plan = plan_by_day.get(day)
        day_names = {item.get("name", "") for item in (plan or {}).get("items", [])}
        if name not in day_names:
            issues.append(f"未按要求在第{day}天安排景点：{name}")

    nights = max(days - 1, 0)
    hotel_options = state.get("hotel_options") or []
    transport_options = state.get("transport_options") or []
    if nights > 0 and not hotel_options:
        issues.append("缺少酒店选项")
    if not transport_options:
        issues.append("缺少交通方案")

    recomputed = calculate_budget(
        daily_plan=daily_plan,
        hotel_options=hotel_options,
        transport_options=transport_options,
        budget_total=float(state["budget_total"]),
        days=days,
        travelers=int(state["travelers"]),
        destination=destination,
    )
    cost_summary = state.get("cost_summary") or {}
    if not cost_summary:
        issues.append("缺少费用汇总")
    elif abs(float(cost_summary.get("total", 0.0)) - recomputed["total"]) > AMOUNT_TOLERANCE:
        issues.append("费用汇总与工具复算不一致")
    if recomputed["over_budget"]:
        issues.append(f"总费用 {recomputed['total']} 元超出预算 {recomputed['budget']} 元"
                      f"（超出 {recomputed['diff']} 元）")

    if issues:
        return ValidationOutput(result="FAIL", reason="；".join(issues))
    return ValidationOutput(result="PASS", reason="")


def validator_node(state: TripState) -> dict:
    """读取业务产出 → 写入 validator 字段（ownership: validator）。"""
    output = validate_route(state)
    retry_count = int(state.get("retry_count", 0))
    final_warning = ""
    if output.result == "FAIL":
        retry_count += 1
        if retry_count >= MAX_RETRY:
            final_warning = f"已达最大重试次数（{MAX_RETRY} 次），以下为妥协方案，未通过原因：{output.reason}"
    updates = {
        "validation_result": output.result,
        "validation_reason": output.reason,
        "retry_count": retry_count,
        "final_warning": final_warning,
        "validated_revision": int(state.get("plan_revision", 0)),
    }
    logger.info("done | result=%s | reason=%s | retry_count=%d | final_warning=%s",
                output.result, output.reason or "无", retry_count, final_warning or "无")
    return guard_update("validator", updates, state)

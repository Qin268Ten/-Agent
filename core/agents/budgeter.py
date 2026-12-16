"""预算核算员：calculate_budget 纯 Python 算数字，LLM 仅根据结果生成文字建议。"""
import json

from pydantic import BaseModel, Field

from core.agents.llm import invoke_structured, load_prompt
from core.logging_setup import get_logger
from core.state import TripState, guard_update
from core.tools.budget_calc import calculate_budget

logger = get_logger("budgeter")

# ---- Config ----
PROMPT_NAME = "budgeter"                                    # 对应 prompts/budgeter.txt
FALLBACK_ADVICE_TEXT = "费用汇总已完成，未生成额外文字建议。"  # LLM 建议生成失败时的降级文案


class BudgetAdvice(BaseModel):
    summary_text: str = Field(description="一句话费用结论，只能引用输入中已有数字")
    advice: list[str] = Field(default_factory=list, description="文字建议列表，每条只引用输入中已有数字")


def _generate_advice(summary: dict) -> BudgetAdvice:
    payload = {
        "lines": summary["lines"],
        "total": summary["total"],
        "budget": summary["budget"],
        "over_budget": summary["over_budget"],
        "diff": summary["diff"],
        "daily_avg": summary["daily_avg"],
    }
    try:
        return invoke_structured(
            BudgetAdvice,
            load_prompt(PROMPT_NAME),
            f"费用汇总 JSON：{json.dumps(payload, ensure_ascii=False)}",
        )
    except Exception as exc:
        logger.warning("advice_generate | fallback | error=%s", exc)
        return BudgetAdvice(summary_text=FALLBACK_ADVICE_TEXT, advice=[])


def budgeter_node(state: TripState) -> dict:
    """读取 planner/booker 产出与预算字段 → 覆盖写 cost_summary（ownership: budgeter）。"""
    summary = calculate_budget(
        daily_plan=state.get("daily_plan") or [],
        hotel_options=state.get("hotel_options") or [],
        transport_options=state.get("transport_options") or [],
        budget_total=float(state["budget_total"]),
        days=int(state["days"]),
        travelers=int(state["travelers"]),
        destination=state["destination"],
    )
    advice = _generate_advice(summary)
    cost_summary = {**summary, "summary_text": advice.summary_text, "advice": advice.advice}
    logger.info("done | total=%s budget=%s over_budget=%s diff=%s advice_count=%d",
                summary["total"], summary["budget"], summary["over_budget"], summary["diff"], len(advice.advice))
    return guard_update("budgeter", {
        "cost_summary": cost_summary,
        "budget_revision": int(state.get("plan_revision", 0)),
    }, state)

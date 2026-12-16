"""需求分析员：提取要素，缺失时 interrupt 追问，无默认项按约定兜底（含预清洗第5-6步结构化提取）。"""
from datetime import date, timedelta

from langgraph.types import interrupt
from pydantic import BaseModel, Field

from core.agents.llm import invoke_structured, load_prompt
from core.logging_setup import get_logger
from core.memory import get_memory_hints
from core.state import TripState, guard_update
from core.tools.mock_api import find_attractions, suggest_destination

logger = get_logger("analyst")

# ---- Config ----
PROMPT_NAME = "analyst"           # 对应 prompts/analyst.txt
DEFAULT_DAYS = 5                  # 用户未提及天数时的默认值
DEFAULT_TRAVELERS = 1             # 用户未提及出行人数时的默认值
BUDGET_UNLIMITED = -1.0           # budget_total 为负数表示预算不限（充足/不考虑预算）
MUST_VISIT_IGNORE_KEYWORDS = ("继续", "忽略", "不管", "取消", "算了", "不需要", "跳过", "不用")  # 未找到指定景点时用户回复这些词表示放弃强制包含
REQUIRED_FIELD_TITLES = {         # 必须追问的要素顺序与中文名
    "destination": "目的地城市（没想好也可以说“随便推荐”）",
    "origin": "出发城市",
    "budget_total": "总预算（元，也可以说“预算充足/不限”）",
}


class ScheduledVisit(BaseModel):
    day: int = Field(description="第几天，从 1 开始")
    name: str = Field(description="景点名称")


class TripElements(BaseModel):
    # 所有字段设为必填（允许 null）：qwen3.5 在字段带默认值时可能提前结束 JSON 输出导致漏字段
    destination: str | None = Field(description="目的地城市，未提及则为 null")
    destination_unspecified: bool = Field(description="用户明确表示没想好/随便推荐目的地时为 true，否则 false")
    days: int | None = Field(description="游玩天数，未提及则为 null")
    budget_total: float | None = Field(description="总预算（人民币元），未提及则为 null")
    budget_unlimited: bool = Field(description="用户表示预算充足/不考虑预算/不限预算时为 true，否则 false")
    travelers: int | None = Field(description="出行人数，未提及则为 null")
    preferences: list[str] = Field(description="偏好标签列表，没有或说无所谓则为空数组")
    origin: str | None = Field(description="出发城市，未提及则为 null")
    must_visit: list[str] = Field(description="用户明确指定必去的景点名称列表，没有则为空数组")
    scheduled_visits: list[ScheduledVisit] = Field(description="用户指定具体某天去的景点列表，如第三天去迪士尼填 [{\"day\": 3, \"name\": \"迪士尼\"}]，没有则为空数组")
    start_date: str | None = Field(description="出发日期 YYYY-MM-DD，未提及则为 null")


def _parse_date(text: str | None) -> date | None:
    try:
        return date.fromisoformat(str(text)) if text else None
    except ValueError:
        return None


def _normalize(elements: TripElements) -> TripElements:
    """清理模型误填的非法值（<=0 视为缺失、非法日期置空）。"""
    elements.destination = (elements.destination or "").strip() or None
    elements.origin = (elements.origin or "").strip() or None
    if elements.days is not None and elements.days <= 0:
        elements.days = None
    if elements.budget_total is not None and elements.budget_total <= 0:
        elements.budget_total = None
    if elements.travelers is not None and elements.travelers <= 0:
        elements.travelers = None
    elements.preferences = [p.strip() for p in (elements.preferences or []) if p and p.strip()]
    elements.must_visit = [" ".join(p.split()) for p in (elements.must_visit or []) if p and p.strip()]
    scheduled, seen_scheduled = [], set()
    for sv in elements.scheduled_visits or []:
        name = " ".join(str(sv.name or "").split())
        if not name or sv.day is None or int(sv.day) <= 0:
            continue
        if name.lower() in seen_scheduled:
            continue
        seen_scheduled.add(name.lower())
        scheduled.append(ScheduledVisit(day=int(sv.day), name=name))
    elements.scheduled_visits = scheduled
    if _parse_date(elements.start_date) is None:
        elements.start_date = None
    if elements.destination:
        elements.destination_unspecified = False  # 已给出具体目的地时忽略“没想好”标记
    return elements


def _merge_existing(state: TripState, elements: TripElements) -> TripElements:
    """resume 重跑时保留已确认的不可变要素，只补新提取到的缺失项。"""
    if state.get("destination"):
        elements.destination = state["destination"]
    if state.get("days"):
        elements.days = state["days"]
    if state.get("budget_total"):
        elements.budget_total = state["budget_total"]
    if state.get("travelers"):
        elements.travelers = state["travelers"]
    if state.get("preferences"):
        elements.preferences = state["preferences"]
    if state.get("origin"):
        elements.origin = state["origin"]
    existing_start = (state.get("dates") or {}).get("start")
    if existing_start:
        elements.start_date = existing_start
    if state.get("scheduled_visits"):
        elements.scheduled_visits = [ScheduledVisit(**sv) for sv in state["scheduled_visits"]]
    return elements


def _apply_memory_defaults(elements: TripElements) -> None:
    """跨会话偏好记忆：仅补全用户本次未提及的出发地/偏好/预算，不覆盖明确输入。"""
    try:
        hints = get_memory_hints()
    except Exception as exc:
        logger.warning("memory_hints_fail | error=%s", exc)
        return
    if not hints:
        return
    if not elements.origin and hints.get("origin"):
        elements.origin = hints["origin"]
        logger.info("memory_hit | field=origin value=%s", elements.origin)
    if not elements.preferences and hints.get("preferences"):
        elements.preferences = list(hints["preferences"])
        logger.info("memory_hit | field=preferences value=%s", elements.preferences)
    if elements.budget_total is None and not elements.budget_unlimited:
        if hints.get("budget_unlimited"):
            elements.budget_unlimited = True
            logger.info("memory_hit | field=budget_unlimited value=True")
        elif hints.get("budget_total") is not None:
            elements.budget_total = float(hints["budget_total"])
            logger.info("memory_hit | field=budget_total value=%s", elements.budget_total)


def _missing_fields(elements: TripElements) -> list[str]:
    missing = []
    if not elements.destination and not elements.destination_unspecified:
        missing.append("destination")
    if not elements.origin:
        missing.append("origin")
    if elements.budget_total is None and not elements.budget_unlimited:
        missing.append("budget_total")
    return missing


def _build_question(missing: list[str]) -> str:
    titles = "、".join(REQUIRED_FIELD_TITLES[f] for f in missing)
    return f"为了帮你规划行程，还需要补充：{titles}"


def _resolve_visits(elements: TripElements) -> None:
    """校验用户指定景点（必去 + 指定某天去）：命中则规范为真实景点名，未命中则 interrupt 提示用户。"""
    if not elements.must_visit and not elements.scheduled_visits:
        return
    if not elements.destination:
        elements.must_visit = []
        elements.scheduled_visits = []
        return
    raw_names: list[str] = []
    for name in elements.must_visit + [sv.name for sv in elements.scheduled_visits]:
        if name and name not in raw_names:
            raw_names.append(name)
    canonical: dict[str, str] = {}
    resolved: list[str] = []
    missing: list[str] = []
    for name in raw_names:
        hits, _ = find_attractions(elements.destination, [name])
        if hits:
            canonical[name] = hits[0]
            if hits[0] not in resolved:
                resolved.append(hits[0])
        else:
            missing.append(name)
    while missing:
        question = f"未找到以下景点：{'、'.join(missing)}。请核对名称、换一个景点，或回复“继续”忽略。"
        logger.info("must_visit_missing | destination=%s missing=%s resolved=%s",
                    elements.destination, missing, resolved)
        answer = str(interrupt({"question": question, "missing_attractions": missing}) or "").strip()
        if not answer or any(k in answer for k in MUST_VISIT_IGNORE_KEYWORDS):
            break
        hits, _ = find_attractions(elements.destination, [answer])
        if hits:
            canonical[missing[0]] = hits[0]
            if hits[0] not in resolved:
                resolved.append(hits[0])
            missing = missing[1:]
        else:
            missing = [answer] + missing[1:]
    elements.must_visit = resolved
    scheduled: list[dict] = []
    for sv in elements.scheduled_visits:
        name = canonical.get(sv.name)
        if not name or any(item["name"] == name for item in scheduled):
            continue
        scheduled.append({"day": sv.day, "name": name})
        if name not in elements.must_visit:
            elements.must_visit.append(name)
    elements.scheduled_visits = scheduled


def _build_dates(start_date: str | None, days: int) -> dict:
    start = _parse_date(start_date)
    end = start + timedelta(days=days - 1) if start else None
    return {
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
    }


def _build_user_prompt(query: str) -> str:
    """注入当前日期，避免模型把无年份的日期猜成过去年份。"""
    return f"当前日期：{date.today().isoformat()}\n用户输入：{query}"


def analyst_node(state: TripState) -> dict:
    """读取 user_query 与 interrupt 恢复补充 → 写入 analyst 字段（ownership: analyst）。"""
    system_prompt = load_prompt(PROMPT_NAME)
    query = state["user_query"]
    elements = _merge_existing(state, _normalize(
        invoke_structured(TripElements, system_prompt, _build_user_prompt(query))
    ))
    _apply_memory_defaults(elements)
    while True:
        missing = _missing_fields(elements)
        if not missing:
            break
        question = _build_question(missing)
        logger.info("interrupt | missing=%s | question=%s", missing, question)
        # interrupt 前写入的状态会被丢弃，因此问题文本只通过载荷返回
        answer = interrupt({"question": question, "missing_info": missing})
        query = f"{query}\n用户补充信息：{answer}"
        logger.info("resume_supplement | answer=%r", answer)
        elements = _merge_existing(state, _normalize(
            invoke_structured(TripElements, system_prompt, _build_user_prompt(query))
        ))
        _apply_memory_defaults(elements)

    # 应用默认值与兜底规则
    if not elements.destination and elements.destination_unspecified and elements.origin:
        elements.destination = suggest_destination(elements.origin)
        logger.info("destination_suggested | origin=%s -> %s", elements.origin, elements.destination)
    if elements.days is None:
        elements.days = DEFAULT_DAYS
    if elements.travelers is None:
        elements.travelers = DEFAULT_TRAVELERS
    if elements.budget_unlimited:
        elements.budget_total = BUDGET_UNLIMITED
    if not elements.preferences:
        elements.preferences = []
    _resolve_visits(elements)
    if elements.scheduled_visits:
        days = int(elements.days)
        valid = [sv for sv in elements.scheduled_visits if 1 <= sv["day"] <= days]
        if len(valid) < len(elements.scheduled_visits):
            logger.warning("scheduled_day_out_of_range | days=%d scheduled=%s valid=%s",
                           days, elements.scheduled_visits, valid)
        elements.scheduled_visits = valid

    updates = {
        "destination": elements.destination,
        "days": int(elements.days),
        "dates": _build_dates(elements.start_date, int(elements.days)),
        "budget_total": float(elements.budget_total),
        "travelers": int(elements.travelers),
        "preferences": elements.preferences,
        "origin": elements.origin,
        "must_visit": elements.must_visit,
        "scheduled_visits": elements.scheduled_visits,
        "missing_info": [],
        "interrupt_question": "",  # 保留为空：问题文本通过 interrupt 载荷返回
    }
    logger.info(
        "done | destination=%s days=%s budget_total=%s travelers=%s preferences=%s origin=%s must_visit=%s scheduled_visits=%s dates=%s",
        updates["destination"], updates["days"], updates["budget_total"],
        updates["travelers"], updates["preferences"], updates["origin"], updates["must_visit"],
        updates["scheduled_visits"], updates["dates"],
    )
    return guard_update("analyst", updates, state)

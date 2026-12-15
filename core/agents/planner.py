"""行程规划师：调用景点工具生成按天路线，代码层复核闭馆日与候选合法性。"""
from datetime import date, timedelta

from pydantic import BaseModel, Field

from core.agents.llm import invoke_structured, load_prompt
from core.logging_setup import get_logger
from core.state import TripState, guard_update
from core.tools.mock_api import get_attractions_by_names, get_opening_hours, get_weather, search_attractions

logger = get_logger("planner")

# ---- Config ----
PROMPT_NAME = "planner"               # 对应 prompts/planner.txt
MIN_CANDIDATE_COUNT = 8               # 候选景点最少数量
CANDIDATES_PER_DAY = 3                # 候选景点数量随天数增长系数（每天 3 个候选）
MAX_CANDIDATE_COUNT = 30              # 候选景点数量上限（防 Prompt 过长）
MIN_ITEMS_PER_DAY = 2                 # 每天最少安排景点数（LLM 未给够时由代码补齐）
FALLBACK_TIME_SLOTS = ("09:00-11:00", "13:30-15:30", "16:00-18:00")  # 代码补齐景点时的默认时间段
FALLBACK_ACTIVITY_NOTE = "游览"       # 代码补齐景点时的默认活动说明
WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


class Activity(BaseModel):
    time: str = Field(description="时间段，如 09:00-11:30")
    name: str = Field(description="景点名称，必须来自候选列表")
    activity: str = Field(description="活动说明")
    duration_hours: float = Field(description="停留时长（小时）")


class DayPlan(BaseModel):
    day: int = Field(description="第几天，从 1 开始")
    items: list[Activity] = Field(default_factory=list, description="当天景点安排")


class PlannerOutput(BaseModel):
    daily_plan: list[DayPlan] = Field(description="按天行程列表")


def _parse_start(start_date: str | None) -> date | None:
    try:
        return date.fromisoformat(str(start_date)) if start_date else None
    except ValueError:
        return None


def _day_dates(days: int, start: date | None) -> list[str | None]:
    return [(start + timedelta(days=i)).isoformat() if start else None for i in range(days)]


def _day_weekdays(days: int, start: date | None) -> list[int | None]:
    return [(start + timedelta(days=i)).weekday() if start else None for i in range(days)]


def _closed_weekdays(attraction: dict) -> list[int]:
    return get_opening_hours(attraction["name"], attraction["destination"]).get("closed_weekdays", [])


def _is_open(attraction: dict, weekday: int | None) -> bool:
    return weekday is None or weekday not in _closed_weekdays(attraction)


def _format_candidates(candidates: list[dict]) -> str:
    lines = []
    for c in candidates:
        closed = "、".join(WEEKDAY_NAMES[d] for d in _closed_weekdays(c)) or "无"
        lines.append(
            f"- {c['name']}｜类别:{c['category']}｜票价:{c['ticket_price']}元｜"
            f"开放:{c['open_time']}-{c['close_time']}｜闭馆:{closed}｜建议时长:{c['recommended_duration_hours']}h"
        )
    return "\n".join(lines)


def _weather_lines(destination: str, day_dates: list[str | None]) -> list[str]:
    """取高德天气预报中与行程日期匹配的部分，转成 Prompt 文本行。"""
    try:
        forecasts = get_weather(destination)
    except Exception as exc:
        logger.warning("weather_fail | error=%s", exc)
        return []
    by_date = {w.get("date"): w for w in forecasts if w.get("date")}
    lines = []
    for d in day_dates:
        if d and d in by_date:
            w = by_date[d]
            lines.append(f"{d} 白天{w.get('day_weather')}/夜间{w.get('night_weather')}，"
                         f"气温{w.get('night_temp')}~{w.get('day_temp')}℃，{w.get('day_wind')}风")
    return lines


def _build_user_prompt(state: TripState, candidates: list[dict], day_dates: list[str | None],
                       day_weekdays: list[int | None], retry_feedback: str,
                       weather_lines: list[str] | None = None,
                       must_visit: list[str] | None = None) -> str:
    day_lines = []
    for idx, (d, wd) in enumerate(zip(day_dates, day_weekdays), start=1):
        weekday_text = WEEKDAY_NAMES[wd] if wd is not None else "未知"
        day_lines.append(f"第{idx}天 {d or '日期未定'}（{weekday_text}）")
    parts = [
        f"目的地：{state['destination']}",
        f"天数：{state['days']}",
        f"出行人数：{state['travelers']}",
        f"偏好：{'、'.join(state.get('preferences') or []) or '不限'}",
        "每日日期与星期：\n" + "\n".join(day_lines),
        "候选景点：\n" + _format_candidates(candidates),
    ]
    if must_visit:
        parts.append("用户指定必去景点（必须全部安排进行程）：" + "、".join(must_visit))
    if weather_lines:
        parts.append("天气预报（仅近期可预报日期）：\n" + "\n".join(weather_lines))
    if retry_feedback:
        parts.append(f"上次校验失败原因：{retry_feedback}\n请针对该原因修正行程。")
    return "\n\n".join(parts)


def _normalize_plan(output: PlannerOutput, days: int, candidates: list[dict],
                    day_weekdays: list[int | None], day_dates: list[str | None]) -> list[dict]:
    """代码层复核：只保留候选内且当日开放的景点；全行程不重复；每天不足 MIN_ITEMS_PER_DAY 时按候选补齐。"""
    by_name = {c["name"]: c for c in candidates}
    llm_days = {d.day: d for d in output.daily_plan}
    used_global: set[str] = set()
    plans = []
    for idx in range(1, days + 1):
        weekday = day_weekdays[idx - 1]
        source_items = llm_days[idx].items if idx in llm_days else []
        items, names_today = [], set()

        def add_item(name: str, attr: dict, time_text: str, activity: str, duration: float):
            items.append({
                "time": time_text or FALLBACK_TIME_SLOTS[len(items) % len(FALLBACK_TIME_SLOTS)],
                "name": name,
                "activity": activity or FALLBACK_ACTIVITY_NOTE,
                "duration_hours": float(duration or attr["recommended_duration_hours"]),
            })
            names_today.add(name)
            used_global.add(name)

        # 先采纳 LLM 的合法安排（候选内、当日开放、当天与全行程均不重复）
        for act in source_items:
            name = (act.name or "").strip()
            attr = by_name.get(name)
            if attr is None or name in names_today or name in used_global or not _is_open(attr, weekday):
                continue
            add_item(name, attr, act.time, act.activity, act.duration_hours)

        # 不足 MIN_ITEMS_PER_DAY：优先用未使用过的开放候选补齐，池子用尽时才允许跨天复用
        open_candidates = [c for c in candidates if _is_open(c, weekday)]
        for pool in (open_candidates, open_candidates):
            for c in pool:
                if len(items) >= MIN_ITEMS_PER_DAY:
                    break
                if c["name"] in names_today:
                    continue
                if pool is open_candidates and c["name"] in used_global:
                    continue
                add_item(c["name"], c, FALLBACK_TIME_SLOTS[len(items) % len(FALLBACK_TIME_SLOTS)],
                         FALLBACK_ACTIVITY_NOTE, c["recommended_duration_hours"])
            if len(items) >= MIN_ITEMS_PER_DAY:
                break
        plans.append({"day": idx, "date": day_dates[idx - 1], "items": items})
    return plans


def _ensure_required_items(plans: list[dict], required_names: list[str], candidates: list[dict],
                           day_weekdays: list[int | None]) -> None:
    """代码兜底：用户指定必去景点若 LLM 未安排，则插入到首个开放日的行程中。"""
    by_name = {c["name"]: c for c in candidates}
    for name in required_names or []:
        attr = by_name.get(name)
        if attr is None:
            continue
        if any(item["name"] == name for plan in plans for item in plan["items"]):
            continue
        target = None
        for idx, plan in enumerate(plans):
            if _is_open(attr, day_weekdays[idx]):
                target = plan
                break
        if target is None and plans:
            target = plans[0]
        if target is None:
            continue
        slot = FALLBACK_TIME_SLOTS[len(target["items"]) % len(FALLBACK_TIME_SLOTS)]
        target["items"].append({
            "time": slot,
            "name": name,
            "activity": "用户指定必去",
            "duration_hours": float(attr["recommended_duration_hours"]),
        })


def planner_node(state: TripState) -> dict:
    """读取 analyst 字段/validation_reason/retry_count/must_visit → 覆盖写 daily_plan（ownership: planner）。"""
    destination = state["destination"]
    days = int(state["days"])
    preferences = state.get("preferences") or []
    must_visit = state.get("must_visit") or []
    start = _parse_start((state.get("dates") or {}).get("start"))
    retry_feedback = state.get("validation_reason", "") if state.get("validation_result") == "FAIL" else ""

    candidate_count = min(max(MIN_CANDIDATE_COUNT, days * CANDIDATES_PER_DAY), MAX_CANDIDATE_COUNT)
    candidates = search_attractions(destination, preferences, top_k=candidate_count)
    # 用户指定必去景点必须进入候选池（即使不在按偏好排序的 TopK 中）
    required_items = get_attractions_by_names(destination, must_visit)
    existing_names = {c["name"] for c in candidates}
    for item in required_items:
        if item["name"] not in existing_names:
            candidates.insert(0, item)
            existing_names.add(item["name"])
    if retry_feedback and "预算" in retry_feedback:
        # 超预算重试时优先把免费/低价景点排前面，降低 LLM 选贵的概率
        candidates = sorted(candidates, key=lambda c: c["ticket_price"])

    day_dates = _day_dates(days, start)
    day_weekdays = _day_weekdays(days, start)
    sources = sorted({c.get("source", "template") for c in candidates})
    logger.info("start | destination=%s days=%d candidates=%d sources=%s must_visit=%s retry_feedback=%s",
                destination, days, len(candidates), sources, must_visit, retry_feedback or "无")
    weather_lines = _weather_lines(destination, day_dates)
    if weather_lines:
        logger.info("weather | lines=%s", weather_lines)
    prompt = _build_user_prompt(state, candidates, day_dates, day_weekdays, retry_feedback,
                                weather_lines, must_visit)
    output = invoke_structured(PlannerOutput, load_prompt(PROMPT_NAME), prompt)
    daily_plan = _normalize_plan(output, days, candidates, day_weekdays, day_dates)
    _ensure_required_items(daily_plan, must_visit, candidates, day_weekdays)
    logger.info("done | plan=%s", [[item["name"] for item in d["items"]] for d in daily_plan])
    return guard_update("planner", {"daily_plan": daily_plan}, state)

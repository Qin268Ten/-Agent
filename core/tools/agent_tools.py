"""供 planner LLM 自主调用的只读工具（白名单）：统一 @tool 封装、结果截断、错误降级与日志。"""
import json
import time
from typing import Any

from langchain_core.tools import tool
from pydantic import BaseModel, Field

from core.logging_setup import get_logger
from core.tools import mock_api

logger = get_logger("tools")

# ---- Config ----
SEARCH_DEFAULT_TOP_K = 8          # search_attractions 默认返回数量
SEARCH_MAX_TOP_K = 12             # search_attractions 返回数量上限
TOOL_STRING_MAX_LEN = 500         # 工具返回中单个字符串最大长度（超出截断）
TOOL_LIST_MAX_ITEMS = 12          # 工具返回列表最多条数
TOOL_ARG_LOG_MAX_LEN = 200        # 日志中参数摘要最大长度
TOOL_WEATHER_DAYS = 4             # 天气预报最多返回天数


class SearchAttractionsArgs(BaseModel):
    destination: str = Field(description="目的地城市，如 杭州")
    preferences: list[str] = Field(default_factory=list, description="偏好标签列表，可为空")
    top_k: int = Field(default=SEARCH_DEFAULT_TOP_K, description="返回景点数量，1-12")


class OpeningHoursArgs(BaseModel):
    attraction_name: str = Field(description="景点名称")
    destination: str = Field(description="目的地城市")


class WeatherArgs(BaseModel):
    destination: str = Field(description="目的地城市")


class FindAttractionArgs(BaseModel):
    destination: str = Field(description="目的地城市")
    name: str = Field(description="用户口语说的景点名称")


class DistanceArgs(BaseModel):
    origin: str = Field(description="出发城市")
    destination: str = Field(description="目的地城市")


def _clip_value(value: Any) -> Any:
    """递归截断返回值：字符串 ≤500 字、列表 ≤TOOL_LIST_MAX_ITEMS 条。"""
    if isinstance(value, str):
        return value if len(value) <= TOOL_STRING_MAX_LEN else value[:TOOL_STRING_MAX_LEN] + "…"
    if isinstance(value, list):
        return [_clip_value(item) for item in value[:TOOL_LIST_MAX_ITEMS]]
    if isinstance(value, dict):
        return {key: _clip_value(val) for key, val in value.items()}
    return value


def _run_tool_call(name: str, args: dict, func) -> Any:
    """执行工具并统一记录日志与异常降级：异常不外抛，返回 {"error": ...}。"""
    started = time.time()
    arg_text = json.dumps(args, ensure_ascii=False, default=str)
    if len(arg_text) > TOOL_ARG_LOG_MAX_LEN:
        arg_text = arg_text[:TOOL_ARG_LOG_MAX_LEN] + "…"
    try:
        result = _clip_value(func())
        logger.info("tool_call | name=%s | args=%s | elapsed=%.2fs | ok=True",
                    name, arg_text, time.time() - started)
        return result
    except Exception as exc:
        logger.warning("tool_call | name=%s | args=%s | elapsed=%.2fs | ok=False | error=%s",
                       name, arg_text, time.time() - started, exc)
        return {"error": str(exc)}


@tool("search_attractions", args_schema=SearchAttractionsArgs)
def search_attractions_tool(destination: str, preferences: list[str] | None = None,
                            top_k: int = SEARCH_DEFAULT_TOP_K) -> Any:
    """按目的地与偏好搜索候选景点，返回名称、类别、票价、开放时间与坐标。"""
    def run():
        top = max(1, min(int(top_k or SEARCH_DEFAULT_TOP_K), SEARCH_MAX_TOP_K))
        prefs = list(preferences or [])
        items = mock_api.search_attractions(destination, prefs, top_k=top)
        if not items and prefs:
            # 搜索无结果换关键词：放宽偏好条件重试一次
            logger.info("tool_degrade | tool=search_attractions | reason=no_results_with_preferences | "
                        "fallback=relax_preferences | destination=%s", destination)
            items = mock_api.search_attractions(destination, [], top_k=top)
        return [{
            "name": c.get("name"),
            "category": c.get("category"),
            "ticket_price": c.get("ticket_price"),
            "open_time": c.get("open_time"),
            "close_time": c.get("close_time"),
            "closed_weekdays": list(c.get("closed_weekdays") or []),
            "duration": c.get("recommended_duration_hours"),
            "lat": c.get("lat"),
            "lng": c.get("lng"),
            "source": c.get("source"),
            "rating": c.get("rating"),
        } for c in items[:top]]

    return _run_tool_call("search_attractions",
                          {"destination": destination, "preferences": preferences, "top_k": top_k}, run)


@tool("get_opening_hours", args_schema=OpeningHoursArgs)
def get_opening_hours_tool(attraction_name: str, destination: str) -> Any:
    """查询指定景点的开放时间、闭馆星期与门票价格。"""
    def run():
        hours = mock_api.get_opening_hours(attraction_name, destination)
        return {
            "is_known": bool(hours.get("is_known")),
            "open_time": hours.get("open_time"),
            "close_time": hours.get("close_time"),
            "closed_weekdays": list(hours.get("closed_weekdays") or []),
            "ticket_price": hours.get("ticket_price"),
        }

    return _run_tool_call("get_opening_hours",
                          {"attraction_name": attraction_name, "destination": destination}, run)


@tool("get_weather", args_schema=WeatherArgs)
def get_weather_tool(destination: str) -> Any:
    """查询目的地未来几天天气预报，无预报时返回空列表。"""
    def run():
        rows = mock_api.get_weather(destination)[:TOOL_WEATHER_DAYS]
        keys = ("date", "day_weather", "night_weather", "day_temp", "night_temp", "day_wind")
        return [{key: row.get(key) for key in keys} for row in rows]

    return _run_tool_call("get_weather", {"destination": destination}, run)


def _simplify_keyword(name: str) -> str:
    """简化关键词：去掉括号补充说明，便于二次模糊匹配。"""
    text = str(name or "").strip()
    for opener, closer in (("（", "）"), ("(", ")"), ("【", "】"), ("[", "]"), ("《", "》")):
        start = text.find(opener)
        end = text.find(closer, start + 1) if start >= 0 else -1
        if start >= 0 and end > start:
            text = (text[:start] + text[end + 1:]).strip()
    return " ".join(text.split())


@tool("find_attraction_by_name", args_schema=FindAttractionArgs)
def find_attraction_by_name_tool(destination: str, name: str) -> Any:
    """按用户口语景点名在目的地查找对应的规范景点名。"""
    def run():
        hit = mock_api.find_attraction_by_name(destination, name)
        if not hit:
            simplified = _simplify_keyword(name)
            if simplified and simplified != " ".join(str(name).split()):
                alt = mock_api.find_attraction_by_name(destination, simplified)
                if alt:
                    logger.info("tool_degrade | tool=find_attraction_by_name | fallback=simplified_keyword | "
                                "original=%s simplified=%s", name, simplified)
                    hit = alt
        if not hit:
            return {"found": False, "name": None}
        return {
            "found": True,
            "name": hit.get("name"),
            "destination": hit.get("destination"),
            "category": hit.get("category"),
            "source": hit.get("source"),
        }

    return _run_tool_call("find_attraction_by_name", {"destination": destination, "name": name}, run)


@tool("calculate_distance", args_schema=DistanceArgs)
def calculate_distance_tool(origin: str, destination: str) -> Any:
    """计算两城市直线距离及火车、飞机、船的预计耗时。"""
    return _run_tool_call("calculate_distance", {"origin": origin, "destination": destination},
                          lambda: mock_api.calculate_distance(origin, destination))


PLANNER_TOOLS = [
    search_attractions_tool,
    get_opening_hours_tool,
    get_weather_tool,
    find_attraction_by_name_tool,
    calculate_distance_tool,
]
PLANNER_TOOL_MAP = {t.name: t for t in PLANNER_TOOLS}

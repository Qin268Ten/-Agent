"""预定比价员：纯工具确定性节点，返回酒店 Top3 与火车/飞机/船可切换交通方案（不调用 LLM）。"""
from core.logging_setup import get_logger
from core.state import TripState, guard_update
from core.tools.mock_api import mock_search_hotels, mock_search_transport

logger = get_logger("booker")

# ---- Config ----
HOTEL_TOP_K = 3                # 酒店返回 TopN
TRANSPORT_TOP_K_PER_MODE = 3   # 每种交通方式（火车/飞机/船）返回 TopN


def booker_node(state: TripState) -> dict:
    """读取 destination/origin/days/travelers/dates → 覆写 hotel_options/transport_options（ownership: booker）。"""
    destination = state["destination"]
    origin = state["origin"]
    days = int(state["days"])
    travelers = int(state["travelers"])
    start_date = (state.get("dates") or {}).get("start")
    nights = max(days - 1, 0)

    # Tool 失败降级为空结果 + 空选项，由 validator 判 FAIL 并走重试流程
    try:
        hotels = mock_search_hotels(destination, nights=nights, guests=travelers, top_k=HOTEL_TOP_K) if nights > 0 else []
    except Exception as exc:
        logger.warning("tool_fail | mock_search_hotels | error=%s", exc)
        hotels = []
    try:
        transports = mock_search_transport(origin, destination, date=start_date,
                                           passengers=travelers, top_k_per_mode=TRANSPORT_TOP_K_PER_MODE)
    except Exception as exc:
        logger.warning("tool_fail | mock_search_transport | error=%s", exc)
        transports = []

    by_mode = {m: [o["code"] for o in transports if o["mode"] == m] for m in ("train", "flight", "ship")}
    logger.info("done | origin=%s destination=%s nights=%d hotels=%s transport=%s",
                origin, destination, nights, [h["name"] for h in hotels], by_mode)
    return guard_update("booker", {
        "hotel_options": hotels,
        "transport_options": transports,
        "service_revision": int(state.get("plan_revision", 0)),
    }, state)

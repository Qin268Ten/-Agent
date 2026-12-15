"""calculate_budget：纯 Python 费用核算，禁止 LLM 参与任何数字计算。"""
from core.tools.mock_api import get_opening_hours

# ---- Config ----
DEFAULT_MEAL_PER_DAY = 120.0             # 人均每日餐饮估算（元/人/天），统一默认值，不按城市系数调整
DEFAULT_LOCAL_TRANSPORT_PER_DAY = 50.0   # 人均每日市内交通估算（元/人/天），统一默认值
AMOUNT_DECIMALS = 2                      # 金额保留小数位数
CURRENCY = "CNY"                         # 结算币种
UNLIMITED_BUDGET_THRESHOLD = 0.0         # budget_total < 0 表示预算不限（充足/不考虑预算）


def _ticket_price(destination: str, name: str) -> float:
    hours = get_opening_hours(name, destination)
    if hours.get("is_known"):
        return float(hours.get("ticket_price", 0.0))
    return 0.0


def calculate_budget(
    daily_plan: list[dict],
    hotel_options: list[dict],
    transport_options: list[dict],
    budget_total: float,
    days: int,
    travelers: int,
    destination: str,
) -> dict:
    """纯函数汇总费用：交通/酒店取 TopN 最低档，门票按行程景点票价 × 人数。"""
    travelers = max(int(travelers or 1), 1)
    days = max(int(days or 1), 1)
    hotel_options = hotel_options or []
    transport_options = transport_options or []

    transport_choice = min(transport_options, key=lambda x: x["price_per_person"]) if transport_options else None
    transport_total = round(transport_choice["price_per_person"] * travelers, AMOUNT_DECIMALS) if transport_choice else 0.0
    transport_detail = "无"
    if transport_choice:
        transport_detail = f"{transport_choice.get('mode_label', '')} {transport_choice.get('code', '')}".strip()

    hotel_choice = min(hotel_options, key=lambda x: x["total_price"]) if hotel_options else None
    hotel_total = round(float(hotel_choice["total_price"]), AMOUNT_DECIMALS) if hotel_choice else 0.0

    ticket_total = 0.0
    ticket_details = []
    for day_plan in daily_plan or []:
        for item in day_plan.get("items", []):
            price = _ticket_price(destination, item.get("name", ""))
            if price > 0:
                ticket_details.append({"name": item["name"], "price": price, "subtotal": price * travelers})
                ticket_total += price * travelers
    ticket_total = round(ticket_total, AMOUNT_DECIMALS)

    meal_total = round(DEFAULT_MEAL_PER_DAY * travelers * days, AMOUNT_DECIMALS)
    local_transport_total = round(DEFAULT_LOCAL_TRANSPORT_PER_DAY * travelers * days, AMOUNT_DECIMALS)

    lines = [
        {"item": "交通", "detail": transport_detail, "amount": transport_total},
        {"item": "住宿", "detail": hotel_choice["name"] if hotel_choice else "无", "amount": hotel_total},
        {"item": "景点门票", "detail": "；".join(t["name"] for t in ticket_details) or "无", "amount": ticket_total},
        {"item": "餐饮", "detail": f"{DEFAULT_MEAL_PER_DAY}元/人/天 × {travelers}人 × {days}天", "amount": meal_total},
        {"item": "市内交通", "detail": f"{DEFAULT_LOCAL_TRANSPORT_PER_DAY}元/人/天 × {travelers}人 × {days}天",
         "amount": local_transport_total},
    ]
    total = round(sum(line["amount"] for line in lines), AMOUNT_DECIMALS)
    budget_unlimited = float(budget_total) < UNLIMITED_BUDGET_THRESHOLD
    budget = None if budget_unlimited else round(float(budget_total), AMOUNT_DECIMALS)
    over_budget = False if budget_unlimited else total > float(budget_total)
    diff = 0.0 if budget_unlimited else round(total - float(budget_total), AMOUNT_DECIMALS)

    return {
        "currency": CURRENCY,
        "days": days,
        "travelers": travelers,
        "lines": lines,
        "ticket_details": ticket_details,
        "transport_choice": transport_choice,
        "hotel_choice": hotel_choice,
        "total": total,
        "budget": budget,
        "budget_unlimited": budget_unlimited,
        "over_budget": over_budget,
        "diff": diff,
        "daily_avg": round(total / days, AMOUNT_DECIMALS),
    }
